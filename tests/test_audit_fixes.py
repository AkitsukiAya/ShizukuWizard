"""Comprehensive regression tests for v0.1.8 audit fixes & disk resource management."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image, ImageDraw

from shizuku_wizard.backend import (
    DEVICE_ID_ENV_VAR,
    AppBackend,
    DeviceRegistry,
    ProbedDevice,
    RunRequest,
    SavedDevice,
    summarize_log_line,
)
from shizuku_wizard.display_guard import READING_SCREEN_TIMEOUT_MS, DisplaySessionGuard
from shizuku_wizard.event_catalog import EventCatalog
from shizuku_wizard.i18n import I18n, set_locale
from shizuku_wizard.ocr_runtime import OcrLine
from shizuku_wizard.paths import Paths
from shizuku_wizard.reading_task import GoalMode, ReadingGoal
from shizuku_wizard.story_runner import (
    Observation,
    StoryAutomation,
    cleanup_intermediate_run_pngs,
    prune_old_run_dirs,
)

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def _scratch_layout() -> Paths:
    root = Paths.discover().work / "test-runs" / f"audit-{uuid4().hex}"
    root.mkdir(parents=True, exist_ok=True)
    return Paths(root=root)


def test_required_setup_script_and_ocr_pipeline_exist() -> None:
    root = Paths.discover().root
    assert (root / "scripts" / "setup_tools.ps1").is_file()
    assert (root / "resource" / "base" / "pipeline" / "selftest_ocr.json").is_file()
    assert not (root / "scripts" / "build_exe.py").exists()
    assert not (root / "scripts" / "launcher_stub.cs").exists()


def test_disk_management_prunes_old_run_dirs_and_keeps_non_run_files() -> None:
    layout = _scratch_layout()
    runs_root = layout.work / "runs"
    runs_root.mkdir(parents=True, exist_ok=True)

    # Non-run files/dirs must never be touched
    live_log = runs_root / "live_console.log"
    live_log.write_text("keep", encoding="utf-8")
    custom_dir = runs_root / "custom-notes"
    custom_dir.mkdir()

    # Create 20 timestamped run directories with strictly increasing mtimes
    created: list[Path] = []
    base_ts = time.time() - 1000
    for i in range(20):
        d = runs_root / f"20261225-1200{i:02d}"
        d.mkdir()
        (d / "actions.jsonl").write_text("{}\n", encoding="utf-8")
        os.utime(d, (base_ts + i * 10, base_ts + i * 10))
        created.append(d)

    removed = prune_old_run_dirs(runs_root, keep_recent=15)
    assert removed == 5
    remaining = sorted(p.name for p in runs_root.iterdir() if p.is_dir() and p.name.startswith("2026"))
    assert len(remaining) == 15
    assert remaining[0] == "20261225-120005"
    assert remaining[-1] == "20261225-120019"
    assert live_log.is_file()
    assert custom_dir.is_dir()


def test_disk_management_cleans_intermediate_pngs_on_clean_finish_only() -> None:
    layout = _scratch_layout()
    run_dir = layout.work / "runs" / "20261225-130000"
    run_dir.mkdir(parents=True, exist_ok=True)
    log_file = run_dir / "actions.jsonl"
    log_file.write_text('{"event": "run-finished"}\n', encoding="utf-8")
    for idx in range(1, 11):
        (run_dir / f"{idx:04d}-step.png").write_bytes(b"fake-png")

    removed = cleanup_intermediate_run_pngs(run_dir, keep_last=3)
    assert removed == 7
    remaining_pngs = sorted(p.name for p in run_dir.glob("*.png"))
    assert remaining_pngs == ["0008-step.png", "0009-step.png", "0010-step.png"]
    assert log_file.is_file()


def test_story_runner_clean_run_prunes_pngs_while_error_run_preserves_all(monkeypatch) -> None:
    layout = _scratch_layout()
    blank = Image.new("RGB", (1920, 1080), "white")

    class FakeClient:
        serial = "fake:5555"

        def start(self) -> None:
            pass

        def screenshot(self) -> Image.Image:
            return blank

        def get_battery_info(self):
            return 80, 34.0, True

    class HomeOcr:
        def recognize(self, _img: Image.Image) -> list[OcrLine]:
            return [
                OcrLine("ガチャ", 0.99, 800, 960, 100, 40),
                OcrLine("GACHA", 0.99, 800, 1000, 100, 30),
                OcrLine("ストーリー", 0.99, 1220, 960, 150, 40),
            ]

    # 1) Clean finish -> intermediate PNGs pruned, only final 3 kept + actions.jsonl intact
    auto_ok = StoryAutomation(layout, FakeClient(), ocr=HomeOcr(), manage_timeout=False)  # type: ignore[arg-type]
    for i in range(1, 8):
        auto_ok._save(blank, f"mid-{i}")
    monkeypatch.setattr(auto_ok, "apply_unread_filter_and_enter", lambda: False)
    outcome = auto_ok.run(ReadingGoal(mode=GoalMode.ALL))
    assert outcome.stop_reason == "no_available_content"
    assert len(list(auto_ok.run_dir.glob("*.png"))) == 3
    assert auto_ok.log_path.is_file()

    # 2) Error stop -> ALL PNGs preserved untouched for debugging
    auto_err = StoryAutomation(layout, FakeClient(), ocr=HomeOcr(), manage_timeout=False)  # type: ignore[arg-type]
    for i in range(1, 8):
        auto_err._save(blank, f"err-{i}")
    monkeypatch.setattr(auto_err, "apply_unread_filter_and_enter", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        auto_err.run(ReadingGoal(mode=GoalMode.ALL))
    assert len(list(auto_err.run_dir.glob("*.png"))) >= 8


def test_dynamic_wireless_port_update_and_start_run_uses_live_serial() -> None:
    layout = _scratch_layout()
    reg = DeviceRegistry(
        active="iQOO Z8",
        devices=[
            SavedDevice(
                name="iQOO Z8",
                device_id="SN-IQOO",
                connection="wireless",
                address="192.168.99.219:33757",  # stale old port
            )
        ],
    )
    reg.save(layout.work)

    captured_cmds: list[list[str]] = []
    captured_envs: list[dict[str, str]] = []

    class FakeProc:
        stdout = iter([])

        def poll(self):
            return 0

        def wait(self):
            return 0

    def fake_popen(cmd, **kwargs):
        captured_cmds.append(list(cmd))
        captured_envs.append(dict(kwargs.get("env") or {}))
        return FakeProc()

    def fake_probe(_l: Paths, serial: str) -> ProbedDevice:
        if serial == "192.168.99.219:44891":
            return ProbedDevice(device_id="SN-IQOO", default_name="iQOO Z8", address=serial)
        raise RuntimeError("offline")

    backend = AppBackend(
        layout,
        probe_fn=fake_probe,
        discover_wireless_fn=lambda _l: ["192.168.99.219:44891"],
        popen_fn=fake_popen,  # type: ignore[arg-type]
    )
    backend.list_connected_adb_devices = lambda: []  # type: ignore[method-assign]

    scan = backend.scan_online_devices()
    assert len(scan.available_registered) == 1
    # Stored address auto-updated from stale 33757 to live 44891
    assert backend.active_device() is not None
    assert backend.active_device().address == "192.168.99.219:44891"

    ok, _msg = backend.start_run(RunRequest(mode="all"))
    assert ok is True
    assert captured_cmds and "192.168.99.219:44891" in captured_cmds[0]
    assert captured_envs and captured_envs[0].get(DEVICE_ID_ENV_VAR) == "SN-IQOO"


def test_multi_instance_isolation_for_preview_logs_and_display_state(monkeypatch) -> None:
    layout = _scratch_layout()
    reg = DeviceRegistry(
        active="PhoneA",
        devices=[
            SavedDevice(name="PhoneA", device_id="DEV-A", connection="wireless", address="10.0.0.1:5555"),
            SavedDevice(name="PhoneB", device_id="DEV-B", connection="wireless", address="10.0.0.2:5555"),
        ],
    )
    reg.save(layout.work)

    backend_a = AppBackend(layout)
    backend_b = AppBackend(layout)
    backend_a.set_session_active_device("PhoneA")
    backend_b.set_session_active_device("PhoneB")

    # Separate live log paths & active devices do not clobber each other
    assert backend_a.active_device().device_id == "DEV-A"
    assert backend_b.active_device().device_id == "DEV-B"
    assert backend_a.live_log_path != backend_b.live_log_path
    assert "DEV-A" in backend_a.live_log_path.name
    assert "DEV-B" in backend_b.live_log_path.name

    # Isolated live previews via SHIZUKU_WIZARD_DEVICE_ID
    import threading

    img_a = Image.new("RGB", (1920, 1080), (10, 200, 10))
    img_b = Image.new("RGB", (1920, 1080), (200, 10, 10))

    runner_a = object.__new__(StoryAutomation)
    runner_a.layout = layout
    runner_a._preview_lock = threading.Lock()
    runner_a._last_preview_ts = 0.0
    runner_a._preview_device_tag = "DEV-A"
    runner_a._update_live_preview(img_a, "story", force=True)

    runner_b = object.__new__(StoryAutomation)
    runner_b.layout = layout
    runner_b._preview_lock = threading.Lock()
    runner_b._last_preview_ts = 0.0
    runner_b._preview_device_tag = "DEV-B"
    runner_b._update_live_preview(img_b, "chapter_list", force=True)

    res_a = backend_a.read_latest_live_preview()
    res_b = backend_b.read_latest_live_preview()
    assert res_a is not None and res_a[1] == "story"
    assert res_b is not None and res_b[1] == "chapter_list"

    # Concurrent DisplaySessionGuard state file keeps both devices independently
    class DummyClient:
        def __init__(self, serial: str, timeout_ms: int) -> None:
            self.serial = serial
            self.timeout_ms = timeout_ms

        def start(self) -> None:
            pass

        def get_screen_off_timeout(self) -> int:
            return self.timeout_ms

        def set_screen_off_timeout(self, ms: int) -> bool:
            self.timeout_ms = ms
            return True

    clients = {
        "10.0.0.1:5555": DummyClient("10.0.0.1:5555", 60_000),
        "10.0.0.2:5555": DummyClient("10.0.0.2:5555", 120_000),
    }
    guard_a = DisplaySessionGuard(layout, client_factory=lambda s: clients[s])
    guard_b = DisplaySessionGuard(layout, client_factory=lambda s: clients[s])
    guard_a.activate_for_device(connection="wireless", address="10.0.0.1:5555")
    guard_b.activate_for_device(connection="wireless", address="10.0.0.2:5555")
    assert clients["10.0.0.1:5555"].timeout_ms == READING_SCREEN_TIMEOUT_MS
    assert clients["10.0.0.2:5555"].timeout_ms == READING_SCREEN_TIMEOUT_MS

    guard_a.restore_all()
    assert clients["10.0.0.1:5555"].timeout_ms == 60_000
    assert guard_b.state_path.is_file()  # device B entry must still be preserved!
    guard_b.restore_all()
    assert clients["10.0.0.2:5555"].timeout_ms == 120_000
    assert not guard_b.state_path.is_file()


def test_duplicate_model_name_disambiguation_and_active_delete_protection() -> None:
    layout = _scratch_layout()
    backend = AppBackend(layout)
    backend.register_device(SavedDevice(name="iQOO Z8", device_id="SN-1", connection="auto"))
    backend.register_device(SavedDevice(name="iQOO Z8", device_id="SN-2", connection="auto"))

    devs = backend.list_devices()
    assert len(devs) == 2
    assert {d.device_id for d in devs} == {"SN-1", "SN-2"}
    assert {d.name for d in devs} == {"iQOO Z8", "iQOO Z8 (2)"}

    # Occupy SN-1 and verify remove_device refuses deleting it
    assert backend.acquire_device_occupancy("SN-1", "iQOO Z8") is True
    assert backend.remove_device("iQOO Z8") is False
    assert len(backend.list_devices()) == 2
    backend.release_device_occupancy()


def test_min_battery_preference_persists_across_reloads() -> None:
    layout = _scratch_layout()
    backend1 = AppBackend(layout)
    assert backend1.get_min_battery_percent() == 15
    assert backend1.set_min_battery_percent(25) == 25
    backend1.set_locale("ja_JP")

    backend2 = AppBackend(layout)
    assert backend2.get_min_battery_percent() == 25
    assert backend2.get_locale() == "ja_JP"
    set_locale("zh_CN")


def test_early_stuck_ocr_probe_detects_daily_reset_popup_during_reading() -> None:
    layout = _scratch_layout()
    # Build a synthetic frame that classifies as "story" (white circle with 3 dots in top-right)
    story_img = Image.new("RGB", (1920, 1080), (40, 60, 90))
    draw = ImageDraw.Draw(story_img)
    cx, cy, r = 1920 - 120, 65, 28
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(250, 250, 250))
    for dx in (-12, 0, 12):
        draw.ellipse((cx + dx - 4, cy - 4, cx + dx + 4, cy + 4), fill=(30, 30, 30))

    class StaticClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return story_img

        def tap(self, _x: int, _y: int) -> None:
            pass

    class ResetPopupOcr:
        def recognize(self, _img: Image.Image) -> list[OcrLine]:
            return [
                OcrLine("日付が変更されました。", 0.99, 760, 420, 360, 40),
                OcrLine("タイトルへ戻ります。", 0.99, 760, 470, 360, 40),
            ]

    auto = StoryAutomation(layout, StaticClient(), ocr=ResetPopupOcr())  # type: ignore[arg-type]
    auto.stuck_screen_timeout = 10.0  # type: ignore[attr-defined]
    auto.stuck_early_probe_seconds = 0.25  # type: ignore[attr-defined]
    result = auto.read_until_not_story()
    # Exited quickly with left_story_unknown instead of waiting 10s for stuck_error
    assert result.status == "left_story_unknown"
    assert result.last_kind == "daily_reset_dialog"
    assert result.elapsed < 3.0


def test_skip_ongoing_events_ignores_animated_right_side_background(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    # Left 36% is identical; right 64% changes drastically (simulating animated character artwork)
    img1 = Image.new("RGB", (2388, 1080), (30, 30, 30))
    img2 = Image.new("RGB", (2388, 1080), (30, 30, 30))
    ImageDraw.Draw(img2).rectangle((900, 0, 2388, 1080), fill=(240, 240, 240))

    obs1 = Observation(
        image=img1,
        lines=[
            OcrLine("開催順", 0.99, 1950, 50, 120, 36),
            OcrLine("開催中", 1.0, 291, 609, 102, 34),
        ],
        path=Path("a.png"),
    )
    obs2 = Observation(
        image=img2,
        lines=[
            OcrLine("開催順", 0.99, 1950, 50, 120, 36),
            OcrLine("開催中", 1.0, 291, 609, 102, 34),
        ],
        path=Path("b.png"),
    )
    taps: list[tuple[int, int]] = []

    class FakeClient:
        serial = "fake:5555"

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    auto = StoryAutomation(_scratch_layout(), FakeClient(), ocr=object())  # type: ignore[arg-type]
    auto._wait_kind = lambda _kinds, _label, **_kw: obs2  # type: ignore[method-assign]

    assert auto._skip_ongoing_events(obs1) is None
    # Stopped immediately after 1 tap instead of retrying 5 times!
    assert len(taps) == 1


def test_event_catalog_sorts_by_episode_no_and_keeps_scenario_alignment(monkeypatch) -> None:
    fake_events = [{"id": 100, "name": "Test Event"}]
    fake_stories = [
        {
            "eventId": 100,
            "assetbundleName": "event_100",
            "eventStoryEpisodes": [
                {"episodeNo": 2, "title": "Second Ep", "scenarioId": "ep_02"},
                {"episodeNo": 1, "title": "", "scenarioId": "ep_01"},
                {"episodeNo": 3, "title": "Third Ep", "scenarioId": "ep_03"},
            ],
        }
    ]
    calls = iter([fake_events, fake_stories])
    monkeypatch.setattr("shizuku_wizard.event_catalog._fetch_json", lambda _urls, **_kw: next(calls))

    entries = EventCatalog._fetch_from_network()
    assert len(entries) == 1
    assert entries[0].episode_titles == ["", "Second Ep", "Third Ep"]
    assert entries[0].scenario_ids == ["ep_01", "ep_02", "ep_03"]


def test_all_three_locales_have_identical_keys_and_placeholders_and_feed_summaries() -> None:
    zh = I18n("zh_CN")
    ja = I18n("ja_JP")
    en = I18n("en_US")

    zh_cat = zh._load_catalog("zh_CN")
    ja_cat = ja._load_catalog("ja_JP")
    en_cat = en._load_catalog("en_US")

    assert set(zh_cat.keys()) == set(ja_cat.keys()) == set(en_cat.keys())
    for key in zh_cat:
        ph_zh = set(_PLACEHOLDER_RE.findall(zh_cat[key]))
        ph_ja = set(_PLACEHOLDER_RE.findall(ja_cat[key]))
        ph_en = set(_PLACEHOLDER_RE.findall(en_cat[key]))
        assert ph_zh == ph_ja == ph_en, f"Placeholder mismatch for key {key}"

    # Verify typo fixes in zh_CN
    assert zh_cat["feed.event_confirmed_default"].endswith("」")
    assert "）" not in zh_cat["notify.run_failed"]
    assert ".tools/platform-tools/" in zh_cat["wizard.step2.repair_failed_alert"]
    assert "resource/base/model/ocr/v6_small/" in zh_cat["wizard.step2.repair_failed_alert"]

    # Verify network-error-retry-tap and multilingual console prompts summarize in all 3 locales
    try:
        for loc in ("zh_CN", "ja_JP", "en_US"):
            set_locale(loc)
            assert summarize_log_line("[12:00:00] network-error-retry-tap {'attempt': 2}") is not None
            assert summarize_log_line(I18n(loc).t("runner.start_gate_unsupported")) is not None
            assert summarize_log_line(I18n(loc).t("runner.start_gate_title_login")) is not None
            assert summarize_log_line(I18n(loc).t("runner.start_gate_chapter_list")) is not None
    finally:
        set_locale("zh_CN")


def test_gui_feed_cap_log_cap_battery_persistence_and_safe_exit_releases_occupancy() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from shizuku_wizard.gui.dialogs import _ExitWorker
    from shizuku_wizard.gui.main_view import MainView

    app = QApplication.instance() or QApplication([])
    layout = _scratch_layout()
    backend = AppBackend(layout)
    backend.register_device(SavedDevice(name="PhoneX", device_id="SN-X", connection="auto"))
    assert backend.acquire_device_occupancy("SN-X", "PhoneX") is True
    assert backend.occupied_device_id == "SN-X"

    backend.set_min_battery_percent(30)
    view = MainView(backend)
    assert view._batt_slider.value() == 30
    assert view._log_terminal.maximumBlockCount() == 2000

    # Feed widget layout caps at 80 cards (1 empty label + 80 cards + 1 stretch = 82)
    for i in range(95):
        view._append_feed("12:00:00", f"entry-{i}")
    assert view._feed_lay.count() == 82

    # SafeExitDialog worker releases device occupancy lock
    worker = _ExitWorker(backend)
    worker.run()
    assert backend.occupied_device_id is None
    assert backend.is_device_occupied_by_other("SN-X") is False

    view.cleanup()
    view.deleteLater()
    app.processEvents()
