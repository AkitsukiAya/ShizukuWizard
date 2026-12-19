"""Build the native Windows ShizukuWizard.exe launcher with embedded brand icon.

Uses Windows' built-in .NET Framework C# compiler (``csc.exe``) — zero extra
build dependencies required. Generates ``shizuku_wizard.ico`` first if needed.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STUB_CS = PROJECT_ROOT / "scripts" / "launcher_stub.cs"
ICON_ICO = PROJECT_ROOT / "src" / "shizuku_wizard" / "gui" / "assets" / "shizuku_wizard.ico"
OUT_EXE = PROJECT_ROOT / "ShizukuWizard.exe"

CSC_CANDIDATES = [
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
]


def find_csc() -> Path | None:
    for path in CSC_CANDIDATES:
        if path.is_file():
            return path
    return None


def build_launcher_exe(output: Path = OUT_EXE) -> Path:
    if not ICON_ICO.is_file():
        subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "generate_icon.py")], check=True)

    csc = find_csc()
    if csc is None:
        raise RuntimeError("未找到 Windows 内置 C# 编译器 (csc.exe)，无法编译 ShizukuWizard.exe。")

    cmd = [
        str(csc),
        "/nologo",
        "/optimize+",
        "/target:winexe",
        f"/win32icon:{ICON_ICO}",
        "/r:System.Windows.Forms.dll",
        f"/out:{output}",
        str(STUB_CS),
    ]
    res = subprocess.run(cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"编译 ShizukuWizard.exe 失败：\n{res.stdout}\n{res.stderr}")
    return output


if __name__ == "__main__":
    out = build_launcher_exe()
    print(f"Built {out} ({out.stat().st_size} bytes)")
