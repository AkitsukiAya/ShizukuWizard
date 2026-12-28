"""Fault-injection tests for preflight checks, locking, ADB reconnect, and popups."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image

from shizuku_wizard.device_io import AdbClient, DeviceError
from shizuku_wizard.instance_lock import InstanceAlreadyRunningError, SingleInstanceLock
from shizuku_wizard.ocr_runtime import OcrLine
from shizuku_wizard.paths import Paths
from shizuku_wizard.story_runner import Observation, StoryAutomation, StoryAutomationError


def _png_bytes(size: tuple[int, int] = (1920, 1080)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, "white").save(buf, format="PNG")
    return buf.getvalue()


def test_single_instance_lock_blocks_second_holder_until_released() -> None:
    lock_path = Paths.discover().work / "test-runs" / f"lock-{uuid4().hex}.lock"
    first = SingleInstanceLock(lock_path)
    second = SingleInstanceLock(lock_path)
    try:
        with first:
            with pytest.raises(InstanceAlreadyRunningError, match="另一个阅读任务正在运行"):
                second.acquire()
        # After release, a new holder can acquire cleanly.
        with second:
            pass
    finally:
        lock_path.unlink(missing_ok=True)


def test_adb_client_reconnects_after_transient_screenshot_failures() -> None:
    layout = Paths.discover()
    client = AdbClient(layout, "192.0.2.10:5555", reconnect_backoffs=(0.0, 0.0, 0.0))
    png = _png_bytes()
    calls = {"shot": 0, "reconnect": 0}

    def fake_device(*args: str, timeout: float | None = None) -> subprocess.CompletedProcess[bytes]:
        if args[:2] == ("exec-out", "screencap"):
            calls["shot"] += 1
            if calls["shot"] <= 2:
                return subprocess.CompletedProcess(args, 1, b"", b"device offline")
            return subprocess.CompletedProcess(args, 0, png, b"")
        return subprocess.CompletedProcess(args, 0, b"device\n", b"")

    def fake_reconnect() -> bool:
        calls["reconnect"] += 1
        return True

    client._device = fake_device  # type: ignore[method-assign]
    client.reconnect = fake_reconnect  # type: ignore[method-assign]
    img = client.screenshot()
    assert img.size == (1920, 1080)
    assert calls["shot"] == 3
    assert calls["reconnect"] == 2


def test_adb_client_raises_friendly_error_when_all_reconnects_fail() -> None:
    layout = Paths.discover()
    client = AdbClient(layout, "192.0.2.10:5555", reconnect_backoffs=(0.0, 0.0))
    client._device = lambda *args, timeout=None: subprocess.CompletedProcess(  # type: ignore[method-assign]
        args, 1, b"", b"device offline"
    )
    client.reconnect = lambda: False  # type: ignore[method-assign]
    with pytest.raises(DeviceError, match="已尝试重连 2 次"):
        client.screenshot()


def test_preflight_warns_cleanly_when_screen_asleep() -> None:
    class AsleepClient:
        serial = "fake:5555"

        def is_screen_awake(self) -> bool:
            return False

    auto = StoryAutomation(Paths.discover(), AsleepClient(), ocr=object())  # type: ignore[arg-type]
    auto._preflight_device_check()
    log_text = auto.log_path.read_text(encoding="utf-8")
    assert "preflight-screen-asleep" in log_text


def test_daily_reset_popup_recovers_through_title_and_notice_to_event_list(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    blank = Image.new("RGB", (1920, 1080), "white")
    taps: list[tuple[int, int]] = []
    frames = [
        [
            OcrLine("日付が変わりました。", 0.99, 760, 420, 360, 40),
            OcrLine("タイトルへ戻ります。", 0.99, 760, 470, 360, 40),
            OcrLine("OK", 0.99, 910, 680, 100, 44),
        ],
        [OcrLine("TAP TO START", 0.99, 780, 880, 360, 42)],
        [
            OcrLine("お知らせ", 0.99, 860, 180, 180, 40),
            OcrLine("閉じる", 0.99, 900, 920, 120, 44),
        ],
        [
            OcrLine("ガチャ", 0.99, 800, 960, 100, 40),
            OcrLine("GACHA", 0.99, 800, 1000, 100, 30),
        ],
        [
            OcrLine("ガチャ", 0.99, 800, 960, 100, 40),
            OcrLine("GACHA", 0.99, 800, 1000, 100, 30),
            OcrLine("ストーリー", 0.99, 1220, 960, 150, 40),
        ],
        [OcrLine("開催順", 0.99, 1400, 80, 120, 36)],
    ]

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    class FakeOcr:
        def __init__(self) -> None:
            self.idx = 0

        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            lines = frames[min(self.idx, len(frames) - 1)]
            self.idx += 1
            return lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]
    obs = auto.ensure_event_list()
    assert obs.kind == "event_list"
    # Tapped OK on reset popup -> title screen -> 閉じる on notice -> ストーリー on home
    assert len(taps) == 4


def test_network_error_retries_and_stops_after_three_failures(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    blank = Image.new("RGB", (1920, 1080), "white")
    net_lines = [
        OcrLine("通信エラーが発生しました。", 0.99, 720, 430, 440, 40),
        OcrLine("リトライ", 0.99, 900, 680, 140, 44),
    ]
    taps: list[tuple[int, int]] = []

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    class AlwaysNetErrOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            return net_lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=AlwaysNetErrOcr())  # type: ignore[arg-type]
    with pytest.raises(StoryAutomationError, match="已重试 3 次"):
        auto.ensure_event_list()
    assert len(taps) == 3


def test_maintenance_popup_stops_immediately_without_tapping() -> None:
    blank = Image.new("RGB", (1920, 1080), "white")
    maint_lines = [
        OcrLine("現在メンテナンス中です。", 0.99, 740, 450, 420, 40),
        OcrLine("OK", 0.99, 910, 680, 100, 44),
    ]
    obs = Observation(image=blank, lines=maint_lines, path=Path("maint.png"))
    assert obs.kind == "maintenance_or_update"

    taps: list[tuple[int, int]] = []

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    class MaintOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            return maint_lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=MaintOcr())  # type: ignore[arg-type]
    with pytest.raises(StoryAutomationError, match="维护或强制更新"):
        auto.ensure_event_list()
    assert taps == []


def test_start_and_read_waits_up_to_60s_and_checks_ocr_every_10s(monkeypatch) -> None:
    from PIL import ImageDraw

    from shizuku_wizard.story_runner import ReadResult

    # Simulate a 40-second slow network load before story UI appears.
    clock = {"t": 0.0}

    def fake_monotonic() -> float:
        return clock["t"]

    def fake_sleep(seconds: float) -> None:
        clock["t"] += seconds

    monkeypatch.setattr("shizuku_wizard.story_runner.time.monotonic", fake_monotonic)
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", fake_sleep)

    loading_img = Image.new("RGB", (1920, 1080), "black")
    story_img = Image.new("RGB", (1920, 1080), (40, 60, 90))
    draw = ImageDraw.Draw(story_img)
    cx, cy, r = 1920 - 120, 65, 28
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(250, 250, 250))
    for dx in (-12, 0, 12):
        draw.ellipse((cx + dx - 4, cy - 4, cx + dx + 4, cy + 4), fill=(30, 30, 30))

    ocr_checks = {"count": 0}

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return story_img if clock["t"] >= 40.0 else loading_img

    class FakeOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            ocr_checks["count"] += 1
            return []

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]
    auto.configure_start_dialog = lambda _desired: Observation(  # type: ignore[method-assign]
        image=loading_img, lines=[], path=Path("after.png")
    )
    auto.read_until_not_story = lambda **_kw: ReadResult(  # type: ignore[method-assign]
        status="left_story", taps=10, elapsed=5.0, last_kind="other_button", screenshot=Path("done.png")
    )

    result = auto._start_and_read(False)
    assert result.status == "left_story"
    # During 40 seconds of loading, OCR was polled every 10 seconds (~3-4 checks).
    assert 3 <= ocr_checks["count"] <= 5


def test_ensure_event_list_tolerates_single_fade_transition_frame(monkeypatch) -> None:
    from PIL import ImageDraw

    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    blank = Image.new("RGB", (1920, 1080), "white")
    fake_story_fade = Image.new("RGB", (1920, 1080), (40, 60, 90))
    draw = ImageDraw.Draw(fake_story_fade)
    cx, cy, r = 1920 - 120, 65, 28
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(250, 250, 250))
    for dx in (-12, 0, 12):
        draw.ellipse((cx + dx - 4, cy - 4, cx + dx + 4, cy + 4), fill=(30, 30, 30))

    screens = [
        (blank, [OcrLine("第19話", 0.99, 1000, 300, 100, 40)]),
        (fake_story_fade, []),  # single fade-in frame misread as story
        (blank, []),  # brief loading/unknown frame
        (blank, [OcrLine("開催順", 0.99, 1400, 80, 120, 36)]),
    ]
    idx = {"i": 0}
    taps: list[tuple[int, int]] = []

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return screens[min(idx["i"], len(screens) - 1)][0]

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    class SeqOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            lines = screens[min(idx["i"], len(screens) - 1)][1]
            idx["i"] += 1
            return lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=SeqOcr())  # type: ignore[arg-type]
    obs = auto.ensure_event_list()
    assert obs.kind == "event_list"
    assert len(taps) == 1


def test_ensure_event_list_still_stops_on_two_consecutive_story_frames(monkeypatch) -> None:
    from PIL import ImageDraw

    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    story_img = Image.new("RGB", (1920, 1080), (40, 60, 90))
    draw = ImageDraw.Draw(story_img)
    cx, cy, r = 1920 - 120, 65, 28
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(250, 250, 250))
    for dx in (-12, 0, 12):
        draw.ellipse((cx + dx - 4, cy - 4, cx + dx + 4, cy + 4), fill=(30, 30, 30))

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return story_img

    class EmptyOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            return []

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=EmptyOcr())  # type: ignore[arg-type]
    with pytest.raises(StoryAutomationError, match="还在剧情中"):
        auto.ensure_event_list()


def test_start_gate_allows_midway_start_from_event_list_and_waits_for_unknown(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    blank = Image.new("RGB", (1920, 1080), "white")
    frames = [
        [],  # unknown screen -> must keep waiting without tapping
        [OcrLine("開催順", 0.99, 1400, 80, 120, 36)],  # event_list -> allowed midway start
    ]
    idx = {"i": 0}
    taps: list[tuple[int, int]] = []

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    class SeqOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            lines = frames[min(idx["i"], len(frames) - 1)]
            idx["i"] += 1
            return lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=SeqOcr())  # type: ignore[arg-type]
    obs = auto._wait_for_home_at_start()
    assert obs.kind == "event_list"
    assert taps == []
    assert idx["i"] == 2


def test_continuous_read_confirms_when_chapter_1_scrolled_off_and_higher_chapters_are_read() -> None:
    from shizuku_wizard.reading_task import ChapterChoice

    blank = Image.new("RGB", (2388, 1080), "white")
    top_after_ch8 = Observation(
        image=blank,
        lines=[
            OcrLine("第8話", 0.99, 1250, 290, 120, 40),
            OcrLine("第7話", 0.99, 1250, 450, 120, 40),
            OcrLine("第6話", 0.99, 1250, 610, 120, 40),
            OcrLine("第5話", 0.99, 1250, 770, 120, 40),
        ],
        path=Path("after-continuous.png"),
    )

    class FakeClient:
        serial = "fake:5555"

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=object())  # type: ignore[arg-type]
    auto._settle_to_chapter_list = lambda **_kw: top_after_ch8  # type: ignore[method-assign]

    # Continuous read from chapter 1 -> returns at chapters 8..5 all read -> confirmed!
    confirmed = auto._confirm_chapter_without_rescan(
        ChapterChoice(chapter=1, expected_status="unread", continuous=True)
    )
    assert confirmed is top_after_ch8

    # Non-continuous read of chapter 1 missing from frame must still NOT be confirmed.
    not_confirmed = auto._confirm_chapter_without_rescan(
        ChapterChoice(chapter=1, expected_status="skip", continuous=False)
    )
    assert not_confirmed is None


def test_unit_sidebar_resets_to_all_when_not_subete_and_skips_when_already_all(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    blank = Image.new("RGB", (2388, 1080), "white")

    # Case 1: Already すべて -> 0 taps.
    already_all = Observation(
        image=blank,
        lines=[
            OcrLine("開催順", 0.99, 1950, 50, 120, 36),
            OcrLine("ユニット", 0.99, 109, 532, 97, 34),
            OcrLine("すべて", 0.99, 124, 576, 72, 26),
        ],
        path=Path("all.png"),
    )
    taps: list[tuple[int, int]] = []

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    # Case 2: Currently filtered to Leo/need -> taps '>' above ユニット -> picks topmost すべて.
    ocr_seq = [
        [
            OcrLine("すべて", 0.99, 140, 210, 90, 34),
            OcrLine("Leo/need", 0.99, 140, 320, 140, 34),
        ],
        [
            OcrLine("開催順", 0.99, 1950, 50, 120, 36),
            OcrLine("ユニット", 0.99, 109, 532, 97, 34),
            OcrLine("すべて", 0.99, 124, 576, 72, 26),
        ],
    ]
    idx = {"i": 0}

    class SeqOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            lines = ocr_seq[min(idx["i"], len(ocr_seq) - 1)]
            idx["i"] += 1
            return lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=SeqOcr())  # type: ignore[arg-type]
    assert auto._ensure_unit_filter_all(already_all) is already_all
    assert taps == []

    filtered_leoneed = Observation(
        image=blank,
        lines=[
            OcrLine("開催順", 0.99, 1950, 50, 120, 36),
            OcrLine("ユニット", 0.99, 109, 532, 97, 34),
            OcrLine("Leo/need", 0.99, 110, 576, 110, 26),
        ],
        path=Path("leoneed.png"),
    )
    after = auto._ensure_unit_filter_all(filtered_leoneed)
    assert len(taps) == 2
    # First tap: '>' above ユニット (y < 532); second tap: topmost すべて in drawer (y ~ 227).
    assert taps[0][1] < 532
    assert 200 <= taps[1][1] <= 260
    assert after.kind == "event_list"


def test_event_list_scrolls_to_top_when_card_exists_above_selected(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    blank = Image.new("RGB", (2388, 1080), "white")

    # Already at top (no OCR/banner in above-slot): 0 swipes.
    at_top = Observation(
        image=blank,
        lines=[OcrLine("開催順", 0.99, 1950, 50, 120, 36)],
        path=Path("top.png"),
    )
    swipes: list[tuple[int, int, int, int, int]] = []

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 450) -> None:
            swipes.append((x1, y1, x2, y2, duration_ms))

    # After 1 swipe, the card above disappears and we are at the topmost event.
    ocr_seq = [[OcrLine("開催順", 0.99, 1950, 50, 120, 36)]]
    idx = {"i": 0}

    class SeqOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            lines = ocr_seq[min(idx["i"], len(ocr_seq) - 1)]
            idx["i"] += 1
            return lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=SeqOcr())  # type: ignore[arg-type]
    assert auto._ensure_top_event_selected(at_top) is at_top
    assert swipes == []

    # Not at top: an event card title appears in the above-slot (x=13%..27%, y=16%..36%).
    scrolled_down = Observation(
        image=blank,
        lines=[
            OcrLine("開催順", 0.99, 1950, 50, 120, 36),
            OcrLine("キーストーリー", 0.99, 360, 240, 140, 30),
        ],
        path=Path("scrolled.png"),
    )
    after = auto._ensure_top_event_selected(scrolled_down)
    assert len(swipes) == 1
    # Swipe is on the left event column, pulling downwards (y2 > y1) to scroll to top.
    assert swipes[0][1] < swipes[0][3]
    assert after.kind == "event_list"


def test_chapter_subtitle_extraction_and_main_console_visibility() -> None:
    from shizuku_wizard.backend import summarize_log_line

    blank = Image.new("RGB", (2388, 1080), "white")
    ch_line = OcrLine("第8話", 0.99, 1250, 290, 110, 36)
    sub_line = OcrLine("この先へ", 0.99, 1252, 332, 160, 30)
    obs = Observation(
        image=blank,
        lines=[ch_line, sub_line, OcrLine("第7話", 0.99, 1250, 450, 110, 36)],
        path=Path("list.png"),
    )
    assert StoryAutomation._chapter_subtitle_for_line(obs, ch_line) == "この先へ"
    assert summarize_log_line("[活动] 已进入活动：My Searing Light")
    assert summarize_log_line("[章节] 即将进入第 8 话：この先へ")


def test_settle_after_long_transition_signals_resume_when_allowed(monkeypatch) -> None:
    from shizuku_wizard.story_runner import (
        TRANSITION_GRACE_SECONDS,
        _ResumeReadingAfterLongTransition,
    )

    assert TRANSITION_GRACE_SECONDS >= 30.0
    blank = Image.new("RGB", (2388, 1080), "black")
    story_obs = Observation(image=blank, lines=[], path=Path("story.png"))

    class FakeClient:
        serial = "fake:5555"

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=object())  # type: ignore[arg-type]
    auto.observe = lambda _label: story_obs  # type: ignore[method-assign]
    monkeypatch.setattr("shizuku_wizard.story_runner.classify_reading_frame", lambda _img: "story")

    # When _allow_resume_on_story_settle=True (after left_story_unknown from a long cutscene), signal resume.
    auto._allow_resume_on_story_settle = True
    with pytest.raises(_ResumeReadingAfterLongTransition):
        auto._settle_to_chapter_list()

    # When _allow_resume_on_story_settle=False (after normal left_story), keep raising StoryAutomationError.
    auto._allow_resume_on_story_settle = False
    with pytest.raises(StoryAutomationError):
        auto._settle_to_chapter_list()


def test_skip_ongoing_event_selects_next_card_below(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    img_before = Image.new("RGB", (2388, 1080), "white")
    img_after = Image.new("RGB", (2388, 1080), "gray")
    ongoing_obs = Observation(
        image=img_before,
        lines=[
            OcrLine("開催順", 0.99, 1950, 50, 120, 36),
            OcrLine("開催中", 1.0, 291, 609, 102, 34),
            OcrLine("決定", 0.99, 1800, 960, 120, 44),
        ],
        path=Path("ongoing.png"),
    )
    next_obs = Observation(
        image=img_after,
        lines=[
            OcrLine("開催順", 0.99, 1950, 50, 120, 36),
            OcrLine("開催中", 1.0, 291, 310, 102, 34),  # scrolled up above highlighted slot
            OcrLine("決定", 0.99, 1800, 960, 120, 44),
        ],
        path=Path("next.png"),
    )
    taps: list[tuple[int, int]] = []

    class FakeClient:
        serial = "fake:5555"

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=object())  # type: ignore[arg-type]
    auto._wait_kind = lambda _kinds, _label, **_kw: next_obs  # type: ignore[method-assign]

    res = auto._skip_ongoing_events(ongoing_obs)
    assert res is next_obs
    assert len(taps) == 1
    assert 350 <= taps[0][0] <= 550 and 700 <= taps[0][1] <= 820


def test_skip_ongoing_event_returns_none_when_only_ongoing_remains(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    img_same = Image.new("RGB", (2388, 1080), "white")
    ongoing_obs = Observation(
        image=img_same,
        lines=[
            OcrLine("開催順", 0.99, 1950, 50, 120, 36),
            OcrLine("開催中", 1.0, 291, 609, 102, 34),
            OcrLine("決定", 0.99, 1800, 960, 120, 44),
        ],
        path=Path("only_ongoing.png"),
    )

    class FakeClient:
        serial = "fake:5555"

        def tap(self, _x: int, _y: int) -> None:
            pass

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=object())  # type: ignore[arg-type]
    auto._wait_kind = lambda _kinds, _label, **_kw: ongoing_obs  # type: ignore[method-assign]

    assert auto._skip_ongoing_events(ongoing_obs) is None


def test_world_link_chapter_list_tolerates_ocr_hyphen_and_dropped_long_vowel() -> None:
    blank = Image.new("RGB", (2388, 1080), "white")
    obs = Observation(
        image=blank,
        lines=[
            OcrLine("イベントストーリ-", 0.945, 1320, 137, 239, 34),
            OcrLine("サイドストーリ", 1.0, 1763, 139, 197, 32),
            OcrLine("エンディング後編", 0.999, 1261, 277, 276, 41),
            OcrLine("絶対に変わらないもの", 1.0, 1263, 315, 326, 41),
            OcrLine("CHAPTER4", 1.0, 1596, 607, 204, 43),
            OcrLine("星乃一歌後編", 1.0, 1268, 713, 204, 34),
            OcrLine("聞こえた『声』", 0.999, 1263, 749, 214, 41),
        ],
        path=Path("world_link.png"),
    )
    assert obs.kind == "chapter_list"


def test_unique_two_char_subtitle_resolves_official_title_and_unreadable_logo_never_crashes() -> None:
    from shizuku_wizard.event_catalog import EventCatalog, EventCatalogEntry

    cat = EventCatalog(
        [
            EventCatalogEntry(event_id=165, name="そして、針は動き出す", episode_titles=["前日", "別の話"]),
            EventCatalogEntry(event_id=166, name="別イベント", episode_titles=["はじまり", "つづき"]),
        ]
    )
    assert cat.resolve_title(logo_hint="", chapter_subtitles=["前日"]) == "そして、針は動き出す"

    # When offline/unmatched and stylized logo is unreadable, _scan_inventory must fall back cleanly
    blank = Image.new("RGB", (2388, 1080), "white")
    obs = Observation(
        image=blank,
        lines=[
            OcrLine("イベントストーリー", 0.99, 1323, 137, 249, 34),
            OcrLine("第1話", 0.99, 1266, 282, 97, 43),
            OcrLine("前日", 1.0, 1268, 325, 75, 39),
        ],
        path=Path("ch1_only.png"),
    )

    class FakeClient:
        serial = "fake:5555"

        def swipe(self, *_a, **_kw) -> None:
            pass

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=object())  # type: ignore[arg-type]
    auto._event_catalog = EventCatalog([])  # simulate offline empty catalog
    auto._normalise_list_top = lambda: obs  # type: ignore[method-assign]
    auto.observe = lambda _label: obs  # type: ignore[method-assign]
    auto._red_badge_chapters = lambda _o: {1: obs.lines[1]}  # type: ignore[method-assign]

    plan, _end_obs = auto._scan_inventory()
    assert plan.event_title == "前日"
    assert plan.unread_chapters == [1]


def test_ambiguous_multi_event_subtitle_defers_title_and_identifies_via_story_dialogue() -> None:
    from PIL import ImageDraw

    from shizuku_wizard.event_catalog import EventCatalog, EventCatalogEntry, EventDisambiguator
    from shizuku_wizard.i18n import t

    cat = EventCatalog(
        [
            EventCatalogEntry(event_id=201, name="Event Alpha", episode_titles=["日常", "朝"]),
            EventCatalogEntry(event_id=202, name="Event Beta", episode_titles=["日常", "夜"]),
        ]
    )
    # 1) Unique resolve_title returns None on tie; find_candidate_events returns both
    assert cat.resolve_title(logo_hint="", chapter_subtitles=["日常"]) is None
    cands = cat.find_candidate_events(logo_hint="", chapter_subtitles=["日常"])
    assert set(cands) == {"Event Alpha", "Event Beta"}

    # 2) EventDisambiguator requires 2 consecutive distinct lines to lock
    dis = EventDisambiguator(cands, confirm_lines=2)
    cand_lines = {
        "Event Alpha": ["みんなでお昼ごはんを食べよう", "今日の練習はここまでだね"],
        "Event Beta": ["夜遅くまで曲を作っていたんだ", "次のライブは絶対に成功させよう"],
    }
    assert dis.observe(["夜遅くまで曲を作っていたんだ"], cand_lines) is None
    assert dis.observe(["夜遅くまで曲を作っていたんだ"], cand_lines) is None  # duplicate poll ignored
    assert dis.observe(["次のライブは絶対に成功させよう"], cand_lines) == "Event Beta"

    # 3) End-to-end: _scan_inventory defers naming, then read_until_not_story locks Event Beta
    blank = Image.new("RGB", (2388, 1080), "white")
    list_obs = Observation(
        image=blank,
        lines=[
            OcrLine("イベントストーリー", 0.99, 1323, 137, 249, 34),
            OcrLine("第1話", 0.99, 1266, 282, 97, 43),
            OcrLine("日常", 1.0, 1268, 325, 75, 39),
        ],
        path=Path("ambiguous.png"),
    )

    story_img = Image.new("RGB", (1920, 1080), (40, 60, 90))
    draw = ImageDraw.Draw(story_img)
    cx, cy, r = 1920 - 120, 65, 28
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(250, 250, 250))
    for dx in (-12, 0, 12):
        draw.ellipse((cx + dx - 4, cy - 4, cx + dx + 4, cy + 4), fill=(30, 30, 30))

    ocr_feed = [
        [OcrLine("夜遅くまで曲を作っていたんだ", 0.99, 200, 100, 400, 36)],
        [OcrLine("次のライブは絶対に成功させよう", 0.99, 200, 100, 400, 36)],
    ]
    ocr_idx = {"i": 0}

    class FakeClient:
        serial = "fake:5555"

        def swipe(self, *_a, **_kw) -> None:
            pass

        def screenshot(self) -> Image.Image:
            return story_img

        def tap(self, _x: int, _y: int) -> None:
            pass

    class FakeOcr:
        def recognize(self, _img: Image.Image) -> list[OcrLine]:
            idx = min(ocr_idx["i"], len(ocr_feed) - 1)
            ocr_idx["i"] += 1
            return ocr_feed[idx]

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr(), max_taps_per_read=3)  # type: ignore[arg-type]
    auto._event_catalog = cat
    auto._normalise_list_top = lambda: list_obs  # type: ignore[method-assign]
    auto.observe = lambda _label: list_obs  # type: ignore[method-assign]
    auto._red_badge_chapters = lambda _o: {1: list_obs.lines[1]}  # type: ignore[method-assign]

    plan, _ = auto._scan_inventory()
    assert plan.event_title == t("runner.event_identifying")
    assert set(auto._ambiguous_event_candidates) == {"Event Alpha", "Event Beta"}

    auto.plan = plan
    auto.dialogue_match_interval = 0.05  # type: ignore[attr-defined]
    auto.dialogue_match_fast_interval = 0.05  # type: ignore[attr-defined]
    auto._preloaded_candidate_dialogues = cand_lines  # type: ignore[attr-defined]
    auto.read_until_not_story(continuous=False, start_chapter=1, event_title=plan.event_title)

    assert plan.event_title == "Event Beta"
    assert auto._ambiguous_event_candidates == []
    assert "event-identified" in auto.log_path.read_text(encoding="utf-8")


def test_resolve_title_priority_logo_first_then_progressive_chapter_narrowing() -> None:
    from shizuku_wizard.event_catalog import EventCatalog, EventCatalogEntry

    cat = EventCatalog(
        [
            EventCatalogEntry(event_id=1, name="Alpha Story", episode_titles=["日常", "朝焼け", "決意"]),
            EventCatalogEntry(event_id=2, name="Beta Story", episode_titles=["日常", "夕暮れ", "約束"]),
            EventCatalogEntry(event_id=3, name="Gamma Story", episode_titles=["出発", "日常", "未来"]),
        ]
    )
    # 1) Logo match takes first priority even when chapter 1 subtitle is shared
    assert cat.resolve_title(logo_hint="Beta Story", chapter_subtitles_by_number={1: "日常"}) == "Beta Story"

    # 2) Without logo, Ch.1 '日常' narrows to {Alpha, Beta} (excludes Gamma whose '日常' is Ch.2!)
    assert cat.resolve_title(logo_hint="", chapter_subtitles_by_number={1: "日常"}) is None
    assert set(cat.find_candidate_events(logo_hint="", chapter_subtitles_by_number={1: "日常"})) == {
        "Alpha Story",
        "Beta Story",
    }

    # 3) Reading Ch.2 '夕暮れ' immediately narrows {Alpha, Beta} down to unique Beta Story
    assert (
        cat.resolve_title(logo_hint="", chapter_subtitles_by_number={1: "日常", 2: "夕暮れ"}) == "Beta Story"
    )

    # 4) Exact slot check: Ch.2 '日常' uniquely identifies Gamma Story
    assert cat.resolve_title(logo_hint="", chapter_subtitles_by_number={2: "日常"}) == "Gamma Story"


def test_session_expired_dialog_loop_restarts_app_and_recovers(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    landscape = Image.new("RGB", (1920, 1080), "white")
    portrait = Image.new("RGB", (1080, 1920), "black")
    session_expired_lines = [
        OcrLine("セッションの有効期限が切れています。", 0.99, 680, 440, 560, 40),
        OcrLine("タイトルへ戻ります。", 0.99, 780, 490, 360, 40),
        OcrLine("OK", 0.99, 910, 630, 100, 44),
    ]
    # Frame sequence:
    # 0..3: 4x session-expired dialog loop (OK taps 1..3 fail to clear it; 4th triggers app restart)
    # 4: after restart -> title screen
    # 5: home screen
    # 6: event_list
    frames = [
        session_expired_lines,
        session_expired_lines,
        session_expired_lines,
        session_expired_lines,
        [OcrLine("TAP TO START", 0.99, 780, 880, 360, 42)],
        [
            OcrLine("ガチャ", 0.99, 800, 960, 100, 40),
            OcrLine("GACHA", 0.99, 800, 1000, 100, 30),
            OcrLine("ストーリー", 0.99, 1220, 960, 150, 40),
        ],
        [OcrLine("開催順", 0.99, 1400, 80, 120, 36)],
    ]
    taps: list[tuple[int, int]] = []
    restarts: list[str] = []

    class FakeClient:
        serial = "fake:5555"

        def __init__(self) -> None:
            self._after_restart_shots = 0

        def screenshot(self) -> Image.Image:
            # Simulate 1 transient portrait launcher frame right after app restart
            if restarts and self._after_restart_shots == 0:
                self._after_restart_shots += 1
                return portrait
            return landscape

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

        def restart_app(self, package: str) -> bool:
            restarts.append(package)
            return True

    class FakeOcr:
        def __init__(self) -> None:
            self.idx = 0

        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            lines = frames[min(self.idx, len(frames) - 1)]
            self.idx += 1
            return lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]
    obs = auto.ensure_event_list()
    assert obs.kind == "event_list"
    assert restarts == ["com.sega.pjsekai"]
    log_text = auto.log_path.read_text(encoding="utf-8")
    assert "reset-app-restart" in log_text
    assert "reset-recovery-reached-home" in log_text


def test_adb_client_restart_app_uses_force_stop_and_monkey(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.device_io.time.sleep", lambda _s: None)
    layout = Paths.discover()
    client = AdbClient(layout, "192.0.2.10:5555", reconnect_backoffs=())
    cmds: list[tuple[str, ...]] = []

    def fake_shell(args: tuple[str, ...], timeout: float = 20.0) -> str:
        cmds.append(tuple(args))
        return "Events injected: 1\n"

    client.shell = fake_shell  # type: ignore[method-assign]
    assert client.restart_app("com.sega.pjsekai") is True
    assert cmds[0] == ("am", "force-stop", "com.sega.pjsekai")
    assert cmds[1][:4] == ("monkey", "-p", "com.sega.pjsekai", "-c")


def test_observation_recognizes_session_expired_even_without_return_to_title_line() -> None:
    blank = Image.new("RGB", (1920, 1080), "white")
    obs = Observation(
        image=blank,
        lines=[OcrLine("セッションの有効期限が切れています。", 0.99, 680, 440, 560, 40)],
        path=Path("frame.png"),
    )
    assert obs.kind == "daily_reset_dialog"


def test_extract_story_completion_rate_and_observe_emission() -> None:
    from shizuku_wizard.story_runner import extract_story_completion_rate

    blank = Image.new("RGB", (2388, 1080), "white")
    obs = Observation(
        image=blank,
        lines=[
            OcrLine("ストーリー完読率", 1.0, 1198, 19, 182, 34),
            OcrLine("48%", 1.0, 1226, 53, 127, 55),
            OcrLine("開催順", 1.0, 1970, 45, 94, 36),
        ],
        path=Path("ev.png"),
    )
    assert obs.kind == "event_list"
    assert extract_story_completion_rate(obs) == "48%"

    # Inline percentage + fallback without label + out-of-range rejection
    inline_obs = Observation(
        image=blank,
        lines=[OcrLine("ストーリー完読率 100%", 0.99, 1180, 30, 260, 40)],
        path=Path("ev2.png"),
    )
    assert extract_story_completion_rate(inline_obs) == "100%"

    fallback_obs = Observation(
        image=blank,
        lines=[OcrLine("73%", 0.99, 1226, 53, 127, 55)],
        path=Path("ev3.png"),
    )
    assert extract_story_completion_rate(fallback_obs) == "73%"

    bad_obs = Observation(
        image=blank,
        lines=[
            OcrLine("ストーリー完読率", 1.0, 1198, 19, 182, 34),
            OcrLine("999%", 1.0, 1226, 53, 127, 55),
        ],
        path=Path("ev4.png"),
    )
    assert extract_story_completion_rate(bad_obs) is None

    # Verify StoryAutomation.observe() logs story-completion-rate once per change
    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

    class FakeOcr:
        def __init__(self) -> None:
            self.calls = 0

        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            self.calls += 1
            pct = "48%" if self.calls <= 2 else "49%"
            return [
                OcrLine("ストーリー完読率", 1.0, 1198, 19, 182, 34),
                OcrLine(pct, 1.0, 1226, 53, 127, 55),
                OcrLine("開催順", 1.0, 1970, 45, 94, 36),
            ]

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]
    auto.observe("ev-1")
    auto.observe("ev-2")
    auto.observe("ev-3")
    lines = [
        line for line in auto.log_path.read_text(encoding="utf-8").splitlines() if "story-completion-rate" in line
    ]
    assert len(lines) == 2
    assert '"rate": "48%"' in lines[0]
    assert '"rate": "49%"' in lines[1]


def test_notify_event_completed_includes_story_completion_rate(monkeypatch) -> None:
    from shizuku_wizard import notify

    captured: list[dict[str, str]] = []

    def fake_send(_cfg, *, title: str, body: str, level: str = "active") -> tuple[bool, str]:
        captured.append({"title": title, "body": body, "level": level})
        return True, "ok"

    monkeypatch.setattr(notify, "send_bark_notification", fake_send)
    ok = notify.notify_event_completed(
        Paths.discover().work,
        finished_event="君が主役の物語を",
        next_event="次のイベント",
        goal_mode="all",
        goal_count=0,
        completed_events=5,
        completed_chapters=40,
        completion_rate="48%",
        battery_text="100% (充电中) · 33.8°C",
        explicit_key="FAKE_KEY_FOR_UNIT_TEST",
    )
    assert ok is True
    assert len(captured) == 1
    assert "48%" in captured[0]["body"]


def test_notify_run_summary_reports_total_events_and_completion_rate(monkeypatch) -> None:
    from shizuku_wizard import notify

    captured: list[dict[str, str]] = []

    def fake_send(_cfg, *, title: str, body: str, level: str = "active") -> tuple[bool, str]:
        captured.append({"title": title, "body": body, "level": level})
        return True, "ok"

    monkeypatch.setattr(notify, "send_bark_notification", fake_send)
    ok = notify.notify_run_summary(
        Paths.discover().work,
        stop_reason="user_stopped",
        goal_label="无限循环",
        goal_mode="all",
        goal_count=0,
        completed_events=3,
        completed_chapters=24,
        at_home=True,
        partial_events=2,
        completion_rate="49%",
        explicit_key="FAKE_KEY_FOR_UNIT_TEST",
    )
    assert ok is True
    assert len(captured) == 1
    body = captured[0]["body"]
    assert "5" in body
    assert "49%" in body


def test_story_menu_with_side_story_is_not_misclassified_as_chapter_list() -> None:
    blank = Image.new("RGB", (2388, 1080), "white")
    obs = Observation(
        image=blank,
        lines=[
            OcrLine("メイン / イベント", 0.99, 340, 240, 500, 60),
            OcrLine("ストーリー", 0.99, 340, 320, 320, 60),
            OcrLine("サイドストーリー", 0.99, 340, 740, 360, 60),
            OcrLine("RECOMMEND", 0.99, 1640, 170, 260, 40),
        ],
        path=Path("story_menu.png"),
    )
    assert obs.kind == "story_menu"


def test_world_link_inventory_does_not_inherit_previous_event_plan_title(monkeypatch) -> None:
    from shizuku_wizard.event_catalog import EventCatalog, EventCatalogEntry
    from shizuku_wizard.reading_plan import ReadingPlan

    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    blank = Image.new("RGB", (2388, 1080), "white")
    wl_lines = [
        OcrLine("水底", 0.99, 283, 896, 172, 97),
        OcrLine("オープニング", 0.99, 1261, 308, 201, 41),
        OcrLine("25時、ナイトコードで。", 0.99, 1263, 349, 353, 41),
        OcrLine("イベントストーリー", 0.99, 1320, 137, 252, 34),
        OcrLine("サイドストーリ", 0.99, 1761, 137, 201, 34),
    ]

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def swipe(self, *_args: int) -> None:
            pass

    class FakeOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            return wl_lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]
    auto._event_catalog = EventCatalog(
        [
            EventCatalogEntry(event_id=101, name="君が主役の物語を", episode_titles=["いざ新天地へ！", "第2話"]),
            EventCatalogEntry(event_id=112, name="水底に影を探して", episode_titles=["25時、ナイトコードで。", "進みたい、進めない"]),
        ]
    )
    # Previous event's plan is still attached when re-entering a new World Link event
    auto.plan = ReadingPlan.from_inventory(
        device="fake:5555",
        event_title="君が主役の物語を",
        statuses={1: "read"},
        visual_order=[1],
    )
    auto._pending_event_title = "水影 CO"

    plan, _obs = auto._scan_inventory()
    assert plan.event_title == "水底に影を探して"


def test_user_stop_skip_confirms_chapter_list_immediately_after_reward(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    blank = Image.new("RGB", (2388, 1080), "white")
    # Simulate clock jumping past 25s while reward is dismissed, so only checking
    # _dismiss_reward()'s returned observation succeeds.
    clock = {"t": 100.0}

    def fake_monotonic() -> float:
        return clock["t"]

    monkeypatch.setattr("shizuku_wizard.story_runner.time.monotonic", fake_monotonic)

    frames = [
        [
            OcrLine("以下のアイテムを受け取りました。", 0.99, 800, 120, 600, 40),
            OcrLine("OK", 0.99, 1140, 960, 100, 44),
        ],
        [
            OcrLine("イベントストーリー", 0.99, 1320, 137, 252, 34),
            OcrLine("サイドストーリ", 0.99, 1761, 137, 201, 34),
        ],
    ]

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def tap(self, _x: int, _y: int) -> None:
            clock["t"] += 22.0

    class FakeOcr:
        def __init__(self) -> None:
            self.idx = 0

        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            lines = frames[min(self.idx, len(frames) - 1)]
            self.idx += 1
            return lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]
    auto._in_user_cleanup = True
    auto._active_target = 1
    auto._confirm_user_stop_skip(None)
    assert "user-stop-skip-finished" in auto.log_path.read_text(encoding="utf-8")


def test_single_frame_other_button_flash_does_not_abort_reading(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    # Sequence: story -> single transient other_button flash -> story -> 2x real other_button exit
    kinds = ["story", "other_button", "story", "story", "other_button", "other_button"]
    idx = {"i": 0}
    blank = Image.new("RGB", (2388, 1080), "white")

    def fake_classify(_img: Image.Image) -> str:
        k = kinds[min(idx["i"], len(kinds) - 1)]
        idx["i"] += 1
        return k

    monkeypatch.setattr("shizuku_wizard.story_runner.classify_reading_frame", fake_classify)

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def tap(self, _x: int, _y: int) -> None:
            pass

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=object())  # type: ignore[arg-type]
    result = auto.read_until_not_story(continuous=False, start_chapter=1)
    assert result.status == "left_story"
    assert idx["i"] >= 6


def test_parse_unlock_dependency_main_event_and_non_story() -> None:
    from shizuku_wizard.event_catalog import EventCatalog, EventCatalogEntry
    from shizuku_wizard.story_runner import is_condition_bubble_line, parse_unlock_dependency

    cat = EventCatalog(
        [
            EventCatalogEntry(event_id=112, name="水底に影を探して", episode_titles=["25時、ナイトコードで。"]),
        ]
    )
    # Unit main story dependency
    unit, ch, is_story = parse_unlock_dependency("25時、ナイトコードで。のメインストーリー第1話を読む", catalog=cat)
    assert unit == "25時、ナイトコードで。"
    assert ch == 1
    assert is_story is True
    assert is_condition_bubble_line("25時、ナイトコードで。のメインストーリー第1話を読む") is True
    assert is_condition_bubble_line("第1話") is False

    # Quoted event story dependency resolved via EventCatalog
    ev, ev_ch, ev_is_story = parse_unlock_dependency("イベント「水底に影を探して」第1話を読む", catalog=cat)
    assert ev == "水底に影を探して"
    assert ev_ch == 1
    assert ev_is_story is True

    # Non-story dependency (rank / live)
    ns_title, ns_ch, ns_is_story = parse_unlock_dependency("ユニットランク5以上", catalog=cat)
    assert ns_title == ""
    assert ns_ch is None
    assert ns_is_story is False


def test_locked_card_detection_probe_defer_unlock_and_single_run_isolation(monkeypatch) -> None:
    from PIL import ImageDraw

    from shizuku_wizard.reading_plan import ReadingPlan
    from shizuku_wizard.story_runner import _norm_event_key

    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)

    # Synthetic 2388x1080 image with a dark-gray locked card around 第1話 (x=1268, y=207)
    locked_img = Image.new("RGB", (2388, 1080), (248, 248, 248))
    ImageDraw.Draw(locked_img).rectangle((1240, 180, 1980, 310), fill=(124, 124, 124))
    unlocked_img = Image.new("RGB", (2388, 1080), (248, 248, 248))

    ch_line = OcrLine("第1話", 1.0, 1268, 207, 92, 36)
    bubble_line = OcrLine("25時、ナイトコードで。のメインストーリー第1話を読む", 1.0, 1268, 135, 704, 33)

    taps: list[tuple[int, int]] = []
    ocr_calls = {"n": 0}

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return locked_img

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    class FakeOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            ocr_calls["n"] += 1
            return [bubble_line, ch_line, OcrLine("最初からあった歌", 0.98, 1268, 243, 264, 41)]

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]

    # 1) _ordered_chapter_lines must ignore the tooltip bubble and pick the real 第1話 line
    obs_locked = Observation(image=locked_img, lines=[bubble_line, ch_line], path=Path("locked.png"))
    ordered = auto._ordered_chapter_lines(obs_locked)
    assert ordered == [(1, ch_line)]
    assert auto._statuses_in_frame(obs_locked) == {1: "locked"}

    # White unlocked card is NOT locked
    obs_unlocked = Observation(image=unlocked_img, lines=[ch_line], path=Path("unlocked.png"))
    assert auto._statuses_in_frame(obs_unlocked) == {1: "read"}

    # 2) Probing the locked card taps it once, reads the bubble, and resolves prerequisite
    plan = ReadingPlan.from_inventory(
        device="fake:5555",
        event_title="VIRTUAL SINGER 誰もいないセカイ編",
        statuses={1: "locked"},
        visual_order=[1],
    )
    assert plan.queue == []
    assert plan.locked_chapters == [1]

    dep = auto._probe_locked_dependency(obs_locked, plan)
    assert len(taps) == 1
    assert dep.is_story_dependency is True
    assert dep.prerequisite_title == "25時、ナイトコードで。"
    assert dep.prerequisite_chapter == 1

    # 3) Defer in memory -> skipped in event_list -> unlocked automatically when prerequisite is read
    auto._deferred_locked_events[_norm_event_key(plan.event_title)] = dep
    assert auto._is_deferred_locked_title("VIRTUAL SINGER 誰もいないセカイ編") is True
    assert auto._is_deferred_locked_title("25時、ナイトコードで。") is False

    released = auto._record_read_progress_and_check_unlocks("25時、ナイトコードで。")
    assert released == ["VIRTUAL SINGER 誰もいないセカイ編"]
    assert auto._is_deferred_locked_title("VIRTUAL SINGER 誰もいないセカイ編") is False

    # 4) Strict single-run-only isolation: a fresh StoryAutomation instance starts with zero deferred locks
    fresh = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]
    assert fresh._deferred_locked_events == {}
    assert fresh._read_progress_since_defer is False


def test_filter_button_pos_ignores_top_left_ongoing_badge() -> None:
    from shizuku_wizard.screen_layout import filter_button_pos

    blank = Image.new("RGB", (2388, 1080), "white")
    # Reproduces a scrolled event_list frame where the top-left ongoing card's
    # 「開催中」 badge sits at y=2..43 (cy=22 <= 130) ahead of top-right 「開催順」.
    lines = [
        OcrLine("開催中", 0.99, 278, 2, 77, 41),
        OcrLine("開催順", 0.99, 1972, 45, 92, 36),
    ]
    fx, fy = filter_button_pos(blank, lines)
    assert fx == 1972 - 77
    assert fy == 45 + 18

    # Even if 「開催順」 is temporarily unread by OCR, 「開催中」 must NOT be matched.
    fx2, _fy2 = filter_button_pos(blank, [OcrLine("開催中", 0.99, 278, 2, 77, 41)])
    assert fx2 > 1500


def test_main_story_opening_chapter_zero_and_sekai_deferred_distinction() -> None:
    from shizuku_wizard.reading_plan import ReadingPlan
    from shizuku_wizard.story_runner import LockedDependency, _canonical_unit_name, _norm_event_key

    blank = Image.new("RGB", (2388, 1080), "white")

    class FakeClient:
        serial = "fake:5555"

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=object())  # type: ignore[arg-type]

    # Reproduces 25-ji main story chapter list where the Opening card below 第1話
    # is OCR-merged into a tall garbled box ('オニ粥') with a SKIP chip.
    lines = [
        OcrLine("第1話", 0.99, 1268, 207, 95, 36),
        OcrLine("真夜中のサークル", 0.99, 1266, 243, 266, 41),
        OcrLine("オニ粥", 0.85, 1248, 359, 234, 108),
        OcrLine("SKIP", 0.99, 1902, 330, 97, 43),
    ]
    obs = Observation(image=blank, lines=lines, path=Path("main_story.png"))
    ordered = auto._ordered_chapter_lines(obs)
    assert [num for num, _ln in ordered] == [1, 0]
    statuses = auto._statuses_in_frame(obs)
    assert statuses[0] == "skip"
    assert statuses[1] == "read"

    # ReadingPlan supports chapter 0 round-trip
    plan = ReadingPlan.from_inventory(
        device="fake:5555",
        event_title="25時、ナイトコードで。 メインストーリー",
        statuses={1: "unread", 0: "skip"},
        visual_order=[1, 0],
    )
    assert plan.queue == [0, 1]
    restored = ReadingPlan.from_dict(plan.to_dict())
    assert restored.queue == [0, 1]
    assert restored.chapters[0] == "skip"

    # Distinct titles with shared long prefixes must never cross-match (no fuzzy matching)
    auto._deferred_locked_events[_norm_event_key("VIRTUAL SINGER ストリートのセカイ編")] = LockedDependency(
        event_title="VIRTUAL SINGER ストリートのセカイ編",
        raw_condition="Vivid BAD SQUADのメインストーリー第6話を読む",
        prerequisite_title="Vivid BAD SQUAD",
        prerequisite_chapter=6,
        is_story_dependency=True,
    )
    auto._deferred_locked_events[_norm_event_key("未来への光 Part 1")] = LockedDependency(
        event_title="未来への光 Part 1",
        raw_condition="イベント「過去への扉」第1話を読む",
        prerequisite_title="過去への扉",
        prerequisite_chapter=1,
        is_story_dependency=True,
    )
    assert auto._is_deferred_locked_title("VIRTUAL SINGER ストリートのセカイ編") is True
    assert auto._is_deferred_locked_title("VIRTUAL SINGER ステージのセカイ編") is False
    assert auto._is_deferred_locked_title("CO VIRTUAL SINGER ストリートのセカイ編") is True
    assert auto._is_deferred_locked_title("未来への光 Part 1") is True
    assert auto._is_deferred_locked_title("未来への光 Part 2") is False

    # OCR-corrupted unit main story title still canonicalizes to unlock prerequisite
    assert _canonical_unit_name("25時ナコ-FT。 メインストーリー") == "25時、ナイトコードで。"


def test_unit_stories_catalog_normalizes_noisy_ocr_titles_and_opening() -> None:
    from shizuku_wizard.event_catalog import EventCatalog

    sample_unit_stories = [
        {
            "unit": "school_refusal",
            "chapters": [
                {
                    "id": 6,
                    "episodes": [
                        {"episodeNo": 1, "title": "オープニング", "scenarioId": "nightcode_01_00"},
                        {"episodeNo": 2, "title": "真夜中のサークル", "scenarioId": "nightcode_01_01"},
                    ],
                }
            ],
        },
        {
            "unit": "piapro",
            "chapters": [
                {
                    "id": 1,
                    "episodes": [
                        {"episodeNo": 16, "title": "着ぐるみワンダーランド", "scenarioId": "vswonder_01_01"},
                        {"episodeNo": 20, "title": "最初からあった歌", "scenarioId": "vsnightcode_01_01"},
                    ],
                }
            ],
        },
    ]
    entries = EventCatalog._parse_unit_stories(sample_unit_stories)
    cat = EventCatalog(entries)

    class FakeClient:
        serial = "fake:5555"

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=object())  # type: ignore[arg-type]
    auto._event_catalog = cat

    # Noisy OCR titles from event_list get normalized to exact official DB names
    assert auto._normalize_event_list_title("25時ナコ-FT。 メインストーリー") == "25時、ナイトコードで。 メインストーリー"
    assert (
        auto._normalize_event_list_title("CO VIRTUAL SINGER ワンダーランドのセカイ編")
        == "VIRTUAL SINGER ワンダーランドのセカイ編"
    )
    # Chapter 0 (opening) and Chapter 1 resolve to official Japanese episode titles
    assert auto._lookup_episode_title("25時、ナイトコードで。 メインストーリー", 0, chapter_subtitle_hint="オニ粥") == "オープニング"
    assert auto._lookup_episode_title("25時、ナイトコードで。 メインストーリー", 1) == "真夜中のサークル"
    assert auto._lookup_episode_title("VIRTUAL SINGER ワンダーランドのセカイ編", 1) == "着ぐるみワンダーランド"


def test_event_catalog_async_refresh_does_not_block_and_prefers_moesekai(monkeypatch) -> None:
    import json
    import tempfile
    import threading
    import time as _time

    from shizuku_wizard import event_catalog as ec

    assert ec.EVENTS_URLS[0].startswith("https://metadata.exmeaning.com/")
    assert ec.EVENT_STORIES_URLS[0].startswith("https://metadata.exmeaning.com/")
    assert ec.UNIT_STORIES_URLS[0].startswith("https://metadata.exmeaning.com/")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        # Seed an outdated cache missing unit stories so a refresh is triggered
        stale_cache = tmp_path / ec.CATALOG_CACHE_FILENAME
        stale_cache.write_text(
            json.dumps(
                {
                    "fetched_at": _time.time() - 999999,
                    "entries": [{"id": 1, "name": "旧イベント", "episodes": ["第1話"]}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        release_net = threading.Event()

        def slow_fetch() -> list[ec.EventCatalogEntry]:
            release_net.wait(timeout=5.0)
            return [
                ec.EventCatalogEntry(
                    event_id=10,
                    name="新イベント",
                    episode_titles=["新第1話"],
                    assetbundle_name="event_10",
                    scenario_ids=["event_10_01"],
                ),
                ec.EventCatalogEntry(
                    event_id=-5,
                    name="25時、ナイトコードで。 メインストーリー",
                    episode_titles=["真夜中のサークル"],
                    scenario_ids=["nightcode_01_01"],
                    opening_title="オープニング",
                ),
            ]

        monkeypatch.setattr(ec.EventCatalog, "_fetch_from_network", staticmethod(slow_fetch))

        t0 = _time.monotonic()
        cat = ec.EventCatalog.load_or_fetch(tmp_path, async_refresh=True)
        elapsed = _time.monotonic() - t0
        assert elapsed < 0.5
        assert [e.name for e in cat.entries] == ["旧イベント"]

        release_net.set()
        assert cat._refresh_thread is not None
        cat._refresh_thread.join(timeout=3.0)
        assert any(e.name == "新イベント" for e in cat.entries)
        assert any(e.event_id == -5 for e in cat.entries)
        saved = json.loads(stale_cache.read_text(encoding="utf-8"))
        assert any(item["id"] == -5 for item in saved["entries"])


def test_stale_observation_prevents_blind_tap_and_reports_foreground_package() -> None:
    import tempfile
    import time as _time

    import pytest

    from shizuku_wizard.device_io import AdbClient

    # Verify AdbClient.current_foreground_package skips null lines and extracts package name
    dummy_adb = AdbClient.__new__(AdbClient)
    dummy_adb.foreground = lambda: (  # type: ignore[method-assign]
        "  mCurrentFocus=null\n"
        "  mFocusedApp=null\n"
        "  mCurrentFocus=Window{4bd90b5 u0 com.autonavi.minimap/com.autonavi.map.activity.NewMapActivity type=1 }\n"
    )
    assert dummy_adb.current_foreground_package() == "com.autonavi.minimap"

    # Simulate a stale event_list observation while the phone was killed back to portrait launcher
    landscape = Image.new("RGB", (2388, 1080), "white")
    portrait = Image.new("RGB", (1080, 2388), "white")

    class FakeClient:
        serial = "fake:5555"

        def __init__(self) -> None:
            self.taps: list[tuple[int, int]] = []

        def screenshot(self) -> Image.Image:
            return portrait

        def tap(self, x: int, y: int) -> None:
            self.taps.append((x, y))

        def current_foreground_package(self) -> str:
            return "com.bbk.launcher2"

    with tempfile.TemporaryDirectory() as tmpdir:
        client = FakeClient()
        auto = StoryAutomation(Paths.discover(), client, ocr=object())  # type: ignore[arg-type]
        stale_obs = Observation(
            image=landscape,
            lines=[
                OcrLine("開催順", 0.99, 1966, 45, 96, 36),
                OcrLine("開催中", 0.99, 300, 610, 90, 32),
                OcrLine("VIRTUAL SINGER Memories", 0.99, 1200, 640, 420, 60),
            ],
            path=Path(tmpdir) / "0008-event-list-scroll-top.png",
            captured_at=_time.monotonic() - 120.0,
        )
        with pytest.raises(StoryAutomationError) as exc_info:
            auto._skip_ongoing_events(stale_obs)
        assert client.taps == []
        assert "com.bbk.launcher2" in str(exc_info.value)


def test_unit_story_dialogue_fetch_uses_unitstory_cdn_path(monkeypatch) -> None:
    import tempfile

    from shizuku_wizard import event_catalog as ec

    sample_unit_stories = [
        {
            "unit": "school_refusal",
            "chapters": [
                {
                    "id": 6,
                    "assetbundleName": "school-refusal-story-chapter",
                    "episodes": [
                        {"episodeNo": 1, "title": "オープニング", "scenarioId": "nightcode_01_00"},
                        {"episodeNo": 2, "title": "真夜中のサークル", "scenarioId": "nightcode_01_01"},
                        {"episodeNo": 3, "title": "それぞれの場所", "scenarioId": "nightcode_01_02"},
                    ],
                }
            ],
        },
        {
            "unit": "piapro",
            "chapters": [
                {
                    "id": 1,
                    "assetbundleName": "piapro-story-chapter",
                    "episodes": [
                        {"episodeNo": 1, "title": "教室のセカイ", "scenarioId": "vsleo_01_01"},
                    ],
                }
            ],
        },
    ]
    entries = ec.EventCatalog._parse_unit_stories(sample_unit_stories)
    cat = ec.EventCatalog(entries)

    requested_urls: list[tuple[str, ...]] = []

    def fake_fetch_json(urls: tuple[str, ...], **_kwargs):
        requested_urls.append(urls)
        return {"TalkData": [{"Body": "こんな曲じゃ足りない……"}]}

    monkeypatch.setattr(ec, "_fetch_json", fake_fetch_json)

    with tempfile.TemporaryDirectory() as tmpdir:
        work = Path(tmpdir)
        dialogues = cat.fetch_event_dialogues(work, "25時、ナイトコードで。 メインストーリー", from_chapter=1)
        assert dialogues[1] == ["こんな曲じゃ足りない"]
        assert dialogues[2] == ["こんな曲じゃ足りない"]
        assert requested_urls[0][0].endswith("/sekai-jp-assets/scenario/unitstory/school-refusal-story-chapter/nightcode_01_01.json")
        assert (work / ec.SCENARIO_CACHE_DIRNAME / "unit_5.json").is_file()

        vs_dialogues = cat.fetch_event_dialogues(work, "VIRTUAL SINGER 教室のセカイ編", from_chapter=1)
        assert vs_dialogues[1] == ["こんな曲じゃ足りない"]
        assert requested_urls[-1][0].endswith("/sekai-jp-assets/scenario/unitstory/piapro-story-chapter/vsleo_01_01.json")
