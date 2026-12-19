"""Read-only ADB helpers.

Only `adb version`, `adb devices -l` and text parsing live here. No input,
no shell, no display-setting changes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .paths import Paths

ADB_PATH_ENV = "ShizukuWizard_STORY_AUTO_ADB"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class AdbError(RuntimeError):
    """An adb command could not be found or failed."""


@dataclass(frozen=True, slots=True)
class AdbDevice:
    serial: str
    state: str
    model: str | None = None
    product: str | None = None
    device: str | None = None
    transport_id: str | None = None

    @property
    def authorized(self) -> bool:
        return self.state == "device"


def find_adb(layout: Paths) -> Path | None:
    override = os.environ.get(ADB_PATH_ENV)
    if override:
        candidate = Path(override).expanduser()
        return candidate if candidate.is_file() else None
    if layout.adb_exe.is_file():
        return layout.adb_exe
    from_path = shutil.which("adb")
    return Path(from_path) if from_path else None


def _run_adb(adb_path: Path, args: Sequence[str], timeout: float = 20.0) -> subprocess.CompletedProcess[str]:
    if not adb_path.is_file():
        raise AdbError(f"找不到 ADB 可执行文件：{adb_path}")
    try:
        return subprocess.run(
            [str(adb_path), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise AdbError(f"ADB 命令超时（{timeout:g} 秒）") from exc
    except OSError as exc:
        raise AdbError(f"无法运行 ADB：{exc}") from exc


def adb_version(adb_path: Path) -> str:
    result = _run_adb(adb_path, ["version"])
    text = (result.stdout + "\n" + result.stderr).strip()
    if result.returncode != 0 or not text:
        raise AdbError(f"adb version 失败（退出码 {result.returncode}）")
    return text.splitlines()[0].strip()


def parse_adb_devices(output: str) -> list[AdbDevice]:
    """Parse `adb devices -l` output."""
    devices: list[AdbDevice] = []
    in_table = False
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if not in_table:
            if line.lower().startswith("list of devices attached"):
                in_table = True
            continue
        if line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state, *rest = parts
        properties: dict[str, str] = {}
        for token in rest:
            if ":" in token:
                key, value = token.split(":", 1)
                properties[key] = value
        devices.append(
            AdbDevice(
                serial=serial,
                state=state,
                model=properties.get("model"),
                product=properties.get("product"),
                device=properties.get("device"),
                transport_id=properties.get("transport_id"),
            )
        )
    return devices


def list_adb_devices(adb_path: Path, timeout: float = 20.0) -> list[AdbDevice]:
    result = _run_adb(adb_path, ["devices", "-l"], timeout=timeout)
    if result.returncode != 0:
        raise AdbError(f"adb devices 失败：{result.stderr.strip() or result.stdout.strip()}")
    return parse_adb_devices(result.stdout)


def describe_state(state: str) -> str:
    """Plain-language explanation for an adb device state."""
    known = {
        "device": "已授权，可正常通信",
        "unauthorized": "未授权：请在手机弹窗点“允许 USB 调试”",
        "offline": "离线：请重新插线或重连无线 ADB",
        "no": "未授权/拒绝访问",
        "recovery": "恢复模式",
        "sideload": "侧载模式",
        "bootloader": "引导模式",
        "authorizing": "等待手机授权",
        "connecting": "正在连接",
    }
    return known.get(state, f"未知状态（{state}）")
