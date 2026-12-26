"""Main native desktop window & entry point for ShizukuWizard (zero webviews)."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QCloseEvent, QFont, QFontDatabase, QIcon, QImage, QMouseEvent, QPixmap, QShowEvent
from PySide6.QtWidgets import QApplication, QMainWindow, QStackedWidget

from shizuku_wizard.backend import AppBackend
from shizuku_wizard.gui.goodbye_view import GoodbyeView
from shizuku_wizard.gui.icons import make_icon
from shizuku_wizard.gui.main_view import MainView
from shizuku_wizard.gui.theme import build_stylesheet, get_palette
from shizuku_wizard.gui.wizard_view import WizardView
from shizuku_wizard.i18n import current_language_name, set_locale, t
from shizuku_wizard.paths import Paths

APP_ICON_PATH = Path(__file__).resolve().parent / "assets" / "shizuku_wizard.ico"
BUNDLED_FONTS_DIR = Path(__file__).resolve().parent / "assets" / "fonts"


def _load_app_icon() -> QIcon:
    if APP_ICON_PATH.is_file():
        icon = QIcon(str(APP_ICON_PATH))
        if not icon.isNull() and icon.availableSizes():
            return icon
        # Fallback when PyInstaller omits Qt's qico.dll imageformat plugin:
        # decode the bundled .ico via Pillow (always bundled) into multi-size QPixmaps.
        try:
            from PIL import Image

            built = QIcon()
            with Image.open(APP_ICON_PATH) as src:
                base = src.convert("RGBA")
                for sz in (16, 24, 32, 48, 64, 128, 256):
                    resized = base.resize((sz, sz), Image.Resampling.LANCZOS)
                    raw = resized.tobytes("raw", "RGBA")
                    qimg = QImage(raw, sz, sz, sz * 4, QImage.Format.Format_RGBA8888).copy()
                    built.addPixmap(QPixmap.fromImage(qimg))
            if not built.isNull():
                return built
        except Exception:  # noqa: BLE001
            pass
    return make_icon("water_drop", "#006A65", 64)


def _apply_windows_taskbar_icon(hwnd: int) -> None:
    """Set native Win32 WM_SETICON directly from shizuku_wizard.ico so taskbar icon never falls back."""
    if sys.platform != "win32" or not hwnd or not APP_ICON_PATH.is_file():
        return
    try:
        user32 = ctypes.windll.user32
        image_icon = 1
        lr_loadfromfile = 0x0010
        wm_seticon = 0x0080
        icon_small = 0
        icon_big = 1
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.LoadImageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SendMessageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_size_t,
            ctypes.c_void_p,
        ]
        hicon_big = user32.LoadImageW(None, str(APP_ICON_PATH), image_icon, 256, 256, lr_loadfromfile)
        hicon_small = user32.LoadImageW(None, str(APP_ICON_PATH), image_icon, 32, 32, lr_loadfromfile)
        if hicon_big:
            user32.SendMessageW(ctypes.c_void_p(hwnd), wm_seticon, icon_big, hicon_big)
        if hicon_small:
            user32.SendMessageW(ctypes.c_void_p(hwnd), wm_seticon, icon_small, hicon_small)
    except Exception:  # noqa: BLE001
        pass


def _set_windows_app_id() -> None:
    """Assign an explicit AppUserModelID so Windows taskbar uses our icon, not Python's."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ShizukuWizard.DesktopApp")
        except Exception:  # noqa: BLE001
            pass


def _apply_windows_dwm_round_corners(hwnd: int) -> None:
    """Ask Windows 11 DWM for native rounded corners & soft drop shadow on frameless window."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        dwmapi = ctypes.windll.dwmapi
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2
        pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref))
        # DWMWA_BORDER_COLOR = 34 (subtle mint-gray #CFE0DC in COLORREF 0x00BBGGRR)
        border = ctypes.c_uint(0x00DCE0CF)
        dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 34, ctypes.byref(border), ctypes.sizeof(border))
    except Exception:  # noqa: BLE001
        pass


class ShizukuWindow(QMainWindow):
    """Top-level frameless Material You desktop window: Wizard -> Main App -> Goodbye."""

    _RESIZE_MARGIN = 6

    def __init__(self, backend: AppBackend) -> None:
        super().__init__()
        self._backend = backend
        self._allow_close = False
        self._dwm_applied = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Window
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinMaxButtonsHint
        )
        self.setWindowTitle(t("app.window_title"))
        self.setWindowIcon(_load_app_icon())
        self.resize(1080, 660)
        self.setMinimumSize(980, 620)
        self.setMouseTracking(True)

        self._stack = QStackedWidget()
        self.setCentralWidget(self._stack)

        self._build_views()
        self._apply_theme()

        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.installEventFilter(self)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._dwm_applied:
            self._dwm_applied = True
            hwnd = int(self.winId())
            _apply_windows_dwm_round_corners(hwnd)
            _apply_windows_taskbar_icon(hwnd)

    def _edges_at(self, global_pos) -> Qt.Edge:
        if self.isMaximized():
            return Qt.Edge(0)
        local = self.mapFromGlobal(global_pos)
        m = self._RESIZE_MARGIN
        w, h = self.width(), self.height()
        edges = Qt.Edge(0)
        if local.x() <= m:
            edges |= Qt.Edge.LeftEdge
        elif local.x() >= w - m:
            edges |= Qt.Edge.RightEdge
        if local.y() <= m:
            edges |= Qt.Edge.TopEdge
        elif local.y() >= h - m:
            edges |= Qt.Edge.BottomEdge
        return edges

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if isinstance(event, QMouseEvent) and self.isVisible() and self.isActiveWindow():
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                edges = self._edges_at(event.globalPosition().toPoint())
                if edges != Qt.Edge(0):
                    handle = self.windowHandle()
                    if handle is not None and handle.startSystemResize(edges):
                        return True
            elif event.type() == QEvent.Type.MouseMove and event.buttons() == Qt.MouseButton.NoButton:
                edges = self._edges_at(event.globalPosition().toPoint())
                if edges in (Qt.Edge.LeftEdge | Qt.Edge.TopEdge, Qt.Edge.RightEdge | Qt.Edge.BottomEdge):
                    self.setCursor(Qt.CursorShape.SizeFDiagCursor)
                elif edges in (Qt.Edge.RightEdge | Qt.Edge.TopEdge, Qt.Edge.LeftEdge | Qt.Edge.BottomEdge):
                    self.setCursor(Qt.CursorShape.SizeBDiagCursor)
                elif edges in (Qt.Edge.LeftEdge, Qt.Edge.RightEdge):
                    self.setCursor(Qt.CursorShape.SizeHorCursor)
                elif edges in (Qt.Edge.TopEdge, Qt.Edge.BottomEdge):
                    self.setCursor(Qt.CursorShape.SizeVerCursor)
                elif self.cursor().shape() in {
                    Qt.CursorShape.SizeFDiagCursor,
                    Qt.CursorShape.SizeBDiagCursor,
                    Qt.CursorShape.SizeHorCursor,
                    Qt.CursorShape.SizeVerCursor,
                }:
                    self.unsetCursor()
        return super().eventFilter(watched, event)

    def _build_views(self) -> None:
        self._wizard = WizardView(self._backend, self)
        self._main = MainView(self._backend, self)
        self._goodbye = GoodbyeView(self)

        self._stack.addWidget(self._wizard)   # 0
        self._stack.addWidget(self._main)     # 1
        self._stack.addWidget(self._goodbye)  # 2

        self._wizard.enter_main_requested.connect(self._enter_main)
        self._wizard.locale_changed.connect(self._on_locale_changed)

        self._main.back_to_wizard_requested.connect(self._back_to_wizard)
        self._main.safe_exit_completed.connect(self._show_goodbye)
        self._main.locale_changed.connect(self._on_locale_changed)

        self._goodbye.restart_requested.connect(self._back_to_wizard)
        self._goodbye.close_requested.connect(self._force_close)

    def _on_locale_changed(self, locale_code: str) -> None:
        self._backend.set_locale(locale_code)
        self.setWindowTitle(t("app.window_title"))

        cur_view = self._stack.currentIndex()
        cur_step = self._wizard.current_step
        cur_page = self._main.current_page_index

        old_views = (self._wizard, self._main, self._goodbye)
        self._wizard.cleanup()
        self._main.cleanup()
        for w in old_views:
            self._stack.removeWidget(w)
            w.deleteLater()

        self._build_views()
        self._apply_theme()

        if cur_view == 1:
            self._main.on_enter_dashboard()
            self._main._switch_page(cur_page)
            self._stack.setCurrentIndex(1)
            self._main.show_toast(t("dialog.language.switched_toast", language=current_language_name()))
        elif cur_view == 2:
            self._stack.setCurrentIndex(2)
        else:
            self._wizard.go_step(cur_step)
            self._stack.setCurrentIndex(0)

    def _apply_theme(self) -> None:
        palette = get_palette(False)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setStyleSheet(build_stylesheet(palette))
        self._wizard.apply_palette(palette)
        self._main.apply_palette(palette)
        self._goodbye.apply_palette(palette)

    def _enter_main(self) -> None:
        self._main.on_enter_dashboard()
        self._stack.setCurrentIndex(1)
        if getattr(self._wizard, "had_multiple_online_devices", False):
            active = self._backend.active_device()
            if active is not None:
                self._main.show_toast(t("wizard.step3.multi_instance_toast", name=active.name))

    def _back_to_wizard(self) -> None:
        self._main.on_leave_dashboard()
        self._wizard.go_step(0)
        self._stack.setCurrentIndex(0)

    def _show_goodbye(self, summary: dict) -> None:
        self._main.on_leave_dashboard()
        self._goodbye.set_summary(
            mode=str(summary.get("mode", "all")),
            completed_chapters=int(summary.get("completed_chapters", 0)),
            completed_events=int(summary.get("completed_events", 0)),
            partial_events=int(summary.get("partial_events", 0)),
            story_completion_rate=str(summary.get("story_completion_rate") or "--"),
            restored_timeout_ms=summary.get("restored_timeout_ms"),
        )
        self._stack.setCurrentIndex(2)

    def _force_close(self) -> None:
        self._allow_close = True
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._allow_close or self._stack.currentIndex() != 1:
            self._wizard.cleanup()
            self._main.cleanup()
            event.accept()
            return
        # On the Main Dashboard: always route window X through Safe Exit -> Goodbye page
        event.ignore()
        if self._backend.is_running:
            self._main.show_toast(t("nav.cannot_exit_running"))
            return
        self._main._open_safe_exit()


def _load_bundled_fonts() -> list[str]:
    """Register bundled Sarasa Gothic SC fonts into Qt so users need zero system font install."""
    loaded_families: list[str] = []
    if not BUNDLED_FONTS_DIR.is_dir():
        return loaded_families
    for font_path in sorted(BUNDLED_FONTS_DIR.glob("*.ttf")):
        font_id = QFontDatabase.addApplicationFont(str(font_path))
        if font_id >= 0:
            for fam in QFontDatabase.applicationFontFamilies(font_id):
                if fam not in loaded_families:
                    loaded_families.append(fam)
    return loaded_families


def _configure_app_font(app: QApplication) -> None:
    """Load bundled Sarasa Gothic SC (更纱黑体) first, then apply smooth anti-aliased rendering."""
    bundled = _load_bundled_fonts()
    installed = set(QFontDatabase.families())
    chosen: str | None = None
    for candidate in (
        "Sarasa Gothic SC",
        "更纱黑体 SC",
        "Sarasa UI SC",
        "更纱黑体 UI SC",
    ):
        if candidate in bundled:
            chosen = candidate
            break
    if chosen is None and bundled:
        chosen = bundled[0]
    if chosen is None:
        for candidate in (
            "Sarasa Gothic SC",
            "更纱黑体 SC",
            "Sarasa UI SC",
            "更纱黑体 UI SC",
            "Noto Sans SC",
            "Microsoft YaHei UI",
        ):
            if candidate in installed:
                chosen = candidate
                break
    font = QFont(chosen) if chosen else QFont(app.font())
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)


def main(argv: list[str] | None = None) -> int:
    _set_windows_app_id()
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(t("app.name"))
    app.setWindowIcon(_load_app_icon())
    _configure_app_font(app)

    layout = Paths.discover()
    try:
        backend = AppBackend(layout)
        set_locale(backend.get_locale())
        win = ShizukuWindow(backend)
        win.show()
        return app.exec()
    except Exception:  # noqa: BLE001
        import traceback

        from PySide6.QtWidgets import QMessageBox

        tb = traceback.format_exc()
        try:
            layout.work.mkdir(parents=True, exist_ok=True)
            (layout.work / "gui_crash.log").write_text(tb, encoding="utf-8")
        except OSError:
            pass
        QMessageBox.critical(None, t("app.crash_title"), tb)
        return 1
