from __future__ import annotations

from shizuku_wizard.paths import HOME_ENV_VAR, Paths


def test_env_override_and_explicit_root(work_tmp, monkeypatch) -> None:
    monkeypatch.setenv(HOME_ENV_VAR, str(work_tmp / "env-root"))
    assert Paths.discover().root == (work_tmp / "env-root").resolve()

    explicit = work_tmp / "explicit"
    assert Paths.discover(root=explicit).root == explicit.resolve()
    assert Paths.discover(root=explicit, env={HOME_ENV_VAR: "ignored"}).root == explicit.resolve()


def test_project_relative_directories_are_under_one_root(work_tmp) -> None:
    paths = Paths(root=work_tmp)
    assert paths.adb_exe == work_tmp / ".tools" / "platform-tools" / "adb.exe"
    assert paths.ocr_model_dir() == work_tmp / "resource" / "base" / "model" / "ocr" / "v6_small"
    assert paths.profiles == work_tmp / "profiles"
    assert paths.work == work_tmp / "work"


def test_frozen_bundle_fallback_and_portable_root(work_tmp, monkeypatch) -> None:
    import sys

    exe_dir = work_tmp / "portable_dir"
    exe_dir.mkdir(parents=True, exist_ok=True)
    bundle_dir = work_tmp / "meipass"
    (bundle_dir / ".tools" / "platform-tools").mkdir(parents=True, exist_ok=True)
    (bundle_dir / ".tools" / "platform-tools" / "adb.exe").write_bytes(b"")
    (bundle_dir / "resource" / "base" / "model" / "ocr" / "v6_small").mkdir(parents=True, exist_ok=True)

    monkeypatch.delenv(HOME_ENV_VAR, raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle_dir), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "ShizukuWizard.exe"))

    discovered = Paths.discover()
    assert discovered.root == exe_dir.resolve()
    assert discovered.work == exe_dir.resolve() / "work"
    assert discovered.profiles == exe_dir.resolve() / "profiles"
    assert discovered.adb_exe == bundle_dir.resolve() / ".tools" / "platform-tools" / "adb.exe"
    assert discovered.ocr_model_dir() == (
        bundle_dir.resolve() / "resource" / "base" / "model" / "ocr" / "v6_small"
    )
