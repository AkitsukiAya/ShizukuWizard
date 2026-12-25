"""Screen timeout (30 min) and anti-burn-in brightness guard with exit recovery.

Manages Android ``screen_off_timeout`` and ``screen_brightness`` via ADB and
ensures restoration on normal exit, Ctrl+C, or Windows console window close
(clicking the ``X`` button triggers ``CTRL_CLOSE_EVENT`` via Win32
``SetConsoleCtrlHandler``).
"""

from __future__ import annotations

import atexit
import ctypes
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .adb import find_adb, list_adb_devices
from .device_io import AdbClient, DeviceError, wireless_services
from .i18n import t
from .paths import Paths

READING_SCREEN_TIMEOUT_MS = 30 * 60 * 1000  # 30 minutes
MIN_SAFE_BRIGHTNESS = 1  # Avoid 0 which can turn off backlight completely on some ROMs
DISPLAY_STATE_FILENAME = "display_state.json"


@dataclass(frozen=True, slots=True)
class DisplaySnapshot:
    """Saved display settings before temporary automation overrides."""

    timeout_ms: int | None = None
    brightness: int | None = None
    brightness_mode: int | None = None


def format_timeout_label(timeout_ms: int | None) -> str:
    if timeout_ms is None or timeout_ms <= 0:
        return t("guard.unknown")
    if timeout_ms % 60_000 == 0:
        return t("guard.timeout_minutes", minutes=timeout_ms // 60_000)
    if timeout_ms % 1_000 == 0:
        return t("guard.timeout_seconds", seconds=timeout_ms // 1_000)
    return t("guard.timeout_ms", ms=timeout_ms)


def format_brightness_label(brightness: int | None, mode: int | None) -> str:
    if brightness is None:
        return t("guard.unknown")
    if mode == 1:
        return t("guard.brightness_auto", val=brightness)
    if mode == 0:
        return t("guard.brightness_manual", val=brightness)
    return str(brightness)


def apply_reading_brightness(
    client: Any,
    *,
    fallback_brightness: int | None = None,
    fallback_mode: int | None = None,
) -> tuple[DisplaySnapshot | None, bool]:
    """Read current brightness, switch to manual minimum brightness, and return saved snapshot."""
    cur_brightness, cur_mode = client.get_screen_brightness()
    saved_brightness = cur_brightness if cur_brightness is not None else fallback_brightness
    saved_mode = cur_mode if cur_mode is not None else fallback_mode
    snapshot = DisplaySnapshot(brightness=saved_brightness, brightness_mode=saved_mode)
    ok = client.set_screen_brightness(MIN_SAFE_BRIGHTNESS, mode=0)
    if not ok:
        return None, False
    return snapshot, True


def restore_reading_brightness(client: Any, snapshot: DisplaySnapshot | None) -> bool:
    """Restore previously saved brightness and auto-brightness mode."""
    if snapshot is None:
        return True
    if snapshot.brightness is None and snapshot.brightness_mode is None:
        return True
    target_brightness = snapshot.brightness if snapshot.brightness is not None else 128
    return bool(client.set_screen_brightness(target_brightness, mode=snapshot.brightness_mode))


class DisplaySessionGuard:
    """Session-level guard keeping screen timeout at 30 min until console exit or device switch.

    Persists the original timeout to ``work/display_state.json`` and installs both
    ``atexit`` and Win32 ``SetConsoleCtrlHandler`` hooks so closing the console
    window with ``X`` still restores the phone's screen-off timeout.
    """

    def __init__(self, layout: Paths, *, client_factory: Any = None) -> None:
        self.layout = layout
        self._client_factory = client_factory or (
            lambda serial: AdbClient(layout, serial, reconnect_backoffs=())
        )
        self._lock = threading.Lock()
        self._active_serial: str | None = None
        self._original_timeout_ms: int | None = None
        self._timeout_modified = False
        self._hooks_installed = False
        self._win_handler_ref: Any = None

    @property
    def state_path(self) -> Path:
        return self.layout.work / DISPLAY_STATE_FILENAME

    @property
    def is_timeout_active(self) -> bool:
        return self._timeout_modified and self._active_serial is not None

    @property
    def original_timeout_ms(self) -> int | None:
        return self._original_timeout_ms

    def _read_all_states(self) -> dict[str, int]:
        if not self.state_path.is_file():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(data, dict):
            return {}
        result: dict[str, int] = {}
        raw_map = data.get("devices")
        if isinstance(raw_map, dict):
            for k, v in raw_map.items():
                serial = str(k or "").strip()
                if serial and isinstance(v, int) and v > 0:
                    result[serial] = int(v)
        legacy_serial = str(data.get("serial") or "").strip()
        legacy_to = data.get("original_timeout_ms")
        if legacy_serial and isinstance(legacy_to, int) and legacy_to > 0:
            result.setdefault(legacy_serial, int(legacy_to))
        return result

    def _write_all_states(self, mapping: dict[str, int]) -> None:
        if not mapping:
            try:
                self.state_path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        self.layout.work.mkdir(parents=True, exist_ok=True)
        last_serial, last_to = next(reversed(list(mapping.items())))
        payload = {
            "devices": mapping,
            "serial": last_serial,
            "original_timeout_ms": last_to,
        }
        tmp = self.state_path.with_name(f"{self.state_path.name}.tmp.{os.getpid()}")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError:
            tmp.unlink(missing_ok=True)

    def _save_state_file(self) -> None:
        if not self._timeout_modified or not self._active_serial or self._original_timeout_ms is None:
            return
        mapping = self._read_all_states()
        mapping[self._active_serial] = self._original_timeout_ms
        self._write_all_states(mapping)

    def _load_state_for_serial(self, serial: str) -> int | None:
        return self._read_all_states().get(serial)

    def _remove_state_for_serial(self, serial: str) -> None:
        mapping = self._read_all_states()
        if serial in mapping:
            mapping.pop(serial, None)
            self._write_all_states(mapping)
        elif not mapping:
            try:
                self.state_path.unlink(missing_ok=True)
            except OSError:
                pass

    def install_exit_hooks(self) -> None:
        if self._hooks_installed:
            return
        self._hooks_installed = True
        atexit.register(self.restore_all)
        if os.name == "nt":
            try:
                handler_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)

                def _ctrl_handler(ctrl_type: int) -> bool:
                    # 0=CTRL_C, 1=CTRL_BREAK, 2=CTRL_CLOSE(X), 5=LOGOFF, 6=SHUTDOWN
                    if ctrl_type in {2, 5, 6}:
                        self.restore_all()
                        return False  # Let OS finish closing the process after cleanup
                    return False

                cb = handler_type(_ctrl_handler)
                if ctypes.windll.kernel32.SetConsoleCtrlHandler(cb, True):
                    # Keep a strong reference so ctypes callback is never garbage-collected.
                    self._win_handler_ref = cb
            except Exception:  # noqa: BLE001 - best-effort OS hook
                pass

    def _resolve_serial(self, connection: str, address: str | None) -> str | None:
        if address:
            return address
        if connection in {"auto", "wireless"}:
            try:
                services = wireless_services(self.layout)
                addrs = sorted({item.address for item in services})
                if len(addrs) == 1:
                    return addrs[0]
            except Exception:  # noqa: BLE001
                pass
        if connection in {"auto", "usb"}:
            try:
                adb_path = find_adb(self.layout)
                if adb_path is not None:
                    online = [d.serial for d in list_adb_devices(adb_path) if d.state == "device"]
                    if len(online) == 1:
                        return online[0]
            except Exception:  # noqa: BLE001
                pass
        return None

    def activate_for_device(
        self,
        *,
        connection: str,
        address: str | None,
        fallback_timeout_ms: int | None = None,
    ) -> tuple[bool, str]:
        """Set the selected device's screen-off timeout to 30 minutes and remember its original value."""
        self.install_exit_hooks()
        serial = self._resolve_serial(connection, address)
        if not serial:
            return False, t("guard.no_address")

        with self._lock:
            if self._timeout_modified and self._active_serial == serial:
                return (
                    True,
                    t("guard.already_active", timeout=format_timeout_label(self._original_timeout_ms)),
                )

        # Switching to a different device: restore the previous one first.
        if self._timeout_modified and self._active_serial != serial:
            self.restore_all()

        client = self._client_factory(serial)
        try:
            client.start()
            current_timeout = client.get_screen_off_timeout()
        except (DeviceError, Exception) as exc:  # noqa: BLE001
            return False, t("guard.connect_deferred", error=exc)

        # Recover true original timeout if a previous crashed session left it at 30 min.
        prev_timeout = self._load_state_for_serial(serial)
        original_timeout = current_timeout
        if current_timeout == READING_SCREEN_TIMEOUT_MS:
            if prev_timeout and prev_timeout != READING_SCREEN_TIMEOUT_MS:
                original_timeout = prev_timeout
            elif fallback_timeout_ms and fallback_timeout_ms != READING_SCREEN_TIMEOUT_MS:
                original_timeout = fallback_timeout_ms

        ok = client.set_screen_off_timeout(READING_SCREEN_TIMEOUT_MS)
        if not ok:
            return (
                False,
                t("guard.timeout_set_failed"),
            )

        with self._lock:
            self._active_serial = serial
            self._original_timeout_ms = original_timeout
            self._timeout_modified = True
            self._save_state_file()

        orig_text = format_timeout_label(original_timeout)
        return True, t("guard.timeout_activated", timeout=orig_text)

    def restore_all(self) -> tuple[bool, str]:
        """Idempotently restore the phone's original screen-off timeout."""
        with self._lock:
            if not self._timeout_modified or not self._active_serial:
                return True, ""
            serial = self._active_serial
            original_timeout = self._original_timeout_ms
            self._timeout_modified = False
            self._active_serial = None
            self._original_timeout_ms = None

        self._remove_state_for_serial(serial)
        if original_timeout is None or original_timeout <= 0:
            return True, ""

        try:
            client = self._client_factory(serial)
            client.start()
            ok = client.set_screen_off_timeout(original_timeout)
            if ok:
                return True, t("guard.timeout_restored", timeout=format_timeout_label(original_timeout))
            return False, t("guard.timeout_restore_failed")
        except Exception:  # noqa: BLE001 - never crash during exit/close cleanup
            return False, t("guard.timeout_restore_disconnected")
