"""Build the all-in-one standalone single-file ShizukuWizard.exe for GitHub Releases.

Bundles:
- Python runtime + PySide6 (essentials) + MaaFramework (with native ONNX/OCR libs) + Pillow
- Bundled Sarasa Gothic SC fonts, SVG icons, and app .ico
- All three localization catalogs (zh_CN, ja_JP, en_US)
- Google Android platform-tools (ADB)
- PP-OCRv6 small model + MaaFramework pipeline resources

Output:
- ``dist/ShizukuWizard.exe`` (portable single-file Windows executable; zero Python or .bat needed)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENTRY_SCRIPT = PROJECT_ROOT / "scripts" / "entry_gui.py"
ICON_ICO = PROJECT_ROOT / "src" / "shizuku_wizard" / "gui" / "assets" / "shizuku_wizard.ico"
LOCALES_DIR = PROJECT_ROOT / "src" / "shizuku_wizard" / "locales"
ASSETS_DIR = PROJECT_ROOT / "src" / "shizuku_wizard" / "gui" / "assets"
ADB_DIR = PROJECT_ROOT / ".tools" / "platform-tools"
RESOURCE_BASE_DIR = PROJECT_ROOT / "resource" / "base"

SHIPPED_LOCALES = ("zh_CN.json", "ja_JP.json", "en_US.json")

EXCLUDED_MODULES = (
    "tkinter",
    "unittest",
    "pytest",
    "pip",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtWebSockets",
    "PySide6.QtWebChannel",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
)


def _ensure_prereqs(include_tools: bool = True) -> None:
    if not ICON_ICO.is_file():
        subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "generate_icon.py")], check=True)
    for loc in SHIPPED_LOCALES:
        if not (LOCALES_DIR / loc).is_file():
            raise FileNotFoundError(f"Missing locale file: {LOCALES_DIR / loc}")
    if include_tools:
        if not (ADB_DIR / "adb.exe").is_file():
            raise FileNotFoundError(
                f"Missing ADB executable: {ADB_DIR / 'adb.exe'}. Run scripts/setup_tools.ps1 first."
            )
        ocr_dir = RESOURCE_BASE_DIR / "model" / "ocr" / "v6_small"
        for name in ("det.onnx", "rec.onnx", "keys.txt"):
            if not (ocr_dir / name).is_file():
                raise FileNotFoundError(
                    f"Missing OCR model file: {ocr_dir / name}. Run scripts/setup_tools.ps1 first."
                )


def _data_arg(src: Path, dest: str) -> str:
    sep = ";" if os.name == "nt" else ":"
    return f"{src}{sep}{dest}"


def build_release_exe(
    *,
    dist_dir: Path | None = None,
    work_dir: Path | None = None,
    include_tools: bool = True,
    name: str = "ShizukuWizard",
) -> Path:
    _ensure_prereqs(include_tools=include_tools)

    out_dist = (dist_dir or (PROJECT_ROOT / "dist")).resolve()
    out_work = (work_dir or (PROJECT_ROOT / "build" / "pyinstaller")).resolve()
    out_dist.mkdir(parents=True, exist_ok=True)
    out_work.mkdir(parents=True, exist_ok=True)

    cmd: list[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        name,
        "--icon",
        str(ICON_ICO),
        "--paths",
        str(PROJECT_ROOT / "src"),
        "--distpath",
        str(out_dist),
        "--workpath",
        str(out_work / "work"),
        "--specpath",
        str(out_work),
        # Native MaaFramework runtime & ONNX providers
        "--collect-all",
        "maa",
        # Package metadata for runtime doctor/version checks
        "--copy-metadata",
        "maafw",
        "--copy-metadata",
        "numpy",
        "--copy-metadata",
        "pillow",
        # GUI assets (fonts, SVG icons, app .ico)
        "--add-data",
        _data_arg(ASSETS_DIR, "shizuku_wizard/gui/assets"),
    ]

    for loc in SHIPPED_LOCALES:
        cmd.extend(["--add-data", _data_arg(LOCALES_DIR / loc, "shizuku_wizard/locales")])

    if include_tools:
        # Bundle full ADB platform-tools and PP-OCRv6 small + pipeline
        cmd.extend(["--add-data", _data_arg(ADB_DIR, ".tools/platform-tools")])
        cmd.extend(["--add-data", _data_arg(RESOURCE_BASE_DIR, "resource/base")])

    for mod in EXCLUDED_MODULES:
        cmd.extend(["--exclude-module", mod])

    cmd.append(str(ENTRY_SCRIPT))

    print("Running PyInstaller...")
    res = subprocess.run(cmd, cwd=str(PROJECT_ROOT), check=False)
    if res.returncode != 0:
        raise RuntimeError(f"PyInstaller build failed with exit code {res.returncode}")

    exe_path = out_dist / f"{name}.exe"
    if not exe_path.is_file():
        raise FileNotFoundError(f"Expected output executable not found: {exe_path}")

    size_mb = exe_path.stat().st_size / (1024 * 1024)
    print(f"Built standalone executable: {exe_path} ({size_mb:.2f} MB)")
    return exe_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone single-file ShizukuWizard.exe")
    parser.add_argument("--dist-dir", type=Path, default=None, help="Output directory (default: dist/)")
    parser.add_argument("--copy-to", type=Path, default=None, help="Optional extra destination path")
    parser.add_argument("--no-tools", action="store_true", help="Exclude ADB and OCR models")
    args = parser.parse_args(argv)

    exe_path = build_release_exe(
        dist_dir=args.dist_dir,
        include_tools=not args.no_tools,
    )
    if args.copy_to is not None:
        dest = args.copy_to.resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exe_path, dest)
        print(f"Copied executable to: {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
