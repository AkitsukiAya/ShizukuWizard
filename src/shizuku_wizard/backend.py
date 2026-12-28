"""UI-agnostic backend service layer for ShizukuWizard.

All business logic (device registry, hardware probing, display timeout guard,
Bark notification settings, environment checks, and story-run subprocess
lifecycle with structured log/event streaming) lives here with zero dependency
on terminal ``input()``/``print()`` or any specific GUI toolkit.

Both the interactive console frontend (``launcher.py``) and the future
Material You desktop GUI (via ``web_api.py`` / ``pywebview``) talk strictly to
:class:`AppBackend`.
"""

from __future__ import annotations

import ast
import atexit
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .adb import find_adb, list_adb_devices
from .display_guard import DisplaySessionGuard
from .i18n import (
    LOCALE_ENV_VAR,
    PREFERENCES_FILENAME,
    get_i18n,
    load_saved_locale,
    save_locale_preference,
    set_locale,
    t,
)
from .notify import (
    NOTIFY_CONFIG_FILENAME,
    load_bark_config,
    send_bark_notification,
)
from .paths import Paths

DEVICES_STORE_FILENAME = "devices.json"
DEVICE_LOCKS_DIRNAME = "device_locks"
LIVE_LOG_FILENAME = "live_console.log"
DEVICE_ID_ENV_VAR = "SHIZUKU_WIZARD_DEVICE_ID"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def safe_device_tag(device_id: str | None) -> str:
    raw = (device_id or "").strip()
    if not raw:
        return ""
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", raw).strip("_")


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == 259  # STILL_ACTIVE
                return True
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class DeviceOccupancyStore:
    """Per-device occupancy lock store under ``work/device_locks/<device_id>.json``.

    Prevents multiple running ShizukuWizard instances from selecting or operating
    the same physical phone simultaneously, while automatically cleaning up stale
    locks left behind by crashed processes.
    """

    def __init__(self, work_dir: Path, *, current_pid: int | None = None) -> None:
        self.locks_dir = work_dir / DEVICE_LOCKS_DIRNAME
        self.current_pid = os.getpid() if current_pid is None else current_pid

    def _lock_path(self, device_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", device_id.strip()) or "unknown"
        return self.locks_dir / f"{safe}.json"

    def _read_live_owner(self, device_id: str) -> dict[str, Any] | None:
        path = self._lock_path(device_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            path.unlink(missing_ok=True)
            return None
        if not isinstance(data, dict):
            path.unlink(missing_ok=True)
            return None
        owner_pid = int(data.get("pid") or 0)
        if owner_pid != self.current_pid and not _pid_is_alive(owner_pid):
            path.unlink(missing_ok=True)
            return None
        return data

    def is_occupied_by_other(self, device_id: str) -> bool:
        if not device_id:
            return False
        owner = self._read_live_owner(device_id)
        if owner is None:
            return False
        return int(owner.get("pid") or 0) != self.current_pid

    def acquire(self, device_id: str, device_name: str = "") -> bool:
        if not device_id:
            return False
        if self.is_occupied_by_other(device_id):
            return False
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        path = self._lock_path(device_id)
        payload = {
            "device_id": device_id,
            "device_name": device_name,
            "pid": self.current_pid,
            "acquired_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True

    def release(self, device_id: str) -> None:
        if not device_id:
            return
        path = self._lock_path(device_id)
        owner = self._read_live_owner(device_id)
        if owner is not None and int(owner.get("pid") or 0) == self.current_pid:
            path.unlink(missing_ok=True)

    def release_all_owned(self) -> None:
        if not self.locks_dir.is_dir():
            return
        for path in self.locks_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and int(data.get("pid") or 0) == self.current_pid:
                    path.unlink(missing_ok=True)
            except (OSError, json.JSONDecodeError, ValueError):
                pass


@dataclass(frozen=True, slots=True)
class OnlineScanResult:
    """Result of probing all wired/wireless reachable ADB devices matched by serial (device_id)."""

    total_online_count: int
    available_registered: list[SavedDevice]
    occupied_registered: list[SavedDevice]
    unregistered_online: list[tuple[str, str]]  # (adb_serial, device_id)

_STRUCTURED_LOG_RE = re.compile(r"^\[(\d{2}:\d{2}:\d{2})\]\s+([a-zA-Z0-9_-]+)(?:\s+(.*))?$")
_MAIN_CONSOLE_PREFIXES = (
    "手机现在",
    "当前画面",
    "检测到",
    "请先",
    "自动发现",
    "[已安全停止]",
    "[通知]",
    "[低电量保护]",
    "[提示]",
    "[ADB ",
    "[屏幕保护]",
    "[活动]",
    "[章节]",
    "本次记录：",
    "结果：",
    "注意：",
    "设备状态：",
    "挂机收尾：",
    "进度保存在",
)


@dataclass(frozen=True, slots=True)
class ProbedDevice:
    """Read-only hardware identity & display baseline probed from a connected Android device."""

    device_id: str
    default_name: str
    address: str | None
    screen_timeout_ms: int | None = None
    screen_brightness: int | None = None
    screen_brightness_mode: int | None = None


@dataclass(frozen=True, slots=True)
class SavedDevice:
    """User-registered device entry stored privately in git-ignored ``work/devices.json``."""

    name: str
    device_id: str
    connection: str  # "auto" | "wireless" | "usb"
    address: str | None = None
    dim_screen_on_read: bool = False
    sleep_on_complete: bool = False
    default_timeout_ms: int | None = None
    default_brightness: int | None = None
    default_brightness_mode: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "device_id": self.device_id,
            "connection": self.connection,
            "address": self.address,
            "dim_screen_on_read": self.dim_screen_on_read,
            "sleep_on_complete": self.sleep_on_complete,
            "default_timeout_ms": self.default_timeout_ms,
            "default_brightness": self.default_brightness,
            "default_brightness_mode": self.default_brightness_mode,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> SavedDevice | None:
        name = str(data.get("name") or "").strip()
        connection = str(data.get("connection") or "auto").strip()
        raw_addr = data.get("address")
        address = str(raw_addr).strip() if raw_addr is not None and str(raw_addr).strip() else None
        device_id = str(data.get("device_id") or "").strip() or (address or name)
        if not name or not device_id or connection not in {"auto", "wireless", "usb"}:
            return None
        dim_screen = bool(data.get("dim_screen_on_read", False))
        sleep_on_complete = bool(data.get("sleep_on_complete", False))
        raw_to = data.get("default_timeout_ms")
        default_timeout = int(raw_to) if isinstance(raw_to, int) and raw_to > 0 else None
        raw_br = data.get("default_brightness")
        default_brightness = int(raw_br) if isinstance(raw_br, int) and raw_br >= 0 else None
        raw_bm = data.get("default_brightness_mode")
        default_bm = int(raw_bm) if isinstance(raw_bm, int) and raw_bm in {0, 1} else None
        return cls(
            name=name,
            device_id=device_id,
            connection=connection,
            address=address,
            dim_screen_on_read=dim_screen,
            sleep_on_complete=sleep_on_complete,
            default_timeout_ms=default_timeout,
            default_brightness=default_brightness,
            default_brightness_mode=default_bm,
        )


@dataclass(slots=True)
class DeviceRegistry:
    """Private local device list (supports multi-device phone/tablet switching)."""

    active: str | None
    devices: list[SavedDevice]

    @classmethod
    def load(cls, work_dir: Path) -> DeviceRegistry:
        path = work_dir / DEVICES_STORE_FILENAME
        if not path.is_file():
            return cls(active=None, devices=[])
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls(active=None, devices=[])
        if not isinstance(payload, dict):
            return cls(active=None, devices=[])
        raw_list = payload.get("devices")
        devices: list[SavedDevice] = []
        if isinstance(raw_list, list):
            for item in raw_list:
                if isinstance(item, dict):
                    parsed = SavedDevice.from_dict(item)
                    if parsed is not None:
                        devices.append(parsed)
        active = str(payload.get("active") or "").strip() or None
        if active and not any(d.name == active for d in devices):
            active = devices[0].name if devices else None
        return cls(active=active, devices=devices)

    def save(self, work_dir: Path) -> None:
        work_dir.mkdir(parents=True, exist_ok=True)
        path = work_dir / DEVICES_STORE_FILENAME
        payload = {
            "schema_version": 1,
            "active": self.active,
            "devices": [d.to_dict() for d in self.devices],
        }
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)

    def active_device(self) -> SavedDevice | None:
        if not self.active:
            return None
        for dev in self.devices:
            if dev.name == self.active:
                return dev
        return None

    def find_by_device_id(self, device_id: str) -> SavedDevice | None:
        target = device_id.strip()
        if not target:
            return None
        for dev in self.devices:
            if dev.device_id == target:
                return dev
        return None

    def has_name_conflict(self, name: str, *, exclude_device_id: str | None = None) -> bool:
        clean = name.strip()
        if not clean:
            return False
        return any(d.name == clean and d.device_id != exclude_device_id for d in self.devices)

    def unique_name(self, base_name: str, *, exclude_device_id: str | None = None) -> str:
        clean = base_name.strip() or "Android"
        if not self.has_name_conflict(clean, exclude_device_id=exclude_device_id):
            return clean
        idx = 2
        while True:
            candidate = f"{clean} ({idx})"
            if not self.has_name_conflict(candidate, exclude_device_id=exclude_device_id):
                return candidate
            idx += 1

    def register(self, device: SavedDevice, *, make_active: bool = True) -> SavedDevice | None:
        """Register a new device; return existing entry without modifying if duplicate ID."""
        existing = self.find_by_device_id(device.device_id)
        if existing is not None:
            return existing
        self.upsert(device, make_active=make_active)
        return None

    def upsert(self, device: SavedDevice, *, make_active: bool = True) -> None:
        safe_name = self.unique_name(device.name, exclude_device_id=device.device_id)
        if safe_name != device.name:
            device = SavedDevice(
                name=safe_name,
                device_id=device.device_id,
                connection=device.connection,
                address=device.address,
                dim_screen_on_read=device.dim_screen_on_read,
                sleep_on_complete=device.sleep_on_complete,
                default_timeout_ms=device.default_timeout_ms,
                default_brightness=device.default_brightness,
                default_brightness_mode=device.default_brightness_mode,
            )
        self.devices = [d for d in self.devices if d.device_id != device.device_id]
        self.devices.append(device)
        if make_active or self.active is None or not any(d.name == self.active for d in self.devices):
            self.active = device.name

    def remove(self, name: str) -> bool:
        before = len(self.devices)
        self.devices = [d for d in self.devices if d.name != name]
        if self.active == name:
            self.active = self.devices[0].name if self.devices else None
        return len(self.devices) < before


@dataclass(frozen=True, slots=True)
class EnvironmentStatus:
    adb_ready: bool
    ocr_model_ready: bool
    bark_enabled: bool
    timeout_guard_active: bool


@dataclass(frozen=True, slots=True)
class DeviceTelemetry:
    """Live hardware telemetry read from the connected Android device."""

    battery_percent: int | None = None
    temperature_c: float | None = None
    is_charging: bool | None = None
    screen_width: int | None = None
    screen_height: int | None = None
    resolved_address: str | None = None


@dataclass(frozen=True, slots=True)
class RunRequest:
    mode: str  # "all" | "events" | "chapters"
    count: int | None = None
    address: str | None = None
    dim_screen: bool = False
    managed_timeout: bool = False
    sleep_on_complete: bool = False
    min_battery_percent: int = 15


@dataclass(frozen=True, slots=True)
class RunEvent:
    """Structured event emitted during a story run for any frontend (console or GUI)."""

    kind: str  # "log" | "summary" | "status" | "finished"
    timestamp: str
    message: str
    data: dict[str, object]


ProbeDeviceFn = Callable[[Paths, str], ProbedDevice]
DiscoverWirelessFn = Callable[[Paths], list[str]]
EventCallback = Callable[[RunEvent], None]


def build_child_env(layout: Paths, *, device_id: str | None = None) -> dict[str, str]:
    adb_temp = layout.work / "adb-temp"
    adb_temp.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env[LOCALE_ENV_VAR] = get_i18n().locale
    if device_id and device_id.strip():
        env[DEVICE_ID_ENV_VAR] = device_id.strip()
    else:
        env.pop(DEVICE_ID_ENV_VAR, None)
    if not getattr(sys, "frozen", False):
        src = str(layout.root / "src")
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{src}{os.pathsep}{existing}" if existing else src
    env["TEMP"] = str(adb_temp)
    env["TMP"] = str(adb_temp)
    return env


def build_run_command(
    python_exe: str | Path,
    *,
    mode: str,
    count: int | None,
    address: str | None,
    stop_file: Path,
    dim_screen: bool = False,
    managed_timeout: bool = False,
    sleep_on_complete: bool = False,
    min_battery_percent: int | None = None,
    frozen: bool | None = None,
) -> list[str]:
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if is_frozen:
        cmd = [str(python_exe), "--cli", "run", "--mode", mode]
    else:
        cmd = [
            str(python_exe),
            "-X",
            "utf8",
            "-u",
            "-m",
            "shizuku_wizard",
            "run",
            "--mode",
            mode,
        ]
    if mode != "all" and count is not None:
        cmd.extend(["--count", str(count)])
    if address:
        cmd.extend(["--address", address])
    if dim_screen:
        cmd.append("--dim-screen")
    if managed_timeout:
        cmd.append("--managed-timeout")
    if sleep_on_complete:
        cmd.append("--sleep-on-complete")
    if min_battery_percent is not None:
        cmd.extend(["--min-battery", str(int(min_battery_percent))])
    cmd.extend(["--stop-file", str(stop_file)])
    return cmd


def save_bark_config(work_dir: Path, *, enabled: bool, bark_key: str) -> None:
    work_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = work_dir / NOTIFY_CONFIG_FILENAME
    payload = {
        "enabled": enabled,
        "bark_key": bark_key.strip(),
        "group": "shizuku-wizard",
    }
    cfg_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def parse_structured_log(raw_line: str) -> tuple[str, str, dict[str, object]] | None:
    """Parse ``[HH:MM:SS] event-name {...}`` lines into ``(stamp, event, payload)``."""
    line = raw_line.strip()
    match = _STRUCTURED_LOG_RE.match(line)
    if not match:
        return None
    stamp, event, payload_text = match.group(1), match.group(2), (match.group(3) or "").strip()
    payload: dict[str, object] = {}
    if payload_text.startswith("{") and payload_text.endswith("}"):
        try:
            parsed = ast.literal_eval(payload_text)
            if isinstance(parsed, dict):
                payload = parsed
        except (SyntaxError, ValueError):
            payload = {}
    return stamp, event, payload


_CONSOLE_PROMPT_KEYS = (
    "summary.safe_stopped",
    "summary.record_chapters",
    "summary.record_events",
    "summary.result_goal_reached",
    "summary.result_no_content_all",
    "summary.result_no_content_partial",
    "summary.result_low_battery",
    "summary.result_user_stop_skipped",
    "summary.result_user_stop_clean",
    "summary.result_user_stop_unverified",
    "summary.result_safety_limit",
    "summary.result_unconfirmed_read",
    "summary.result_other",
    "summary.warn_not_at_home",
    "summary.device_status",
    "summary.sleep_after_finish",
    "summary.saved_locations",
    "runner.event_entered",
    "runner.chapter_entering",
    "runner.chapter_entering_titled",
    "runner.chapter_continuous_next",
    "runner.chapter_continuous_next_titled",
    "runner.low_battery_stop",
    "runner.low_battery_before_start",
    "runner.hint_timeout_perm",
    "runner.hint_brightness_perm",
    "runner.preflight_asleep",
    "runner.start_gate_bad_size",
    "runner.start_gate_midway",
    "runner.start_gate_chapter_list",
    "runner.start_gate_cancel_start_dialog",
    "runner.start_gate_skip_story",
    "runner.start_gate_title_login",
    "runner.start_gate_unsupported",
    "notify.alert_sent",
    "notify.alert_failed",
    "notify.event_done_sent",
    "notify.event_done_failed",
    "notify.run_sent",
    "notify.run_failed",
    "notify.start_gate_wait_sent",
    "notify.start_gate_wait_failed",
    "notify.reset_recovered_sent",
    "notify.reset_recovered_failed",
    "device.reconnect_retry",
)


def _main_console_prefixes() -> tuple[str, ...]:
    prefixes = list(_MAIN_CONSOLE_PREFIXES)
    for key in _CONSOLE_PROMPT_KEYS:
        rendered = t(key)
        if rendered == key:
            continue
        static_head = rendered.split("{", 1)[0].strip()
        if len(static_head) >= 2 and static_head not in prefixes:
            prefixes.append(static_head)
    return tuple(prefixes)


def summarize_log_line(raw_line: str) -> str | None:
    """Return a concise user-facing prompt for frontends, or None for verbose log-only lines."""
    line = raw_line.strip()
    if not line:
        return None
    match = _STRUCTURED_LOG_RE.match(line)
    if match:
        _stamp, event, payload_text = match.group(1), match.group(2), (match.group(3) or "").strip()
        payload: dict[str, object] = {}
        if payload_text.startswith("{") and payload_text.endswith("}"):
            try:
                parsed = ast.literal_eval(payload_text)
                if isinstance(parsed, dict):
                    payload = parsed
            except (SyntaxError, ValueError):
                payload = {}
        if event == "chapter-confirmed":
            ch = payload.get("chapter", "?")
            end_ch = payload.get("end_chapter")
            chs = payload.get("completed_chapters", 0)
            evs = payload.get("completed_events", 0)
            partial = payload.get("partial_events", 0)
            if payload.get("continuous"):
                if isinstance(ch, int) and isinstance(end_ch, int) and end_ch > ch:
                    return t("feed.chapter_confirmed_continuous_range", start=ch, end=end_ch)
                return t("feed.chapter_confirmed_continuous_single", chapter=ch)
            if payload.get("goal_mode") == "chapters":
                return t(
                    "feed.chapter_confirmed_chapters",
                    chapter=ch,
                    chapters=chs,
                    events=evs,
                    partial=partial,
                )
            return t("feed.chapter_confirmed_default", chapter=ch, chapters=chs)
        if event == "event-confirmed":
            title = str(payload.get("event_title") or t("feed.event_fallback_title"))
            evs = payload.get("completed_events", 0)
            chs = payload.get("completed_chapters", 0)
            partial = payload.get("partial_events", 0)
            if payload.get("goal_mode") == "chapters":
                return t(
                    "feed.event_confirmed_chapters",
                    title=title,
                    chapters=chs,
                    events=evs,
                    partial=partial,
                )
            return t("feed.event_confirmed_default", title=title, events=evs)
        if event == "reset-recovery-start":
            return t("feed.reset_recovery_start")
        if event == "reset-app-restart":
            return t("feed.reset_app_restart")
        if event == "reset-recovery-reached-home":
            return t("feed.reset_recovery_reached_home")
        if event == "event-locked-deferred":
            title = str(payload.get("event_title") or t("feed.event_fallback_title"))
            cond = str(payload.get("condition") or "").strip()
            if cond:
                return t("feed.event_locked_deferred", title=title, condition=cond)
            return t("feed.event_locked_deferred_unknown", title=title)
        if event == "locked-dependency-satisfied":
            title = str(payload.get("unlocked_event") or t("feed.event_fallback_title"))
            return t("feed.locked_dependency_satisfied", title=title)
        if event == "download-dialog-seen":
            return t("feed.download_dialog_seen")
        if event == "notice-dialog-seen":
            return t("feed.notice_dialog_seen")
        if event in {"network-error-retry", "network-error-retry-tap"}:
            attempt = payload.get("attempt", "?")
            return t("feed.network_error_retry", attempt=attempt)
        return None

    if line.startswith(_main_console_prefixes()):
        return line
    return None


def probe_device_identity(layout: Paths, target_serial: str) -> ProbedDevice:
    """Connect read-only to ``target_serial`` and read its stable device_id + model + display baseline."""
    from .device_io import AdbClient

    client = AdbClient(layout, target_serial, reconnect_backoffs=())
    client.start()

    def _safe_shell(*args: str) -> str:
        try:
            return client.shell(args, timeout=8.0).strip()
        except Exception:  # noqa: BLE001
            return ""

    android_id = _safe_shell("settings", "get", "secure", "android_id")
    if android_id.lower() in {"", "null", "none"}:
        android_id = _safe_shell("getprop", "ro.serialno")
    device_id = android_id or target_serial

    market = (
        _safe_shell("getprop", "ro.product.marketname")
        or _safe_shell("getprop", "ro.product.vendor.marketname")
        or _safe_shell("getprop", "ro.vivo.market.name")
    )
    brand = _safe_shell("getprop", "ro.product.brand")
    model = _safe_shell("getprop", "ro.product.model")
    if market:
        default_name = market
    elif brand and model:
        default_name = model if model.lower().startswith(brand.lower()) else f"{brand} {model}"
    else:
        default_name = model or target_serial

    screen_timeout_ms = client.get_screen_off_timeout()
    screen_brightness, screen_brightness_mode = client.get_screen_brightness()

    return ProbedDevice(
        device_id=device_id,
        default_name=default_name,
        address=target_serial,
        screen_timeout_ms=screen_timeout_ms,
        screen_brightness=screen_brightness,
        screen_brightness_mode=screen_brightness_mode,
    )


def discover_wireless_targets(layout: Paths) -> list[str]:
    from .device_io import wireless_services

    try:
        services = wireless_services(layout)
    except Exception:  # noqa: BLE001
        return []
    return sorted({item.address for item in services})


class AppBackend:
    """Central UI-agnostic facade powering console and future GUI frontends."""

    def __init__(
        self,
        layout: Paths,
        *,
        probe_fn: ProbeDeviceFn = probe_device_identity,
        discover_wireless_fn: DiscoverWirelessFn = discover_wireless_targets,
        display_guard: DisplaySessionGuard | None = None,
        popen_fn: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    ) -> None:
        self.layout = layout
        self.probe_fn = probe_fn
        self.discover_wireless_fn = discover_wireless_fn
        self.display_guard = display_guard if display_guard is not None else DisplaySessionGuard(layout)
        self.popen_fn = popen_fn
        self.registry = DeviceRegistry.load(layout.work)
        self.occupancy = DeviceOccupancyStore(layout.work)
        self._occupied_device_id: str | None = None
        self._session_device_id: str | None = None
        self._live_serial_by_device_id: dict[str, str] = {}
        atexit.register(self.occupancy.release_all_owned)

        self._run_lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._stop_file: Path | None = None
        self._stop_requested = False
        self._last_exit_code: int | None = None
        self._recent_logs: deque[str] = deque(maxlen=500)
        self._recent_events: deque[RunEvent] = deque(maxlen=200)
        self._subscribers: list[EventCallback] = []
        self._sub_lock = threading.Lock()
        self._last_high_temp_bark_at: float = 0.0

    # ---------- state & environment ----------
    @property
    def live_log_path(self) -> Path:
        active = self.active_device()
        tag = safe_device_tag(active.device_id) if active is not None else ""
        filename = f"live_console_{tag}.log" if tag else LIVE_LOG_FILENAME
        path = self.layout.work / "runs" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def is_running(self) -> bool:
        with self._run_lock:
            return self._proc is not None and self._proc.poll() is None

    def get_environment_status(self) -> EnvironmentStatus:
        return EnvironmentStatus(
            adb_ready=find_adb(self.layout) is not None,
            ocr_model_ready=(self.layout.ocr_model_dir() / "det.onnx").is_file(),
            bark_enabled=load_bark_config(self.layout.work) is not None,
            timeout_guard_active=self.display_guard.is_timeout_active,
        )

    def get_state_snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of devices, env, and task status for GUIs."""
        env = self.get_environment_status()
        active = self.active_device()
        return {
            "active_device": active.to_dict() if active else None,
            "devices": [d.to_dict() for d in self.registry.devices],
            "environment": asdict(env),
            "task": {
                "running": self.is_running,
                "stop_requested": self._stop_requested,
                "last_exit_code": self._last_exit_code,
            },
            "recent_summaries": [
                {"kind": ev.kind, "timestamp": ev.timestamp, "message": ev.message}
                for ev in list(self._recent_events)[-40:]
            ],
        }

    def get_recent_logs(self, limit: int = 200) -> list[str]:
        return list(self._recent_logs)[-max(1, limit) :]

    # ---------- devices ----------
    def list_devices(self) -> list[SavedDevice]:
        return list(self.registry.devices)

    def active_device(self) -> SavedDevice | None:
        if self._session_device_id:
            pinned = self.registry.find_by_device_id(self._session_device_id)
            if pinned is not None:
                return pinned
        return self.registry.active_device()

    def set_session_active_device(self, name: str) -> SavedDevice | None:
        target = next((d for d in self.registry.devices if d.name == name), None)
        if target is None:
            return None
        self._session_device_id = target.device_id
        self.registry.active = target.name
        self.registry.save(self.layout.work)
        return target

    @property
    def occupied_device_id(self) -> str | None:
        return self._occupied_device_id

    def discover_wireless(self) -> list[str]:
        return self.discover_wireless_fn(self.layout)

    def list_connected_adb_devices(self) -> list[dict[str, str]]:
        adb_path = find_adb(self.layout)
        if adb_path is None:
            return []
        try:
            devices = list_adb_devices(adb_path)
        except Exception:  # noqa: BLE001
            return []
        return [{"serial": d.serial, "state": d.state, "model": d.model or t("feed.device_model_unknown")} for d in devices]

    def probe_device(self, target_serial: str) -> ProbedDevice:
        return self.probe_fn(self.layout, target_serial)

    def register_device(self, device: SavedDevice, *, make_active: bool = True) -> SavedDevice | None:
        """Register a new device; returns existing device if duplicate device_id, else None."""
        existing = self.registry.register(device, make_active=make_active)
        if existing is not None:
            return existing
        saved = self.registry.find_by_device_id(device.device_id)
        if make_active and saved is not None:
            self._session_device_id = saved.device_id
        self.registry.save(self.layout.work)
        return None

    def is_device_occupied_by_other(self, device_id: str) -> bool:
        return self.occupancy.is_occupied_by_other(device_id)

    def acquire_device_occupancy(self, device_id: str, device_name: str = "") -> bool:
        if self._occupied_device_id and self._occupied_device_id != device_id:
            self.occupancy.release(self._occupied_device_id)
            self._occupied_device_id = None
        if self.occupancy.acquire(device_id, device_name):
            self._occupied_device_id = device_id
            self._session_device_id = device_id
            return True
        return False

    def release_device_occupancy(self) -> None:
        if self._occupied_device_id:
            self.occupancy.release(self._occupied_device_id)
            self._occupied_device_id = None
        self.occupancy.release_all_owned()

    def scan_online_devices(self) -> OnlineScanResult:
        """Probe all wired/wireless reachable devices and classify them strictly by serial (device_id)."""
        self.registry = DeviceRegistry.load(self.layout.work)
        candidates: list[str] = []
        seen_serials: set[str] = set()

        def _add(serial: str | None) -> None:
            s = (serial or "").strip()
            if s and s not in seen_serials:
                seen_serials.add(s)
                candidates.append(s)

        for item in self.list_connected_adb_devices():
            if item.get("state") == "device":
                _add(item.get("serial"))
        for addr in self.discover_wireless():
            _add(addr)
        for dev in self.registry.devices:
            if dev.address:
                _add(dev.address)

        reachable_by_id: dict[str, str] = {}

        def _probe_one(serial: str) -> tuple[str, str] | None:
            try:
                probed = self.probe_fn(self.layout, serial)
                if probed.device_id:
                    return probed.device_id, serial
            except Exception:  # noqa: BLE001
                return None
            return None

        if candidates:
            with ThreadPoolExecutor(max_workers=min(4, len(candidates))) as pool:
                for res in pool.map(_probe_one, candidates):
                    if res is not None:
                        dev_id, live_serial = res
                        reachable_by_id.setdefault(dev_id, live_serial)

        self._live_serial_by_device_id.update(reachable_by_id)
        address_updated = False
        for idx, saved_dev in enumerate(list(self.registry.devices)):
            live_s = reachable_by_id.get(saved_dev.device_id)
            if (
                live_s
                and ":" in live_s
                and saved_dev.connection in {"wireless", "auto"}
                and saved_dev.address != live_s
            ):
                self.registry.devices[idx] = SavedDevice(
                    name=saved_dev.name,
                    device_id=saved_dev.device_id,
                    connection=saved_dev.connection,
                    address=live_s,
                    dim_screen_on_read=saved_dev.dim_screen_on_read,
                    sleep_on_complete=saved_dev.sleep_on_complete,
                    default_timeout_ms=saved_dev.default_timeout_ms,
                    default_brightness=saved_dev.default_brightness,
                    default_brightness_mode=saved_dev.default_brightness_mode,
                )
                address_updated = True
        if address_updated:
            self.registry.save(self.layout.work)
        registered_by_id = {d.device_id: d for d in self.registry.devices}

        available_registered: list[SavedDevice] = []
        occupied_registered: list[SavedDevice] = []
        unregistered_online: list[tuple[str, str]] = []

        for dev_id, live_serial in reachable_by_id.items():
            saved = registered_by_id.get(dev_id)
            if saved is None:
                unregistered_online.append((live_serial, dev_id))
            elif self.is_device_occupied_by_other(dev_id):
                occupied_registered.append(saved)
            else:
                available_registered.append(saved)

        return OnlineScanResult(
            total_online_count=len(reachable_by_id),
            available_registered=available_registered,
            occupied_registered=occupied_registered,
            unregistered_online=unregistered_online,
        )

    def select_device(self, name: str) -> tuple[bool, str]:
        target = next((d for d in self.registry.devices if d.name == name), None)
        if target is None:
            return False, t("feed.device_not_found", name=name)
        if self.is_device_occupied_by_other(target.device_id):
            return False, t("wizard.step3.err_occupied", name=target.name)
        self._session_device_id = target.device_id
        self.registry.active = name
        self.registry.save(self.layout.work)
        self.acquire_device_occupancy(target.device_id, target.name)
        return self.activate_display_timeout()

    def update_device(
        self,
        name: str,
        *,
        new_name: str | None = None,
        dim_screen_on_read: bool | None = None,
        sleep_on_complete: bool | None = None,
        address: str | None = None,
    ) -> SavedDevice | None:
        target = next((d for d in self.registry.devices if d.name == name), None)
        if target is None:
            return None
        requested_name = (new_name or "").strip() or target.name
        final_name = self.registry.unique_name(requested_name, exclude_device_id=target.device_id)
        updated = SavedDevice(
            name=final_name,
            device_id=target.device_id,
            connection=target.connection,
            address=target.address if address is None else address,
            dim_screen_on_read=target.dim_screen_on_read
            if dim_screen_on_read is None
            else dim_screen_on_read,
            sleep_on_complete=target.sleep_on_complete if sleep_on_complete is None else sleep_on_complete,
            default_timeout_ms=target.default_timeout_ms,
            default_brightness=target.default_brightness,
            default_brightness_mode=target.default_brightness_mode,
        )
        was_active = (
            target.device_id == self._session_device_id
            or target.name == self.registry.active
        )
        self.registry.devices = [
            updated if d.device_id == target.device_id else d for d in self.registry.devices
        ]
        if was_active or self.registry.active is None:
            self.registry.active = updated.name
        self.registry.save(self.layout.work)
        return updated

    def remove_device(self, name: str) -> bool:
        target = next((d for d in self.registry.devices if d.name == name), None)
        if target is not None and (
            target.device_id == self._occupied_device_id
            or (self.is_running and self.active_device() is not None and target.device_id == self.active_device().device_id)
        ):
            return False
        removed = self.registry.remove(name)
        if removed:
            if target is not None and target.device_id == self._session_device_id:
                self._session_device_id = None
            self.registry.save(self.layout.work)
        return removed

    # ---------- display protection ----------
    def get_active_original_timeout_ms(self) -> int | None:
        """Return the real pre-guard screen-off timeout (ms) for the active device."""
        if self.display_guard.original_timeout_ms:
            return self.display_guard.original_timeout_ms
        active = self.active_device()
        return active.default_timeout_ms if active is not None else None

    def _backfill_active_baseline(
        self,
        *,
        timeout_ms: int | None = None,
        brightness: int | None = None,
        brightness_mode: int | None = None,
    ) -> bool:
        active = self.active_device()
        if active is None:
            return False
        new_to = active.default_timeout_ms if active.default_timeout_ms is not None else timeout_ms
        new_br = active.default_brightness if active.default_brightness is not None else brightness
        new_bm = active.default_brightness_mode if active.default_brightness_mode is not None else brightness_mode
        if (
            new_to == active.default_timeout_ms
            and new_br == active.default_brightness
            and new_bm == active.default_brightness_mode
        ):
            return False
        updated = SavedDevice(
            name=active.name,
            device_id=active.device_id,
            connection=active.connection,
            address=active.address,
            dim_screen_on_read=active.dim_screen_on_read,
            sleep_on_complete=active.sleep_on_complete,
            default_timeout_ms=new_to,
            default_brightness=new_br,
            default_brightness_mode=new_bm,
        )
        self.registry.upsert(updated, make_active=True)
        self.registry.save(self.layout.work)
        return True

    def verify_active_device_connected(self) -> tuple[bool, str]:
        """Verify that the currently selected device is reachable over ADB and not occupied."""
        from .device_io import AdbClient

        active = self.active_device()
        if active is None:
            return False, t("wizard.step3.err_no_device")
        if self.is_device_occupied_by_other(active.device_id):
            return False, t("wizard.step3.err_occupied", name=active.name)
        serial = self._resolve_active_serial()
        if not serial:
            return False, t("wizard.step3.err_not_found", name=active.name)
        try:
            client = AdbClient(self.layout, serial, reconnect_backoffs=())
            client.start()
            out = client.shell(("echo", "ok"), timeout=5.0).strip()
            if "ok" not in out:
                return False, t("wizard.step3.err_connect_failed", name=active.name, detail=out or "no response")
            self._live_serial_by_device_id[active.device_id] = serial
            if ":" in serial and active.connection in {"wireless", "auto"} and active.address != serial:
                self.update_device(active.name, address=serial)
            if not self.acquire_device_occupancy(active.device_id, active.name):
                return False, t("wizard.step3.err_occupied", name=active.name)
            return True, serial
        except Exception as exc:  # noqa: BLE001
            return False, t("wizard.step3.err_connect_failed", name=active.name, detail=str(exc))

    def activate_display_timeout(self) -> tuple[bool, str]:
        active = self.active_device()
        if active is None:
            return False, ""
        resolved_addr = self._live_serial_by_device_id.get(active.device_id) or active.address
        ok, msg = self.display_guard.activate_for_device(
            connection=active.connection,
            address=resolved_addr,
            fallback_timeout_ms=active.default_timeout_ms,
        )
        if self.display_guard.original_timeout_ms:
            self._backfill_active_baseline(timeout_ms=self.display_guard.original_timeout_ms)
        return ok, msg

    def restore_display_timeout(self) -> tuple[bool, str]:
        return self.display_guard.restore_all()

    # ---------- notifications ----------
    def get_bark_settings(self) -> tuple[bool, str]:
        """Return ``(enabled, raw_key)`` from ``work/notify.json`` even when disabled."""
        cfg_path = self.layout.work / NOTIFY_CONFIG_FILENAME
        if cfg_path.is_file():
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    key = str(data.get("bark_url") or data.get("bark_key") or "").strip()
                    enabled = bool(data.get("enabled", True)) and bool(key)
                    return enabled, key
            except (OSError, json.JSONDecodeError):
                pass
        cfg = load_bark_config(self.layout.work)
        if cfg is not None:
            return True, cfg.endpoint
        return False, ""

    def get_bark_key(self) -> str:
        cfg = load_bark_config(self.layout.work)
        return cfg.endpoint if cfg is not None else ""

    def set_bark_config(self, *, enabled: bool, bark_key: str) -> None:
        save_bark_config(self.layout.work, enabled=enabled, bark_key=bark_key)

    def get_locale(self) -> str:
        return load_saved_locale(self.layout.work)

    def set_locale(self, locale: str) -> str:
        set_locale(locale)
        actual = get_i18n().locale
        save_locale_preference(self.layout.work, actual)
        return actual

    def get_min_battery_percent(self, default: int = 15) -> int:
        pref_path = self.layout.work / PREFERENCES_FILENAME
        if not pref_path.is_file():
            return default
        try:
            data = json.loads(pref_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                raw = data.get("min_battery_percent")
                if isinstance(raw, int) and not isinstance(raw, bool):
                    return max(0, min(40, raw))
        except (OSError, json.JSONDecodeError):
            pass
        return default

    def set_min_battery_percent(self, value: int) -> int:
        clamped = max(0, min(40, int(value)))
        self.layout.work.mkdir(parents=True, exist_ok=True)
        pref_path = self.layout.work / PREFERENCES_FILENAME
        payload: dict[str, Any] = {}
        if pref_path.is_file():
            try:
                existing = json.loads(pref_path.read_text(encoding="utf-8"))
                if isinstance(existing, dict):
                    payload = existing
            except (OSError, json.JSONDecodeError):
                payload = {}
        payload["min_battery_percent"] = clamped
        tmp = pref_path.with_name(f"{pref_path.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, pref_path)
        return clamped

    def send_test_bark(self) -> tuple[bool, str]:
        cfg = load_bark_config(self.layout.work)
        if cfg is None:
            return False, t("feed.bark_not_configured")
        return send_bark_notification(
            cfg,
            title=t("notify.test_title"),
            body=t("notify.test_body"),
        )

    def send_high_temp_bark(
        self,
        temperature_c: float,
        device_name: str,
        *,
        cooldown_s: float = 600.0,
    ) -> tuple[bool, str]:
        """Send a high-temperature Bark alert without stopping the running task."""
        now = time.monotonic()
        if now - self._last_high_temp_bark_at < cooldown_s:
            return False, "cooldown"
        cfg = load_bark_config(self.layout.work)
        if cfg is None:
            return False, "unconfigured"
        self._last_high_temp_bark_at = now
        return send_bark_notification(
            cfg,
            title=t("notify.high_temp_title"),
            body=t("notify.high_temp_body", device=device_name, temp=f"{temperature_c:.1f}"),
            level="timeSensitive",
        )

    # ---------- live telemetry & preview frame ----------
    def _resolve_active_serial(self) -> str | None:
        active = self.active_device()
        if active is not None:
            live = self._live_serial_by_device_id.get(active.device_id)
            if live:
                return live
            if active.address:
                return active.address
        discovered = self.discover_wireless()
        if len(discovered) == 1:
            return discovered[0]
        connected = self.list_connected_adb_devices()
        online = [d["serial"] for d in connected if d.get("state") == "device"]
        return online[0] if len(online) == 1 else None

    def read_device_telemetry(self) -> DeviceTelemetry | None:
        """Read live battery, temperature, charging state, and screen resolution."""
        from .device_io import AdbClient

        serial = self._resolve_active_serial()
        if not serial:
            return None
        try:
            client = AdbClient(self.layout, serial, reconnect_backoffs=())
            client.start()
            pct, temp_c, is_charging = client.get_battery_info()
            active = self.active_device()
            if active is not None and (
                active.default_timeout_ms is None or active.default_brightness is None
            ):
                orig_to = self.display_guard.original_timeout_ms
                if orig_to is None and not self.display_guard.is_timeout_active:
                    try:
                        orig_to = client.get_screen_off_timeout()
                    except Exception:  # noqa: BLE001
                        orig_to = None
                br, bm = None, None
                if active.default_brightness is None:
                    try:
                        br, bm = client.get_screen_brightness()
                    except Exception:  # noqa: BLE001
                        br, bm = None, None
                self._backfill_active_baseline(
                    timeout_ms=orig_to,
                    brightness=br,
                    brightness_mode=bm,
                )
            w, h = None, None
            try:
                out = client.shell(("wm", "size"), timeout=5.0)
                match = re.search(r"(\d+)\s*x\s*(\d+)", out)
                if match:
                    w, h = int(match.group(1)), int(match.group(2))
            except Exception:  # noqa: BLE001
                pass
            return DeviceTelemetry(
                battery_percent=pct,
                temperature_c=temp_c,
                is_charging=is_charging,
                screen_width=w,
                screen_height=h,
                resolved_address=serial,
            )
        except Exception:  # noqa: BLE001
            return None

    def capture_idle_screenshot(self) -> bytes | None:
        """Capture a single PNG screenshot from the active device for preview."""
        from .device_io import AdbClient

        serial = self._resolve_active_serial()
        if not serial:
            return None
        try:
            client = AdbClient(self.layout, serial, reconnect_backoffs=())
            client.start()
            img = client.screenshot()
            import io

            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
        except Exception:  # noqa: BLE001
            return None

    def get_latest_run_frame_path(self) -> Path | None:
        """Return the newest PNG frame captured by the running story engine, if any."""
        runs_dir = self.layout.work / "runs"
        if not runs_dir.is_dir():
            return None
        run_dirs = sorted(
            (p for p in runs_dir.iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for run_dir in run_dirs[:3]:
            pngs = sorted(run_dir.glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
            if pngs:
                return pngs[0]
        return None

    def read_latest_live_preview(self) -> tuple[bytes, str, float] | None:
        """Read the latest live preview frame ``(image_bytes, kind, mtime)`` written by StoryAutomation."""
        active = self.active_device()
        tag = safe_device_tag(active.device_id) if active is not None else ""
        candidates: list[tuple[Path, Path]] = []
        if tag:
            candidates.append(
                (
                    self.layout.work / f"latest_preview_{tag}.jpg",
                    self.layout.work / f"latest_preview_{tag}.json",
                )
            )
        candidates.append(
            (
                self.layout.work / "latest_preview.jpg",
                self.layout.work / "latest_preview.json",
            )
        )
        for img_path, meta_path in candidates:
            if img_path.is_file():
                try:
                    mtime = img_path.stat().st_mtime
                    data = img_path.read_bytes()
                    kind = ""
                    if meta_path.is_file():
                        meta = json.loads(meta_path.read_text(encoding="utf-8"))
                        if isinstance(meta, dict):
                            kind = str(meta.get("kind") or "")
                    if data:
                        return data, kind, mtime
                except (OSError, ValueError):
                    pass
        if tag:
            return None
        fallback = self.get_latest_run_frame_path()
        if fallback is not None and fallback.is_file():
            try:
                return fallback.read_bytes(), "", fallback.stat().st_mtime
            except OSError:
                return None
        return None

    def provision_missing_tools(self) -> tuple[bool, str]:
        """Run the local tool-provisioning script safely, never raising on network failure."""
        dl_py = self.layout.root / "scripts" / "download_tools.py"
        ps1_script = self.layout.root / "scripts" / "setup_tools.ps1"
        if not getattr(sys, "frozen", False) and dl_py.is_file():
            cmd = [sys.executable, "-X", "utf8", str(dl_py), "--only", "adb", "--only", "ocr"]
        elif ps1_script.is_file():
            cmd = [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps1_script),
            ]
        else:
            return False, t("feed.provision_script_missing")
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(self.layout.root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                check=False,
                creationflags=_CREATE_NO_WINDOW,
            )
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
        env = self.get_environment_status()
        if proc.returncode == 0 and env.adb_ready and env.ocr_model_ready:
            return True, "ok"
        err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        return False, err[:240]

    # ---------- event subscriptions & async task execution ----------
    def subscribe(self, callback: EventCallback) -> Callable[[], None]:
        with self._sub_lock:
            self._subscribers.append(callback)

        def _unsubscribe() -> None:
            with self._sub_lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)

        return _unsubscribe

    def _emit(self, event: RunEvent) -> None:
        if event.kind in {"summary", "status", "finished"}:
            self._recent_events.append(event)
        with self._sub_lock:
            subs = list(self._subscribers)
        for cb in subs:
            try:
                cb(event)
            except Exception:  # noqa: BLE001 - isolate subscriber errors
                pass

    def start_run(self, req: RunRequest) -> tuple[bool, str]:
        """Launch a story-reading subprocess asynchronously and stream its output."""
        with self._run_lock:
            if self._proc is not None and self._proc.poll() is None:
                return False, t("feed.run_already_running")
            active = self.active_device()
            resolved_serial = (
                self._live_serial_by_device_id.get(active.device_id)
                if active is not None
                else None
            )
            address = (
                req.address
                if req.address is not None
                else (resolved_serial or (active.address if active else None) or self._resolve_active_serial())
            )
            dim_screen = req.dim_screen or bool(active and active.dim_screen_on_read)
            sleep_on_complete = req.sleep_on_complete or bool(active and active.sleep_on_complete)
            managed_timeout = req.managed_timeout or self.display_guard.is_timeout_active

            stop_tag = safe_device_tag(active.device_id) if active is not None else ""
            stop_suffix = f".{stop_tag}" if stop_tag else ""
            stop_file = self.layout.work / f"app_stop.{os.getpid()}{stop_suffix}.request"
            stop_file.unlink(missing_ok=True)
            cmd = build_run_command(
                sys.executable,
                mode=req.mode,
                count=req.count,
                address=address,
                stop_file=stop_file,
                dim_screen=dim_screen,
                managed_timeout=managed_timeout,
                sleep_on_complete=sleep_on_complete,
                min_battery_percent=req.min_battery_percent,
            )
            dev_label = active.name if active else t("feed.wireless_auto_discover")
            count_suffix = f" ({req.count})" if req.count else ""
            banner = (
                f"\n{'=' * 68}\n"
                f"[{time.strftime('%H:%M:%S')}] "
                f"{t('feed.run_banner', device=dev_label, mode=req.mode, count_suffix=count_suffix)}\n"
                f"{'=' * 68}\n"
            )
            log_path = self.live_log_path
            try:
                log_path.write_text(banner, encoding="utf-8")
            except OSError:
                pass

            popen_kwargs: dict[str, Any] = {
                "cwd": str(self.layout.root),
                "env": build_child_env(
                    self.layout,
                    device_id=active.device_id if active is not None else None,
                ),
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
            }
            if self.popen_fn is subprocess.Popen and _CREATE_NO_WINDOW:
                popen_kwargs["creationflags"] = _CREATE_NO_WINDOW
            proc = self.popen_fn(cmd, **popen_kwargs)
            self._proc = proc
            self._stop_file = stop_file
            self._stop_requested = False
            self._last_exit_code = None

        self._emit(
            RunEvent(
                kind="status",
                timestamp=time.strftime("%H:%M:%S"),
                message=t("feed.run_started_status", device=dev_label, mode=req.mode),
                data={"running": True, "mode": req.mode, "count": req.count},
            )
        )

        def _watch_process() -> None:
            if proc.stdout is not None:
                with log_path.open("a", encoding="utf-8") as log_fh:
                    for raw in proc.stdout:
                        text = (
                            raw.decode("utf-8", errors="replace")
                            if isinstance(raw, (bytes, bytearray))
                            else str(raw)
                        )
                        log_fh.write(text)
                        log_fh.flush()
                        stripped = text.rstrip("\r\n")
                        self._recent_logs.append(stripped)
                        now_str = time.strftime("%H:%M:%S")
                        self._emit(RunEvent(kind="log", timestamp=now_str, message=stripped, data={}))
                        parsed = parse_structured_log(stripped)
                        if parsed is not None:
                            _stamp, ev_name, ev_payload = parsed
                            self._emit(
                                RunEvent(
                                    kind="metric",
                                    timestamp=now_str,
                                    message=ev_name,
                                    data=ev_payload,
                                )
                            )
                        summary = summarize_log_line(stripped)
                        if summary:
                            self._emit(RunEvent(kind="summary", timestamp=now_str, message=summary, data={}))
            rc = proc.wait()
            try:
                with log_path.open("a", encoding="utf-8") as log_fh:
                    log_fh.write(
                        f"\n[{time.strftime('%H:%M:%S')}] {t('feed.run_finished_banner', code=rc)}\n"
                    )
            except OSError:
                pass
            stop_file.unlink(missing_ok=True)
            with self._run_lock:
                self._last_exit_code = rc
                self._proc = None
                self._stop_file = None
            self._emit(
                RunEvent(
                    kind="finished",
                    timestamp=time.strftime("%H:%M:%S"),
                    message=t("feed.run_finished_status", code=rc),
                    data={"exit_code": rc},
                )
            )

        threading.Thread(target=_watch_process, name="sw-backend-runner", daemon=True).start()
        return True, t("feed.run_started_toast")

    def request_stop(self) -> tuple[bool, str]:
        """Request graceful stop (uses game SKIP if currently inside a story chapter)."""
        with self._run_lock:
            if self._proc is None or self._proc.poll() is not None or self._stop_file is None:
                return False, t("feed.stop_not_running")
            if self._stop_requested:
                return True, t("feed.stop_already_requested")
            self._stop_file.parent.mkdir(parents=True, exist_ok=True)
            self._stop_file.write_text("user-stop\n", encoding="utf-8")
            self._stop_requested = True
        self._emit(
            RunEvent(
                kind="status",
                timestamp=time.strftime("%H:%M:%S"),
                message=t("feed.stop_requested_status"),
                data={"stop_requested": True},
            )
        )
        return True, t("feed.stop_requested_toast")

    def shutdown(self) -> tuple[bool, str]:
        """Cleanly restore display settings and release device occupancy when the frontend exits."""
        try:
            return self.restore_display_timeout()
        finally:
            self.release_device_occupancy()
