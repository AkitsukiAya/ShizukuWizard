"""Minimal ADB transport for a single authorized Android device.

This module only sends normal Android input events and reads a screenshot.
It does not change resolution, DPI, app data, or any system setting.
Input calls are throttled to a quiet human-speed cadence.
"""

from __future__ import annotations

import io
import re
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from .adb import AdbError, find_adb, parse_adb_devices
from .i18n import t
from .paths import Paths

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RECONNECT_BACKOFFS: tuple[float, ...] = (2.0, 4.0, 8.0, 15.0)


class DeviceError(RuntimeError):
    """Device is not connected, authorized, or returned an invalid response."""


@dataclass(frozen=True, slots=True)
class MdnsService:
    name: str
    service: str
    address: str


def parse_mdns_services(output: str) -> list[MdnsService]:
    """Parse `adb mdns services` lines into structured records."""
    services: list[MdnsService] = []
    for raw in output.splitlines():
        parts = raw.strip().split("\t")
        if len(parts) != 3:
            parts = raw.strip().split()
        if len(parts) < 3 or not parts[-1].count(":") == 1:
            continue
        name, kind, address = parts[0].strip(), parts[1].strip(), parts[-1].strip()
        if kind.startswith("_adb"):
            services.append(MdnsService(name=name, service=kind, address=address))
    return services


class AdbClient:
    """Thin synchronous ADB client with no display-setting operations."""

    def __init__(
        self,
        layout: Paths,
        serial: str,
        *,
        min_input_interval: float = 0.50,
        command_timeout: float = 20.0,
        reconnect_backoffs: Sequence[float] = RECONNECT_BACKOFFS,
    ) -> None:
        adb_path = find_adb(layout)
        if adb_path is None:
            raise DeviceError(t("device.err_no_adb"))
        self.layout = layout
        self.adb_path: Path = adb_path
        self.serial = serial.strip()
        self.min_input_interval = max(0.0, min_input_interval)
        self.command_timeout = command_timeout
        self.reconnect_backoffs = tuple(max(0.0, float(v)) for v in reconnect_backoffs)
        self._last_input = 0.0
        self.last_input_elapsed = float("inf")

    def _run(
        self, args: Sequence[str], *, timeout: float | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        try:
            return subprocess.run(
                [str(self.adb_path), *args],
                capture_output=True,
                timeout=timeout or self.command_timeout,
                check=False,
                creationflags=_CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired as exc:
            raise DeviceError(t("device.err_adb_timeout", args=args[:3])) from exc
        except OSError as exc:
            raise DeviceError(t("device.err_adb_launch", error=exc)) from exc

    def _host(self, *args: str, timeout: float | None = None) -> subprocess.CompletedProcess[bytes]:
        return self._run(args, timeout=timeout)

    def _device(self, *args: str, timeout: float | None = None) -> subprocess.CompletedProcess[bytes]:
        return self._run(("-s", self.serial, *args), timeout=timeout)

    def start(self) -> None:
        """Start the local ADB daemon and require exactly the chosen device."""
        if not self.serial:
            raise DeviceError(t("device.err_no_serial"))
        self._host("start-server")
        state = self._device("get-state")
        if state.returncode != 0 or state.stdout.decode("utf-8", "replace").strip() != "device":
            # Wireless debugging ports change after it is turned back on.
            # Try one direct reconnect to the address supplied by the caller.
            if ":" in self.serial:
                self._host("connect", self.serial, timeout=20.0)
            state = self._device("get-state")
        stderr = state.stderr.decode("utf-8", "replace").strip()
        if state.returncode != 0 or state.stdout.decode("utf-8", "replace").strip() != "device":
            detail = stderr or self._list_devices_text()
            raise DeviceError(t("device.err_not_connected", serial=self.serial, detail=detail))

    def _list_devices_text(self) -> str:
        out = self._host("devices", "-l").stdout.decode("utf-8", "replace")
        devices = parse_adb_devices(out)
        return "; ".join(f"{d.serial}={d.state}" for d in devices) or "ADB 列表为空"

    def describe(self) -> list[str]:
        out = self._host("devices", "-l").stdout.decode("utf-8", "replace")
        return [f"{d.serial} {d.state} model={d.model}" for d in parse_adb_devices(out)]

    def shell(self, args: Sequence[str], *, timeout: float | None = None) -> str:
        result = self._device("shell", *args, timeout=timeout)
        if result.returncode != 0:
            raise DeviceError(result.stderr.decode("utf-8", "replace").strip() or f"shell 失败：{args[:2]}")
        return result.stdout.decode("utf-8", "replace").strip()

    def reconnect(self) -> bool:
        """Attempt one ADB daemon + wireless reconnect cycle; return True if online."""
        try:
            self._host("start-server")
            if ":" in self.serial:
                self._host("connect", self.serial, timeout=20.0)
            state = self._device("get-state", timeout=10.0)
        except DeviceError:
            return False
        return state.returncode == 0 and state.stdout.decode("utf-8", "replace").strip() == "device"

    def _run_with_reconnect(self, action_name: str, fn: Any) -> Any:
        """Run a single device operation; on transport error, retry with exponential backoff."""
        last_exc: DeviceError | None = None
        attempts = len(self.reconnect_backoffs) + 1
        for attempt in range(attempts):
            try:
                return fn()
            except DeviceError as exc:
                last_exc = exc
                if attempt >= len(self.reconnect_backoffs):
                    break
                delay = self.reconnect_backoffs[attempt]
                print(
                    t(
                        "device.reconnect_retry",
                        attempt=attempt + 1,
                        total=len(self.reconnect_backoffs),
                        action=action_name,
                        delay=f"{delay:.0f}",
                        serial=self.serial,
                    ),
                    flush=True,
                )
                if delay > 0:
                    time.sleep(delay)
                self.reconnect()
        assert last_exc is not None
        raise DeviceError(
            t(
                "device.err_reconnect_exhausted",
                action=action_name,
                count=len(self.reconnect_backoffs),
                error=last_exc,
            )
        ) from last_exc

    def is_package_installed(self, package: str) -> bool:
        """Return True if the given Android package is installed on the target device."""
        result = self._device("shell", "pm", "path", package, timeout=15.0)
        if result.returncode != 0:
            # pm path returns exit code 1 when package is absent; distinguish transport error.
            stderr = result.stderr.decode("utf-8", "replace").strip()
            if stderr and ("not found" in stderr.lower() or "offline" in stderr.lower()):
                raise DeviceError(f"检查游戏安装状态时设备断开：{stderr}")
            return False
        out = result.stdout.decode("utf-8", "replace").strip()
        return any(line.strip().startswith("package:") for line in out.splitlines())

    def is_screen_awake(self) -> bool | None:
        """Best-effort read-only check of whether the phone screen is awake."""
        try:
            out = self.shell(("dumpsys", "power"), timeout=10.0)
        except DeviceError:
            return None
        for line in out.splitlines():
            stripped = line.strip()
            if stripped.startswith("mWakefulness="):
                return stripped.split("=", 1)[1].strip().lower() == "awake"
            if "Display Power: state=" in stripped:
                return stripped.split("state=", 1)[1].strip().upper() == "ON"
        return None

    def screenshot(self, *, timeout: float = 30.0) -> Image.Image:
        def _once() -> Image.Image:
            result = self._device("exec-out", "screencap", "-p", timeout=timeout)
            data = result.stdout
            if result.returncode != 0 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                err = result.stderr.decode("utf-8", "replace")[:240]
                raise DeviceError(f"截屏失败（退出码 {result.returncode}）：{err}")
            try:
                image = Image.open(io.BytesIO(data)).convert("RGB")
                image.load()
            except OSError as exc:
                raise DeviceError(f"手机返回的截图不是有效图片：{exc}") from exc
            return image

        return self._run_with_reconnect(t("device.action_screenshot"), _once)

    def _wait_input_gap(self) -> None:
        elapsed = time.monotonic() - self._last_input
        wait = self.min_input_interval - elapsed
        if wait > 0:
            time.sleep(wait)
        self.last_input_elapsed = time.monotonic() - self._last_input if self._last_input else float("inf")

    def _input(self, args: Sequence[str]) -> None:
        def _once() -> None:
            self._wait_input_gap()
            # Measure spacing start-to-start so the user-visible cadence is ~0.5 s.
            started = time.monotonic()
            result = self._device("shell", "input", *args, timeout=15.0)
            self._last_input = started
            if result.returncode != 0:
                raise DeviceError(result.stderr.decode("utf-8", "replace").strip() or "输入命令失败")

        self._run_with_reconnect(t("device.action_input"), _once)

    def tap(self, x: int, y: int) -> None:
        self._input(("tap", str(int(x)), str(int(y))))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 450) -> None:
        self._input(("swipe", str(int(x1)), str(int(y1)), str(int(x2)), str(int(y2)), str(int(duration_ms))))

    def keyevent(self, name: str) -> None:
        self._input(("keyevent", name))

    def foreground(self) -> str:
        try:
            return self.shell(("dumpsys", "window"))
        except DeviceError:
            return ""

    def current_foreground_package(self) -> str | None:
        """Best-effort read-only extraction of the foreground Android package name."""
        raw = self.foreground()
        if not raw:
            return None
        for marker in ("mCurrentFocus=", "mFocusedApp="):
            for line in raw.splitlines():
                if marker not in line:
                    continue
                tail = line.split(marker, 1)[1].strip()
                if not tail or tail.startswith("null"):
                    continue
                match = re.search(r"([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)/", tail)
                if match:
                    return match.group(1)
        return None

    @staticmethod
    def _parse_optional_int(raw: str) -> int | None:
        text = raw.strip()
        if not text or text.lower() in {"null", "none"}:
            return None
        try:
            return int(text.splitlines()[0].strip())
        except ValueError:
            return None

    def get_screen_off_timeout(self) -> int | None:
        """Read Android ``screen_off_timeout`` in milliseconds (read-only)."""
        try:
            out = self.shell(("settings", "get", "system", "screen_off_timeout"), timeout=10.0)
        except DeviceError:
            return None
        return self._parse_optional_int(out)

    def set_screen_off_timeout(self, timeout_ms: int) -> bool:
        """Set Android ``screen_off_timeout`` in milliseconds; return False if blocked by ROM."""
        try:
            res = self._device(
                "shell", "settings", "put", "system", "screen_off_timeout", str(int(timeout_ms)), timeout=10.0
            )
        except DeviceError:
            return False
        combined = (res.stdout + res.stderr).decode("utf-8", "replace").lower()
        if res.returncode != 0 or "exception" in combined or "denied" in combined:
            return False
        return True

    def get_screen_brightness(self) -> tuple[int | None, int | None]:
        """Return ``(brightness, brightness_mode)`` where mode 0=manual, 1=auto."""
        brightness: int | None = None
        mode: int | None = None
        try:
            brightness = self._parse_optional_int(
                self.shell(("settings", "get", "system", "screen_brightness"), timeout=10.0)
            )
        except DeviceError:
            brightness = None
        try:
            mode = self._parse_optional_int(
                self.shell(("settings", "get", "system", "screen_brightness_mode"), timeout=10.0)
            )
        except DeviceError:
            mode = None
        return brightness, mode

    def set_screen_brightness(self, brightness: int, *, mode: int | None = None) -> bool:
        """Set screen brightness (and optionally auto-brightness mode); return False if blocked."""
        ok = True
        if mode is not None:
            try:
                res_m = self._device(
                    "shell",
                    "settings",
                    "put",
                    "system",
                    "screen_brightness_mode",
                    str(int(mode)),
                    timeout=10.0,
                )
                combined_m = (res_m.stdout + res_m.stderr).decode("utf-8", "replace").lower()
                if res_m.returncode != 0 or "exception" in combined_m or "denied" in combined_m:
                    ok = False
            except DeviceError:
                ok = False
        try:
            res_b = self._device(
                "shell", "settings", "put", "system", "screen_brightness", str(int(brightness)), timeout=10.0
            )
            combined_b = (res_b.stdout + res_b.stderr).decode("utf-8", "replace").lower()
            if res_b.returncode != 0 or "exception" in combined_b or "denied" in combined_b:
                ok = False
        except DeviceError:
            ok = False
        return ok

    def get_battery_info(self) -> tuple[int | None, float | None, bool | None]:
        """Read ``(percent, temp_celsius, is_charging)`` from ``dumpsys battery`` (read-only)."""
        try:
            out = self.shell(("dumpsys", "battery"), timeout=10.0)
        except DeviceError:
            return None, None, None
        level: int | None = None
        scale: int = 100
        temp_tenths: int | None = None
        charging_flags: list[bool] = []
        for raw_line in out.splitlines():
            line = raw_line.strip()
            if ":" not in line:
                continue
            key, val = (part.strip() for part in line.split(":", 1))
            key_low = key.lower()
            if key_low == "level":
                level = self._parse_optional_int(val)
            elif key_low == "scale":
                parsed_scale = self._parse_optional_int(val)
                if parsed_scale and parsed_scale > 0:
                    scale = parsed_scale
            elif key_low == "temperature":
                temp_tenths = self._parse_optional_int(val)
            elif key_low in {"ac powered", "usb powered", "wireless powered"}:
                charging_flags.append(val.lower() == "true")
        percent = int(round(level * 100 / scale)) if level is not None else None
        temp_c = round(temp_tenths / 10.0, 1) if temp_tenths is not None else None
        is_charging = any(charging_flags) if charging_flags else None
        return percent, temp_c, is_charging

    def return_to_launcher_and_sleep(self) -> bool:
        """Leave the foreground game to Android home screen and put the display to sleep."""
        try:
            self.keyevent("KEYCODE_HOME")
            time.sleep(1.0)
            # KEYCODE_SLEEP only turns the screen off (never toggles it back on).
            self.keyevent("KEYCODE_SLEEP")
            return True
        except DeviceError:
            return False

    def restart_app(self, package: str, *, settle_seconds: float = 1.5) -> bool:
        """Force-stop ``package`` and relaunch its main launcher activity via ADB."""
        try:
            self.shell(("am", "force-stop", package), timeout=15.0)
        except DeviceError:
            return False
        if settle_seconds > 0:
            time.sleep(settle_seconds)
        try:
            out = self.shell(
                ("monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"),
                timeout=15.0,
            )
            if "No activities found" not in out:
                return True
        except DeviceError:
            pass
        # Fallback: resolve launcher component and start explicitly.
        try:
            resolved = self.shell(("cmd", "package", "resolve-activity", "--brief", package), timeout=15.0)
            lines = [line.strip() for line in resolved.splitlines() if "/" in line]
            if lines:
                self.shell(("am", "start", "-n", lines[-1]), timeout=15.0)
                return True
        except DeviceError:
            pass
        return False


def wireless_services(layout: Paths) -> list[MdnsService]:
    """Ask ADB's own mDNS discovery for currently advertised wireless-debug ports."""
    adb_path = find_adb(layout)
    if adb_path is None:
        raise AdbError("找不到 ADB 可执行文件")
    result = subprocess.run(
        [str(adb_path), "start-server"],
        capture_output=True,
        timeout=20,
        check=False,
        creationflags=_CREATE_NO_WINDOW,
    )
    if result.returncode != 0:
        raise AdbError(result.stderr.decode("utf-8", "replace") or "adb start-server 失败")
    found: dict[str, MdnsService] = {}
    # mDNS answers can arrive over 2-5 seconds on a busy Wi-Fi network.
    for _ in range(6):
        result = subprocess.run(
            [str(adb_path), "mdns", "services"],
            capture_output=True,
            timeout=20,
            check=False,
            creationflags=_CREATE_NO_WINDOW,
        )
        for item in parse_mdns_services(result.stdout.decode("utf-8", "replace")):
            if item.service.startswith("_adb-tls-connect"):
                found[item.address] = item
        if found:
            break
        time.sleep(1.0)
    return sorted(found.values(), key=lambda item: item.address)
