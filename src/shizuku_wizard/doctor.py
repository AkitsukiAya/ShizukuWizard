"""Computer-side environment checks. Read-only with respect to the phone."""

from __future__ import annotations

import importlib
import importlib.metadata as metadata
import sys
from dataclasses import dataclass
from pathlib import Path

from .adb import AdbError, adb_version, describe_state, find_adb, list_adb_devices
from .model_info import check_ocr_model
from .paths import Paths

EXPECTED_MAAFW_VERSION = "6.0.0"


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    status: str  # "ok" | "warn" | "fail"
    detail: str
    hint: str | None = None


@dataclass(frozen=True, slots=True)
class DoctorReport:
    checks: tuple[CheckResult, ...]

    @property
    def ok(self) -> bool:
        return all(check.status != "fail" for check in self.checks)

    @property
    def failed(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if check.status == "fail")

    @property
    def warnings(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if check.status == "warn")


def _package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _normalize_version(value: str) -> str:
    return value[1:] if value.startswith("v") else value


def _display_path(path: Path, layout: Paths) -> str:
    try:
        return str(path.resolve().relative_to(layout.root))
    except ValueError:
        return str(path)


def doctor(layout: Paths) -> DoctorReport:
    checks: list[CheckResult] = []

    checks.append(
        CheckResult(
            name="Python",
            status="ok" if sys.version_info >= (3, 12) else "fail",
            detail=sys.version.split()[0],
            hint=None if sys.version_info >= (3, 12) else "需要 Python 3.12 或更新版本",
        )
    )

    try:
        importlib.import_module("maa")
        maa_version = _package_version("maafw")
        if maa_version is None:
            checks.append(CheckResult("MaaFramework", "fail", "找不到 maafw 版本信息"))
        else:
            normalized = _normalize_version(maa_version)
            status = "ok" if normalized == EXPECTED_MAAFW_VERSION else "warn"
            checks.append(
                CheckResult(
                    name="MaaFramework",
                    status=status,
                    detail=f"{maa_version}（项目按 {EXPECTED_MAAFW_VERSION} 验证）",
                    hint=None if status == "ok" else "版本不同可能仍可用，但升级后需要重新回归验证",
                )
            )
    except Exception as exc:  # noqa: BLE001 - report a helpful Chinese failure
        checks.append(
            CheckResult(
                name="MaaFramework",
                status="fail",
                detail=f"导入失败：{type(exc).__name__}: {exc}",
                hint="请在项目虚拟环境内运行，或重新离线安装 .tools/wheels",
            )
        )

    for package in ("numpy", "pillow"):
        version = _package_version(package)
        checks.append(
            CheckResult(
                name=package,
                status="ok" if version else "fail",
                detail=version or "未安装",
            )
        )

    adb_path = find_adb(layout)
    if adb_path is None:
        checks.append(
            CheckResult(
                name="ADB",
                status="fail",
                detail="找不到 adb.exe",
                hint="请在引导向导中一键下载，或运行 scripts/setup_tools.ps1 下载 Google platform-tools",
            )
        )
    else:
        try:
            version_line = adb_version(adb_path)
            checks.append(
                CheckResult(
                    name="ADB",
                    status="ok",
                    detail=f"{version_line}（{_display_path(adb_path, layout)}）",
                )
            )
            try:
                devices = list_adb_devices(adb_path)
                if not devices:
                    checks.append(
                        CheckResult(
                            name="手机",
                            status="warn",
                            detail="未检测到已连接的安卓设备（电脑端自检不需要手机）",
                            hint="以后做真机测试时，用 USB 连接并开启“USB 调试”",
                        )
                    )
                else:
                    summary = "；".join(
                        f"{device.serial} — {describe_state(device.state)}" for device in devices
                    )
                    checks.append(CheckResult(name="手机", status="ok", detail=summary))
            except AdbError as exc:
                checks.append(CheckResult(name="手机", status="warn", detail=f"读取设备列表失败：{exc}"))
        except AdbError as exc:
            checks.append(CheckResult(name="ADB", status="fail", detail=str(exc)))

    ocr_problems = check_ocr_model(layout)
    checks.append(
        CheckResult(
            name="OCR 模型",
            status="fail" if ocr_problems else "ok",
            detail="；".join(ocr_problems) if ocr_problems else "v6_small 三个文件齐全且大小正确",
            hint="请在引导向导中一键下载，或运行 scripts/setup_tools.ps1 补全下载" if ocr_problems else None,
        )
    )

    try:
        layout.work.mkdir(parents=True, exist_ok=True)
        probe_file = layout.work / "doctor-write-check.tmp"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink(missing_ok=True)
        checks.append(CheckResult(name="本地工作目录", status="ok", detail=str(layout.work)))
    except OSError as exc:
        checks.append(
            CheckResult(
                name="本地工作目录",
                status="fail",
                detail=f"无法写入 {layout.work}：{exc}",
            )
        )

    return DoctorReport(checks=tuple(checks))
