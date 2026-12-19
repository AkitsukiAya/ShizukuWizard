"""Tests for automatic screen-off timeout (30 min) and anti-burn-in brightness guard."""

from __future__ import annotations

from uuid import uuid4

import pytest
from PIL import Image

from shizuku_wizard.backend import AppBackend, DeviceRegistry, SavedDevice
from shizuku_wizard.display_guard import (
    MIN_SAFE_BRIGHTNESS,
    READING_SCREEN_TIMEOUT_MS,
    DisplaySessionGuard,
)
from shizuku_wizard.ocr_runtime import OcrLine
from shizuku_wizard.paths import Paths
from shizuku_wizard.reading_task import GoalMode, ReadingGoal
from shizuku_wizard.story_runner import StoryAutomation, StoryAutomationError


def _scratch_layout() -> Paths:
    root = Paths.discover().work / "test-runs" / f"display-{uuid4().hex}"
    root.mkdir(parents=True, exist_ok=True)
    return Paths(root=root)


class FakeDisplayClient:
    def __init__(
        self,
        serial: str,
        *,
        timeout_ms: int = 60_000,
        brightness: int = 180,
        brightness_mode: int = 1,
    ) -> None:
        self.serial = serial
        self.timeout_ms = timeout_ms
        self.brightness = brightness
        self.brightness_mode = brightness_mode
        self.timeout_history: list[int] = []
        self.brightness_history: list[tuple[int, int | None]] = []

    def start(self) -> None:
        pass

    def get_screen_off_timeout(self) -> int | None:
        return self.timeout_ms

    def set_screen_off_timeout(self, timeout_ms: int) -> bool:
        self.timeout_ms = timeout_ms
        self.timeout_history.append(timeout_ms)
        return True

    def get_screen_brightness(self) -> tuple[int | None, int | None]:
        return self.brightness, self.brightness_mode

    def set_screen_brightness(self, brightness: int, *, mode: int | None = None) -> bool:
        self.brightness = brightness
        if mode is not None:
            self.brightness_mode = mode
        self.brightness_history.append((brightness, mode))
        return True

    def is_package_installed(self, _package: str = "") -> bool:
        return True

    def is_screen_awake(self) -> bool | None:
        return True

    def screenshot(self) -> Image.Image:
        return Image.new("RGB", (1920, 1080), "white")


def test_session_guard_sets_30min_timeout_and_restores_on_exit_and_device_switch() -> None:
    layout = _scratch_layout()
    dev_a = FakeDisplayClient("10.0.0.1:5555", timeout_ms=60_000)
    dev_b = FakeDisplayClient("10.0.0.2:5555", timeout_ms=120_000)
    clients = {"10.0.0.1:5555": dev_a, "10.0.0.2:5555": dev_b}

    guard = DisplaySessionGuard(layout, client_factory=lambda s: clients[s])
    ok_a, _msg = guard.activate_for_device(connection="wireless", address="10.0.0.1:5555")
    assert ok_a is True
    assert dev_a.timeout_ms == READING_SCREEN_TIMEOUT_MS
    assert guard.state_path.is_file()

    # Switching to device B restores device A first, then sets device B to 30 min.
    ok_b, _msg = guard.activate_for_device(connection="wireless", address="10.0.0.2:5555")
    assert ok_b is True
    assert dev_a.timeout_ms == 60_000
    assert dev_b.timeout_ms == READING_SCREEN_TIMEOUT_MS

    # Exit restores device B and removes state file.
    ok_r, _msg = guard.restore_all()
    assert ok_r is True
    assert dev_b.timeout_ms == 120_000
    assert not guard.state_path.is_file()


def test_session_guard_recovers_original_timeout_after_crash_state() -> None:
    layout = _scratch_layout()
    dev = FakeDisplayClient("10.0.0.1:5555", timeout_ms=60_000)
    guard1 = DisplaySessionGuard(layout, client_factory=lambda _s: dev)
    guard1.activate_for_device(connection="wireless", address="10.0.0.1:5555")
    assert dev.timeout_ms == READING_SCREEN_TIMEOUT_MS
    # Simulate crash (restore_all never called): state_path still holds 60_000.
    assert guard1.state_path.is_file()

    guard2 = DisplaySessionGuard(layout, client_factory=lambda _s: dev)
    guard2.activate_for_device(connection="wireless", address="10.0.0.1:5555")
    guard2.restore_all()
    assert dev.timeout_ms == 60_000


def test_runner_dims_brightness_on_start_and_restores_on_error(monkeypatch) -> None:
    layout = _scratch_layout()
    client = FakeDisplayClient("fake:5555", timeout_ms=30_000, brightness=200, brightness_mode=1)

    class HomeOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            return [
                OcrLine("ガチャ", 0.99, 800, 960, 100, 40),
                OcrLine("GACHA", 0.99, 800, 1000, 100, 30),
                OcrLine("ストーリー", 0.99, 1220, 960, 150, 40),
            ]

    auto = StoryAutomation(
        layout,
        client,  # type: ignore[arg-type]
        ocr=HomeOcr(),  # type: ignore[arg-type]
        dim_screen=True,
        manage_timeout=True,
    )

    def fail_enter() -> bool:
        # At the moment reading starts, brightness must be dimmed and timeout 30 min.
        assert client.brightness == MIN_SAFE_BRIGHTNESS
        assert client.brightness_mode == 0
        assert client.timeout_ms == READING_SCREEN_TIMEOUT_MS
        raise StoryAutomationError("simulated failure")

    monkeypatch.setattr(auto, "apply_unread_filter_and_enter", fail_enter)

    with pytest.raises(StoryAutomationError, match="simulated failure"):
        auto.run(ReadingGoal(mode=GoalMode.CHAPTERS, count=1))

    # Even on error, brightness, auto-brightness mode, and timeout are restored.
    assert client.brightness == 200
    assert client.brightness_mode == 1
    assert client.timeout_ms == 30_000


def test_backend_can_toggle_oled_dim_setting_and_restore_timeout_on_shutdown() -> None:
    layout = _scratch_layout()
    reg = DeviceRegistry(
        active="MyPhone",
        devices=[
            SavedDevice(
                name="MyPhone",
                device_id="dev-1",
                connection="wireless",
                address="10.0.0.9:5555",
                dim_screen_on_read=False,
                default_timeout_ms=60_000,
            )
        ],
    )
    reg.save(layout.work)
    client = FakeDisplayClient("10.0.0.9:5555", timeout_ms=60_000)
    guard = DisplaySessionGuard(layout, client_factory=lambda _s: client)
    backend = AppBackend(layout, display_guard=guard)

    ok_act, _msg = backend.activate_display_timeout()
    assert ok_act is True
    updated = backend.update_device("MyPhone", dim_screen_on_read=True)
    assert updated is not None and updated.dim_screen_on_read is True
    ok_sd, _msg = backend.shutdown()
    assert ok_sd is True

    # Timeout was set to 30 min during session and restored to 60s upon shutdown.
    assert client.timeout_history == [READING_SCREEN_TIMEOUT_MS, 60_000]
    assert client.timeout_ms == 60_000
    reloaded = DeviceRegistry.load(layout.work)
    assert reloaded.devices[0].dim_screen_on_read is True


def test_low_battery_stops_safely_and_sleeps_when_enabled(monkeypatch) -> None:
    layout = _scratch_layout()

    class LowBattClient(FakeDisplayClient):
        def __init__(self) -> None:
            super().__init__("fake:5555", timeout_ms=60_000, brightness=160, brightness_mode=0)
            self.slept = False

        def get_battery_info(self) -> tuple[int | None, float | None, bool | None]:
            return 12, 37.5, False

        def return_to_launcher_and_sleep(self) -> bool:
            self.slept = True
            return True

    class HomeOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            return [
                OcrLine("ガチャ", 0.99, 800, 960, 100, 40),
                OcrLine("GACHA", 0.99, 800, 1000, 100, 30),
                OcrLine("ストーリー", 0.99, 1220, 960, 150, 40),
            ]

    client = LowBattClient()
    auto = StoryAutomation(
        layout,
        client,  # type: ignore[arg-type]
        ocr=HomeOcr(),  # type: ignore[arg-type]
        dim_screen=True,
        manage_timeout=True,
        min_battery_percent=15,
        sleep_on_complete=True,
    )
    outcome = auto.run(ReadingGoal(mode=GoalMode.CHAPTERS, count=1))
    assert outcome.stop_reason == "low_battery"
    assert outcome.at_home is True
    assert outcome.slept_after_finish is True
    assert client.slept is True
    assert outcome.battery_text == "电量 12% · 温度 37.5°C"
    # Brightness & timeout restored before sleeping.
    assert client.brightness == 160
    assert client.timeout_ms == 60_000


def test_charging_device_below_15_percent_does_not_false_trigger_low_battery(monkeypatch) -> None:
    layout = _scratch_layout()

    class ChargingClient(FakeDisplayClient):
        def get_battery_info(self) -> tuple[int | None, float | None, bool | None]:
            return 12, 35.0, True

    class HomeOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            return [
                OcrLine("ガチャ", 0.99, 800, 960, 100, 40),
                OcrLine("GACHA", 0.99, 800, 1000, 100, 30),
                OcrLine("ストーリー", 0.99, 1220, 960, 150, 40),
            ]

    client = ChargingClient("fake:5555")
    auto = StoryAutomation(
        layout,
        client,  # type: ignore[arg-type]
        ocr=HomeOcr(),  # type: ignore[arg-type]
        min_battery_percent=15,
    )
    entered = {"called": False}

    def fake_enter() -> bool:
        entered["called"] = True
        return False

    monkeypatch.setattr(auto, "apply_unread_filter_and_enter", fake_enter)
    outcome = auto.run(ReadingGoal(mode=GoalMode.ALL))
    assert entered["called"] is True
    assert outcome.stop_reason == "no_available_content"
    assert outcome.battery_text == "电量 12%（充电中） · 温度 35.0°C"
