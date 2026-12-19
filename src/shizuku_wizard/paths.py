"""Project-relative paths.

Nothing in this module creates a directory or touches a device.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

HOME_ENV_VAR = "ShizukuWizard_STORY_AUTO_HOME"


def _frozen_bundle_root() -> Path | None:
    """Return PyInstaller's extracted bundle directory (``sys._MEIPASS``) when frozen."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
    return None


@dataclass(frozen=True, slots=True)
class Paths:
    """Resolved locations inside the project working directory."""

    root: Path
    bundle_root: Path | None = None

    @classmethod
    def discover(
        cls,
        root: str | Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> Paths:
        environment = os.environ if env is None else env
        bundle = _frozen_bundle_root()
        if root is not None:
            resolved = Path(root).expanduser()
        else:
            override = environment.get(HOME_ENV_VAR)
            if override:
                resolved = Path(override).expanduser()
            elif getattr(sys, "frozen", False):
                # Portable single-file EXE: store writable work/profiles next to the executable.
                resolved = Path(sys.executable).resolve().parent
            else:
                # paths.py -> shizuku_wizard -> src -> project root
                resolved = Path(__file__).resolve().parents[2]
        return cls(root=resolved.resolve(), bundle_root=bundle)

    @property
    def src(self) -> Path:
        return self.root / "src"

    @property
    def tools(self) -> Path:
        local = self.root / ".tools"
        if (local / "platform-tools" / "adb.exe").is_file():
            return local
        if self.bundle_root is not None:
            bundled = self.bundle_root / ".tools"
            if bundled.is_dir():
                return bundled
        return local

    @property
    def adb_exe(self) -> Path:
        return self.tools / "platform-tools" / "adb.exe"

    @property
    def resource_base(self) -> Path:
        local = self.root / "resource" / "base"
        if local.is_dir():
            return local
        if self.bundle_root is not None:
            bundled = self.bundle_root / "resource" / "base"
            if bundled.is_dir():
                return bundled
        return local

    @property
    def pipelines(self) -> Path:
        return self.resource_base / "pipeline"

    @property
    def ocr_root(self) -> Path:
        return self.resource_base / "model" / "ocr"

    def ocr_model_dir(self, name: str = "v6_small") -> Path:
        return self.ocr_root / name

    @property
    def profiles(self) -> Path:
        return self.root / "profiles"

    @property
    def work(self) -> Path:
        return self.root / "work"

    @property
    def outputs(self) -> Path:
        return self.root / "outputs"

    @property
    def selftest_workdir(self) -> Path:
        return self.work / "selftest"

    @property
    def log_dir(self) -> Path:
        return self.work / "logs"

    def make_runtime_dirs(self) -> None:
        """Create only the local work directories used by self-checks."""
        self.selftest_workdir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
