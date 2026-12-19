"""Externalized localization (i18n) loader for ShizukuWizard UI.

All user-facing UI strings live in ``locales/<locale>.json`` so future
translations (e.g. ``en_US.json``, ``ja_JP.json``) can be added without
touching Python code.
"""

from __future__ import annotations

import ctypes
import json
import locale as _py_locale
import os
from pathlib import Path
from typing import Any

LOCALES_DIR = Path(__file__).resolve().parent / "locales"
DEFAULT_LOCALE = "zh_CN"
LOCALE_ENV_VAR = "SHIZUKU_WIZARD_LOCALE"
PREFERENCES_FILENAME = "preferences.json"


def _flatten(data: dict[str, Any], prefix: str = "") -> dict[str, str]:
    flat: dict[str, str] = {}
    for key, value in data.items():
        if key == "_meta":
            continue
        full_key = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(_flatten(value, full_key))
        elif isinstance(value, str):
            flat[full_key] = value
    return flat


class I18n:
    """Loads localized string catalogs with automatic fallback to ``zh_CN``."""

    def __init__(self, locale: str = DEFAULT_LOCALE, locales_dir: Path | None = None) -> None:
        self._locales_dir = locales_dir or LOCALES_DIR
        self._fallback: dict[str, str] = self._load_catalog(DEFAULT_LOCALE)
        self._locale = DEFAULT_LOCALE
        self._catalog: dict[str, str] = dict(self._fallback)
        if locale != DEFAULT_LOCALE:
            self.set_locale(locale)

    @property
    def locale(self) -> str:
        return self._locale

    def available_locales(self) -> list[tuple[str, str]]:
        """Return ``[(locale_code, language_name), ...]`` for all locale JSON files."""
        results: list[tuple[str, str]] = []
        if not self._locales_dir.exists():
            return results
        for path in sorted(self._locales_dir.glob("*.json")):
            code = path.stem
            name = code
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                meta = raw.get("_meta")
                if isinstance(meta, dict) and isinstance(meta.get("language_name"), str):
                    name = meta["language_name"]
            except Exception:
                pass
            results.append((code, name))
        return results

    def current_language_name(self) -> str:
        """Return the display name (``_meta.language_name``) of the active locale."""
        for code, name in self.available_locales():
            if code == self._locale:
                return name
        return self._locale

    def _load_catalog(self, locale: str) -> dict[str, str]:
        path = self._locales_dir / f"{locale}.json"
        if not path.exists():
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        return _flatten(raw)

    def set_locale(self, locale: str) -> None:
        loaded = self._load_catalog(locale)
        if loaded:
            self._locale = locale
            merged = dict(self._fallback)
            merged.update(loaded)
            self._catalog = merged
        else:
            self._locale = DEFAULT_LOCALE
            self._catalog = dict(self._fallback)

    def t(self, key: str, **kwargs: Any) -> str:
        template = self._catalog.get(key) or self._fallback.get(key) or key
        if not kwargs:
            return template
        try:
            return template.format(**kwargs)
        except (KeyError, ValueError):
            return template

    def all_keys(self) -> set[str]:
        return set(self._fallback.keys())


def _read_os_ui_locale() -> str:
    """Return the host OS UI locale tag (e.g. 'zh_CN', 'ja_JP', 'en_US'), or ''."""
    if os.name == "nt":
        try:
            lcid = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            tag = _py_locale.windows_locale.get(lcid, "")
            if tag:
                return tag
        except Exception:  # noqa: BLE001
            pass
    try:
        loc, _enc = _py_locale.getlocale()
        if loc:
            return loc
    except Exception:  # noqa: BLE001
        pass
    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val
    return ""


def detect_system_locale(
    locales_dir: Path | None = None,
    *,
    raw_os_locale: str | None = None,
) -> str:
    """Match the computer's OS language against installed locale JSONs; fallback to ``zh_CN``."""
    raw = (_read_os_ui_locale() if raw_os_locale is None else raw_os_locale).strip()
    if not raw:
        return DEFAULT_LOCALE
    # Strip encoding/modifier suffixes (e.g. 'ja_JP.UTF-8' -> 'ja_JP', 'en-GB' -> 'en_GB')
    clean = raw.split(".", 1)[0].split("@", 1)[0].replace("-", "_").strip()
    if not clean:
        return DEFAULT_LOCALE

    directory = locales_dir or LOCALES_DIR
    available = [
        p.stem for p in sorted(directory.glob("*.json")) if " " not in p.stem
    ] if directory.exists() else []
    if not available:
        return DEFAULT_LOCALE

    lower_map = {code.lower(): code for code in available}
    # 1) Exact match (e.g. ja_JP -> ja_JP, en_US -> en_US, zh_CN -> zh_CN)
    if clean.lower() in lower_map:
        return lower_map[clean.lower()]

    # 2) Same primary language fallback (e.g. en_GB / en_AU -> en_US, ja -> ja_JP)
    lang = clean.split("_", 1)[0].lower()
    for code in available:
        if code.split("_", 1)[0].lower() == lang:
            return code

    return DEFAULT_LOCALE


_default_i18n: I18n | None = None


def get_i18n() -> I18n:
    global _default_i18n
    if _default_i18n is None:
        initial = os.environ.get(LOCALE_ENV_VAR, "").strip() or detect_system_locale()
        _default_i18n = I18n(initial)
    return _default_i18n


def set_locale(locale: str) -> None:
    get_i18n().set_locale(locale)


def available_locales() -> list[tuple[str, str]]:
    return get_i18n().available_locales()


def current_language_name() -> str:
    return get_i18n().current_language_name()


def load_saved_locale(work_dir: Path) -> str:
    pref_path = work_dir / PREFERENCES_FILENAME
    if not pref_path.is_file():
        return detect_system_locale()
    try:
        data = json.loads(pref_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("locale"), str) and data["locale"].strip():
            return data["locale"].strip()
    except (OSError, json.JSONDecodeError):
        pass
    return detect_system_locale()


def save_locale_preference(work_dir: Path, locale: str) -> None:
    work_dir.mkdir(parents=True, exist_ok=True)
    pref_path = work_dir / PREFERENCES_FILENAME
    payload: dict[str, Any] = {}
    if pref_path.is_file():
        try:
            existing = json.loads(pref_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                payload = existing
        except (OSError, json.JSONDecodeError):
            payload = {}
    payload["locale"] = locale
    pref_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def t(key: str, **kwargs: Any) -> str:
    return get_i18n().t(key, **kwargs)
