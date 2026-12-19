"""Tests for externalized i18n catalog completeness and pure-Qt GUI smoke check."""

from __future__ import annotations

import ast
import os
import re
import tempfile
from pathlib import Path

from shizuku_wizard.backend import AppBackend
from shizuku_wizard.i18n import I18n, t
from shizuku_wizard.paths import Paths

SRC_DIR = Path(__file__).resolve().parent.parent / "src" / "shizuku_wizard"
GUI_DIR = SRC_DIR / "gui"
_T_CALL_RE = re.compile(r"""\bt\(\s*["']([a-zA-Z0-9_.-]+)["']""")


def test_all_i18n_keys_exist_in_zh_cn_catalog() -> None:
    i18n = I18n("zh_CN")
    known = i18n.all_keys()
    assert known, "zh_CN.json must define UI strings"

    referenced: set[str] = set()
    for py_file in SRC_DIR.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        referenced.update(_T_CALL_RE.findall(text))

    missing = sorted(referenced - known)
    assert not missing, f"Missing i18n keys in locales/zh_CN.json: {missing}"


def test_i18n_placeholder_and_fallback() -> None:
    assert t("home.alert.error_title", reason="超时") == "任务出错：超时"
    i18n = I18n("nonexistent_locale")
    assert i18n.t("wizard.step1.title") == "欢迎使用 ShizukuWizard"
    locales = i18n.available_locales()
    assert ("zh_CN", "简体中文（中国）") in locales
    assert ("ja_JP", "日本語（日本）") in locales
    assert ("en_US", "English (US)") in locales


def test_gui_no_webview_imports() -> None:
    forbidden = ("qtwebengine", "qwebengine", "webview", "pywebview", "cefpython")
    for py_file in GUI_DIR.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    low = alias.name.lower()
                    assert not any(f in low for f in forbidden), f"Forbidden import {alias.name} in {py_file}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                low = node.module.lower()
                assert not any(f in low for f in forbidden), f"Forbidden import {node.module} in {py_file}"


def test_gui_window_offscreen_smoke() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from shizuku_wizard.gui.app import BUNDLED_FONTS_DIR, ShizukuWindow, _load_bundled_fonts

    app = QApplication.instance() or QApplication([])
    assert BUNDLED_FONTS_DIR.is_dir()
    assert list(BUNDLED_FONTS_DIR.glob("*.ttf")), "Bundled Sarasa Gothic SC fonts must exist"
    loaded_fonts = _load_bundled_fonts()
    assert loaded_fonts, "Bundled fonts must load via QFontDatabase.addApplicationFont"
    with tempfile.TemporaryDirectory() as tmp:
        layout = Paths(root=Path(tmp))
        backend = AppBackend(layout)
        backend.set_bark_config(enabled=True, bark_key="test-key-123")
        assert backend.get_bark_key() == "test-key-123"
        win = ShizukuWindow(backend)
        win._main._alert_stack.show_high_temp("43.2°C", bark_enabled=True)
        win._main._alert_stack.show_error("测试错误", bark_enabled=False)
        win._on_locale_changed("zh_CN")
        assert backend.get_locale() == "zh_CN"
        win._show_goodbye(
            {
                "mode": "chapters",
                "completed_chapters": 3,
                "completed_events": 1,
                "partial_events": 1,
                "restored_timeout_ms": 60000,
            }
        )
        win._force_close()
        app.processEvents()


def test_live_preview_write_read_and_story_kind() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import threading

    from PIL import Image
    from PySide6.QtWidgets import QApplication

    from shizuku_wizard.gui.widgets.m3_controls import PhonePreviewWidget
    from shizuku_wizard.story_runner import StoryAutomation

    _app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        layout = Paths(root=Path(tmp))
        runner = object.__new__(StoryAutomation)
        runner.layout = layout
        runner._preview_lock = threading.Lock()
        runner._last_preview_ts = 0.0

        img = Image.new("RGB", (2388, 1080), (40, 120, 140))
        runner._update_live_preview(img, "story", force=True)

        backend = AppBackend(layout)
        res = backend.read_latest_live_preview()
        assert res is not None
        data, kind, mtime = res
        assert data and kind == "story" and mtime > 0

        widget = PhonePreviewWidget()
        widget.set_frame_bytes(data, kind=kind)
        assert not widget._is_unknown
        widget.set_frame_bytes(data, kind="narration")
        assert not widget._is_unknown
        widget.set_frame_bytes(data, kind="start_dialog")
        assert not widget._is_unknown
        # Transient unknown right after a known frame must NOT flash blur warning
        widget.set_frame_bytes(data, kind="unknown")
        assert not widget._is_unknown
        # Explicit error or prolonged unknown must trigger blur warning
        widget.set_frame_bytes(data, kind="unknown", force_unknown=True)
        assert widget._is_unknown


def test_detect_system_locale_matches_exact_prefix_and_falls_back_to_zh_cn() -> None:
    from shizuku_wizard.i18n import detect_system_locale

    assert detect_system_locale(raw_os_locale="ja_JP") == "ja_JP"
    assert detect_system_locale(raw_os_locale="ja-JP.UTF-8") == "ja_JP"
    assert detect_system_locale(raw_os_locale="en_US") == "en_US"
    assert detect_system_locale(raw_os_locale="en_GB") == "en_US"
    assert detect_system_locale(raw_os_locale="zh_CN") == "zh_CN"
    # Unsupported OS language falls back to zh_CN
    assert detect_system_locale(raw_os_locale="fr_FR") == "zh_CN"
    assert detect_system_locale(raw_os_locale="") == "zh_CN"
