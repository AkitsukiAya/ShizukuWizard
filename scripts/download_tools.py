#!/usr/bin/env python3
"""Download workspace-local tooling for shizuku-wizard.

Only writes below the project directory. It does not install packages and
never talks to an Android device.

Usage:
    python scripts/download_tools.py
    python scripts/download_tools.py --mirror
    python scripts/download_tools.py --with-tiny
    python scripts/download_tools.py --only ocr
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / ".tools"
DOWNLOADS = TOOLS / "downloads"
WHEELS = TOOLS / "wheels"
PIP_CACHE = TOOLS / "pip-cache"
ADB_DIR = TOOLS / "platform-tools"
ADB_ZIP = DOWNLOADS / "platform-tools-latest-windows.zip"
ADB_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
OCR_ROOT = ROOT / "resource" / "base" / "model" / "ocr"
MANIFEST = DOWNLOADS / "SHA256SUMS.txt"
USER_AGENT = "shizuku-wizard-tool-downloader/0.1 (+manual bootstrap)"
TSINGHUA = "https://pypi.tuna.tsinghua.edu.cn/simple"
WHEEL_PACKAGES = ["maafw==6.0.0", "pillow", "pytest", "ruff"]

# Sizes come from the MaaXYZ/MaaCommonAssets tree (OCR/ppocr_v6/*).
# They are an integrity check, not a substitute for a pinned hash in releases.
OCR_SETS = {
    "v6_small": {
        "prefix": "OCR/ppocr_v6/small",
        "files": {"det.onnx": 9_893_172, "rec.onnx": 21_146_753, "keys.txt": 74_947},
    },
    "v6_tiny": {
        "prefix": "OCR/ppocr_v6/tiny",
        "files": {"det.onnx": 1_793_196, "rec.onnx": 4_454_793, "keys.txt": 27_156},
    },
}


def human_size(n: int | None) -> str:
    if n is None:
        return "?"
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{n} B"


def record_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            block = fh.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    value = digest.hexdigest()
    rel = path.relative_to(ROOT).as_posix()
    line = f"{value}  {rel}"
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    old = set(MANIFEST.read_text(encoding="utf-8").splitlines()) if MANIFEST.exists() else set()
    if line not in old:
        with MANIFEST.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
    return value


def download_file(label: str, urls: list[str], dest: Path, expected_size: int | None = None) -> bool:
    """Download to dest with resume and per-socket timeout. Returns True if a file was fetched."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")

    if dest.exists():
        if expected_size is None or dest.stat().st_size == expected_size:
            print(f"[skip] {label}: already present ({human_size(dest.stat().st_size)})")
            record_hash(dest)
            return False
        print(f"[warn] {label}: existing file has wrong size, downloading again")
        dest.unlink()

    if part.exists() and expected_size is not None and part.stat().st_size == expected_size:
        part.replace(dest)
        print(f"[done] {label}: reused verified partial download")
        record_hash(dest)
        return True

    last_error: Exception | None = None
    for url in urls:
        for attempt in range(1, 4):
            existing = part.stat().st_size if part.exists() else 0
            headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
            if existing:
                headers["Range"] = f"bytes={existing}-"
            print(f"[get ] {label} <- {url}" + (f" (resume at {human_size(existing)})" if existing else ""))
            try:
                request = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(request, timeout=60) as response:
                    status = getattr(response, "status", 200)
                    if existing and status == 206:
                        mode = "ab"
                        offset = existing
                    else:
                        mode = "wb"
                        offset = 0
                    length = response.headers.get("Content-Length")
                    total = expected_size
                    if total is None and length is not None:
                        try:
                            total = offset + int(length)
                        except ValueError:
                            total = None
                    started = time.monotonic()
                    shown = 0.0
                    done = offset
                    with part.open(mode) as fh:
                        while True:
                            chunk = response.read(256 * 1024)
                            if not chunk:
                                break
                            fh.write(chunk)
                            done += len(chunk)
                            now = time.monotonic()
                            if now - shown >= 0.35:
                                shown = now
                                if total:
                                    pct = min(100.0, done * 100.0 / total)
                                    print(f"\r       {label}: {human_size(done)} / {human_size(total)} ({pct:5.1f}%)", end="", flush=True)
                                else:
                                    print(f"\r       {label}: {human_size(done)}", end="", flush=True)
                    print()
                actual = part.stat().st_size
                if expected_size is not None and actual != expected_size:
                    part.unlink(missing_ok=True)
                    raise ValueError(f"size mismatch: got {actual}, expected {expected_size}")
                part.replace(dest)
                digest = record_hash(dest)
                print(f"[ok  ] {label}: {human_size(actual)}  sha256={digest[:16]}...")
                return True
            except Exception as exc:  # noqa: BLE001 - show a helpful retry message for any network error
                last_error = exc
                print(f"\n[warn] {label}: attempt {attempt}/3 failed: {type(exc).__name__}: {exc}")
                if isinstance(exc, ValueError):
                    # Wrong size is usually an upstream change; start clean next time.
                    part.unlink(missing_ok=True)
                if attempt < 3:
                    wait = 2 * attempt
                    print(f"       retrying in {wait}s...")
                    time.sleep(wait)
    raise RuntimeError(f"Could not download {label}. Last error: {last_error}")


def ocr_urls(prefix: str, name: str) -> list[str]:
    return [
        f"https://raw.githubusercontent.com/MaaXYZ/MaaCommonAssets/main/{prefix}/{name}",
        f"https://github.com/MaaXYZ/MaaCommonAssets/raw/refs/heads/main/{prefix}/{name}",
        f"https://cdn.jsdelivr.net/gh/MaaXYZ/MaaCommonAssets@main/{prefix}/{name}",
    ]


def download_ocr(with_tiny: bool) -> None:
    names = ["v6_small"] + (["v6_tiny"] if with_tiny else [])
    for set_name in names:
        spec = OCR_SETS[set_name]
        target = OCR_ROOT / set_name
        for filename, size in spec["files"].items():
            download_file(
                f"OCR {set_name}/{filename}",
                ocr_urls(spec["prefix"], filename),
                target / filename,
                expected_size=size,
            )


def adb_works() -> bool:
    adb = ADB_DIR / "adb.exe"
    if not adb.exists():
        return False
    try:
        result = subprocess.run([str(adb), "version"], capture_output=True, text=True, timeout=20)
    except Exception:
        return False
    return result.returncode == 0


def download_adb() -> None:
    if adb_works():
        print("[skip] adb: already extracted and runnable")
        if ADB_ZIP.exists():
            record_hash(ADB_ZIP)
        return

    if not zipfile.is_zipfile(ADB_ZIP):
        if ADB_ZIP.exists():
            print("[warn] adb zip is incomplete or corrupt, removing it")
            ADB_ZIP.unlink()
        download_file("ADB platform-tools (Windows)", [ADB_URL], ADB_ZIP)

    if not zipfile.is_zipfile(ADB_ZIP):
        raise RuntimeError("ADB download is not a valid zip file")

    try:
        with zipfile.ZipFile(ADB_ZIP) as zf:
            bad = zf.testzip()
            if bad is not None:
                raise RuntimeError(f"ADB zip integrity check failed at member: {bad}")
            names = zf.namelist()
            for name in names:
                posix = PurePosixPath(name)
                if posix.is_absolute() or ".." in posix.parts or not name.startswith("platform-tools/"):
                    raise RuntimeError(f"unexpected ADB zip member: {name}")
            if ADB_DIR.exists():
                shutil.rmtree(ADB_DIR)
            zf.extractall(TOOLS)
    except Exception:
        # A corrupt zip will otherwise be treated as a cache hit on the next run.
        ADB_ZIP.unlink(missing_ok=True)
        raise

    if not adb_works():
        raise RuntimeError("ADB extracted but `adb version` failed")
    result = subprocess.run([str(ADB_DIR / "adb.exe"), "version"], capture_output=True, text=True, timeout=20)
    print("[ok  ] adb: " + (result.stdout.strip().splitlines()[0] if result.stdout.strip() else "installed"))
    record_hash(ADB_ZIP)


def pip_python() -> str:
    # If launched from a venv that lacks pip, use the base interpreter's pip.
    if sys.prefix != sys.base_prefix:
        base = getattr(sys, "_base_executable", None)
        if base and Path(base).exists():
            return base
    return sys.executable


def wheels_complete() -> bool:
    return (WHEELS / ".complete").exists() and any(WHEELS.glob("maafw-6.0.0-*.whl"))


def download_wheels(official_first: bool, force: bool) -> None:
    WHEELS.mkdir(parents=True, exist_ok=True)
    PIP_CACHE.mkdir(parents=True, exist_ok=True)
    marker = WHEELS / ".complete"
    if wheels_complete() and not force:
        print("[skip] wheels: previous pip download completed (use --force to refresh)")
        return
    marker.unlink(missing_ok=True)

    base = [
        pip_python(), "-m", "pip", "download",
        "--disable-pip-version-check", "--no-input",
        "--dest", str(WHEELS),
        "--cache-dir", str(PIP_CACHE),
        "--only-binary=:all:", "--timeout", "30", "--retries", "3",
        "--progress-bar", "on",
    ]
    # Default: mirror first. The official index is ONLY a fallback when the
    # mirror cannot serve the wheels.
    indexes = [None, TSINGHUA] if official_first else [TSINGHUA, None]
    last_rc = 1
    for position, index_url in enumerate(indexes):
        cmd = list(base)
        if index_url:
            cmd += ["-i", index_url]
            print(f"[pip ] trying mirror first: {index_url}")
        else:
            if position > 0:
                print("[pip ] mirror failed; falling back to the official Python Package Index")
            else:
                print("[pip ] trying the official Python Package Index")
        cmd += WHEEL_PACKAGES
        try:
            last_rc = subprocess.call(cmd)
        except KeyboardInterrupt:
            print("\n[pip ] interrupted by user")
            raise
        if last_rc == 0 and any(WHEELS.glob("maafw-6.0.0-*.whl")):
            marker.write_text("pip download exited 0\n", encoding="utf-8")
            break
        print(f"[warn] pip download exited with {last_rc}")
    else:
        raise RuntimeError(
            "pip download failed from both the mirror and official PyPI. "
            "Check the network and run scripts/download_tools.py again."
        )
    whls = list(WHEELS.glob("*.whl"))
    print(f"[ok  ] wheels: {len(whls)} wheel files in .tools/wheels")
    for whl in sorted(whls):
        print(f"       {whl.name} ({human_size(whl.stat().st_size)})")


def main() -> int:
    parser = argparse.ArgumentParser(description="Download shizuku-wizard tools into this project (no installation).")
    parser.add_argument("--mirror", action="store_true", help="compatibility flag; mirror-first is already the default")
    parser.add_argument("--official-first", action="store_true", help="try official PyPI before the mirror (not recommended)")
    parser.add_argument("--with-tiny", action="store_true", help="also download the PP-OCRv6 tiny model")
    parser.add_argument("--force", action="store_true", help="refresh wheels even if already present")
    parser.add_argument("--only", choices=["wheels", "adb", "ocr"], action="append", help="download only the chosen group(s)")
    args = parser.parse_args()

    if sys.version_info < (3, 9):
        print(f"[error] Python 3.9+ is required, got {sys.version.split()[0]}", file=sys.stderr)
        return 2

    groups = args.only or ["wheels", "adb", "ocr"]
    print("=" * 64)
    print(f"shizuku-wizard tool downloader | project: {ROOT}")
    print(f"python: {sys.version.split()[0]} | {sys.executable}")
    print("No packages will be installed; files go below this project.")
    print("=" * 64)

    failed: list[str] = []
    for group, action in (
        ("wheels", lambda: download_wheels(args.official_first, args.force)),
        ("adb", download_adb),
        ("ocr", lambda: download_ocr(args.with_tiny)),
    ):
        if group not in groups:
            continue
        print(f"\n--- {group} ---")
        try:
            action()
        except Exception as exc:  # noqa: BLE001 - keep going so one network failure does not hide the others
            failed.append(group)
            print(f"[FAIL] {group}: {exc}", file=sys.stderr)

    print("\n" + "=" * 64)
    if failed:
        print("Download incomplete: " + ", ".join(failed))
        print("Fix the network problem and run scripts/setup_tools.ps1 again; completed files are skipped/resumed.")
        print("Wheels use the Tsinghua mirror first and fall back to official PyPI automatically.")
        return 1
    print("All downloads completed. Nothing was installed and no device was touched.")
    print(f"Hash manifest: {MANIFEST}")
    print("Next: report completion and let the assistant run offline verification/install.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nInterrupted. Re-run later; completed files and partial downloads are kept.")
        raise SystemExit(130)
