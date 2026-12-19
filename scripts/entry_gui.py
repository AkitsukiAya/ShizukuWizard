"""Standalone GUI + CLI entry point used by PyInstaller single-file builds."""

from __future__ import annotations

import os
import sys

# Ensure UTF-8 I/O on Windows regardless of host ANSI code page.
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")


def _configure_stdio_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            except Exception:  # noqa: BLE001
                pass


def main() -> int:
    args = sys.argv[1:]
    # Child subprocess mode used by AppBackend.start_run() and headless diagnostics:
    #   ShizukuWizard.exe --cli run --mode ...
    #   ShizukuWizard.exe --cli doctor
    #   ShizukuWizard.exe --cli self-test
    if args and args[0] == "--cli":
        _configure_stdio_utf8()
        from shizuku_wizard.cli import main as cli_main

        return cli_main(args[1:])

    from shizuku_wizard.gui.app import main as gui_main

    return gui_main(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
