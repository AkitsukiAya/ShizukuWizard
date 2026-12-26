"""Main Material You desktop dashboard (Sidebar + 4 Pages + Floating Alert Stack)."""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from shizuku_wizard import __version__
from shizuku_wizard.backend import AppBackend, DeviceTelemetry, RunEvent, RunRequest, SavedDevice
from shizuku_wizard.gui.dialogs import (
    EditDeviceDialog,
    RegisterDeviceDialog,
    SafeExitDialog,
    format_brightness,
    format_connection,
    format_timeout,
)
from shizuku_wizard.gui.icons import draw_icon_pixmap, make_icon
from shizuku_wizard.gui.theme import LIGHT_PALETTE, ThemePalette
from shizuku_wizard.gui.widgets.m3_controls import (
    AlertStackWidget,
    BatteryRingWidget,
    DraggableTitleBar,
    M3ProgressBar,
    M3Switch,
    PhonePreviewWidget,
    SafeExitButton,
    WindowControlsWidget,
)
from shizuku_wizard.i18n import t

HIGH_TEMP_THRESHOLD_C = 42.0


class _TelemetryWorker(QThread):
    telemetry_ready = Signal(object)  # DeviceTelemetry | None
    frame_ready = Signal(object, str)  # bytes | None, kind

    def __init__(self, backend: AppBackend, *, fetch_frame: bool = False) -> None:
        super().__init__()
        self._backend = backend
        self._fetch_frame = fetch_frame

    def run(self) -> None:
        tel = self._backend.read_device_telemetry()
        self.telemetry_ready.emit(tel)
        if self._fetch_frame and not self._backend.is_running:
            png = self._backend.capture_idle_screenshot()
            if png:
                self.frame_ready.emit(png, "")


class _BarkTestWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, backend: AppBackend) -> None:
        super().__init__()
        self._backend = backend

    def run(self) -> None:
        ok, msg = self._backend.send_test_bark()
        self.done.emit(ok, msg)


class _HighTempBarkWorker(QThread):
    def __init__(self, backend: AppBackend, temp_c: float, device_name: str) -> None:
        super().__init__()
        self._backend = backend
        self._temp_c = temp_c
        self._device_name = device_name

    def run(self) -> None:
        self._backend.send_high_temp_bark(self._temp_c, self._device_name)


class _GoalCard(QFrame):
    """Clickable Material 3 goal option card with smooth typography scaling."""

    clicked = Signal(str)

    def __init__(self, mode: str, icon_name: str, title: str, desc: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mode = mode
        self._icon_name = icon_name
        self._palette: ThemePalette = LIGHT_PALETTE
        self._scale_progress: float = 0.0
        self._last_icon_px: int = 18

        # Compact (with count row) -> Expanded (infinite loop mode, no count row)
        if mode == "all":
            self._title_pt = (10.2, 13.2)
            self._desc_pt = (8.7, 10.5)
            self._icon_px = (18, 23)
            self._spacing_px = (4, 6)
        else:
            self._title_pt = (10.2, 11.4)
            self._desc_pt = (8.7, 9.4)
            self._icon_px = (18, 20)
            self._spacing_px = (4, 5)

        self.setProperty("goal", "normal")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(13, 10, 13, 10)
        self._lay.setSpacing(4)
        self._lay.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        head = QHBoxLayout()
        head.setSpacing(7)
        self._icon_lbl = QLabel()
        self._icon_lbl.setFixedSize(18, 18)
        self._icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title_lbl = QLabel(title)
        head.addWidget(self._icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self._title_lbl, 1, Qt.AlignmentFlag.AlignVCenter)
        self._lay.addLayout(head)

        self._desc_lbl = QLabel(desc)
        self._desc_lbl.setWordWrap(True)
        self._desc_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._desc_lbl.setProperty("role", "muted")
        self._lay.addWidget(self._desc_lbl)

        self._apply_typography(0.0, force_icon=True)

    def _apply_typography(self, progress: float, *, force_icon: bool = False) -> None:
        self._scale_progress = max(0.0, min(1.0, float(progress)))
        p = self._scale_progress

        t_pt = self._title_pt[0] + (self._title_pt[1] - self._title_pt[0]) * p
        d_pt = self._desc_pt[0] + (self._desc_pt[1] - self._desc_pt[0]) * p
        i_px = int(round(self._icon_px[0] + (self._icon_px[1] - self._icon_px[0]) * p))
        sp_px = int(round(self._spacing_px[0] + (self._spacing_px[1] - self._spacing_px[0]) * p))

        base_font = QApplication.font()
        tf = QFont(base_font)
        tf.setWeight(QFont.Weight.Bold)
        tf.setPointSizeF(t_pt)
        self._title_lbl.setFont(tf)

        df = QFont(base_font)
        df.setWeight(QFont.Weight.Normal)
        df.setPointSizeF(d_pt)
        self._desc_lbl.setFont(df)

        self._lay.setSpacing(sp_px)
        if force_icon or i_px != self._last_icon_px:
            self._last_icon_px = i_px
            self._icon_lbl.setFixedSize(i_px, i_px)
            self._icon_lbl.setPixmap(draw_icon_pixmap(self._icon_name, self._palette.primary, i_px))

    def set_expanded(self, expanded: bool) -> None:
        self._apply_typography(1.0 if expanded else 0.0, force_icon=True)

    def apply_palette(self, p: ThemePalette) -> None:
        self._palette = p
        self._apply_typography(self._scale_progress, force_icon=True)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("goal", "selected" if selected else "normal")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        self.clicked.emit(self._mode)
        super().mousePressEvent(event)


def _add_card_shadow(card: QFrame) -> None:
    shadow = QGraphicsDropShadowEffect(card)
    shadow.setBlurRadius(18)
    shadow.setOffset(0, 3)
    shadow.setColor(QColor(0, 40, 38, 18))
    card.setGraphicsEffect(shadow)


class _FocusRevealLineEdit(QLineEdit):
    """Shows compact masked dots when idle, reveals plain text while focused."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setEchoMode(QLineEdit.EchoMode.Password)
        self._apply_mask_style(masked=True)

    def _apply_mask_style(self, *, masked: bool) -> None:
        if masked:
            # Small subtle middle-dot (· = U+00B7) instead of chunky full-size password circles
            self.setStyleSheet("lineedit-password-character: 183; font-size: 15px; letter-spacing: 2px;")
        else:
            self.setStyleSheet("font-size: 13.5px; letter-spacing: 0px;")

    def focusInEvent(self, event) -> None:  # noqa: N802
        self.setEchoMode(QLineEdit.EchoMode.Normal)
        self._apply_mask_style(masked=False)
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self.setEchoMode(QLineEdit.EchoMode.Password)
        self._apply_mask_style(masked=True)
        super().focusOutEvent(event)


class _DeviceManageCard(QFrame):
    edit_clicked = Signal(str)
    field_toggled = Signal(str, str, bool)

    def __init__(
        self,
        dev: SavedDevice,
        active: bool,
        palette: ThemePalette,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._name = dev.name
        self.setProperty("card", "tonal-selected" if active else "tonal")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        left_col = QVBoxLayout()
        left_col.setSpacing(3)

        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        name_lbl = QLabel(dev.name)
        name_lbl.setStyleSheet("font-size: 15px; font-weight: 700;")
        sn_lbl = QLabel(t("app.common.serial_prefix", serial=dev.device_id))
        sn_lbl.setProperty("pill", "serial")
        sn_lbl.setStyleSheet("padding-bottom: 1px;")
        name_row.addWidget(name_lbl, 0, Qt.AlignmentFlag.AlignBottom)
        name_row.addWidget(sn_lbl, 0, Qt.AlignmentFlag.AlignBottom)
        if active:
            badge = QLabel(t("devices.current_badge"))
            badge.setProperty("pill", "primary-chip")
            name_row.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        name_row.addStretch(1)
        left_col.addLayout(name_row)

        sub = QLabel(
            t(
                "devices.meta_line",
                conn=format_connection(dev.connection),
                timeout=format_timeout(dev.default_timeout_ms),
                brightness=format_brightness(dev.default_brightness, dev.default_brightness_mode),
            )
        )
        sub.setProperty("role", "muted")
        sub.setStyleSheet("font-size: 11.5px;")
        left_col.addWidget(sub)
        head.addLayout(left_col, 1)

        edit_btn = QPushButton(t("app.common.edit"))
        edit_btn.setProperty("btn", "tonal")
        edit_btn.setStyleSheet("min-height: 30px; max-height: 30px; border-radius: 15px; padding: 0 12px; font-size: 12px;")
        edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        edit_btn.clicked.connect(lambda: self.edit_clicked.emit(self._name))
        head.addWidget(edit_btn, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(head)

        dim_sw = M3Switch(dev.dim_screen_on_read)
        dim_sw.apply_palette(palette)
        dim_sw.toggled.connect(lambda checked: self.field_toggled.emit(self._name, "dim", checked))
        lay.addWidget(self._make_switch_row(t("devices.switch_dim_title"), t("devices.switch_dim_desc"), dim_sw))

        sleep_sw = M3Switch(dev.sleep_on_complete)
        sleep_sw.apply_palette(palette)
        sleep_sw.toggled.connect(lambda checked: self.field_toggled.emit(self._name, "sleep", checked))
        lay.addWidget(
            self._make_switch_row(t("devices.switch_sleep_title"), t("devices.switch_sleep_desc"), sleep_sw)
        )

    def _make_switch_row(self, title: str, desc: str, sw: M3Switch) -> QWidget:
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 4, 0, 4)
        rl.setSpacing(10)
        col = QVBoxLayout()
        col.setSpacing(2)
        tl = QLabel(title)
        tl.setStyleSheet("font-size: 13px; font-weight: 600;")
        dl = QLabel(desc)
        dl.setProperty("role", "muted")
        dl.setStyleSheet("font-size: 11.5px;")
        dl.setWordWrap(True)
        dl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        col.addWidget(tl)
        col.addWidget(dl)
        rl.addLayout(col, 1)
        rl.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
        return row


class MainView(QWidget):
    """Main desktop dashboard shell hosting sidebar, 4 pages, and floating alerts."""

    back_to_wizard_requested = Signal()
    safe_exit_completed = Signal(dict)
    locale_changed = Signal(str)
    _backend_event_signal = Signal(object)  # RunEvent bridged safely onto Qt GUI thread

    def __init__(self, backend: AppBackend, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._palette = LIGHT_PALETTE

        self._selected_mode = "all"
        self._target_count = 3
        self._min_battery = self._backend.get_min_battery_percent(15)
        self._is_high_temp = False
        self._high_temp_alerted = False
        self._high_temp_dismissed = False
        self._log_mode = "raw"

        self._completed_chapters = 0
        self._completed_events = 0
        self._partial_events = 0
        self._story_completion_rate = "--"
        self._current_event_title = ""
        self._raw_logs: deque[str] = deque(maxlen=600)
        self._summary_logs: deque[str] = deque(maxlen=200)
        self._feed_entries: deque[tuple[str, str]] = deque(maxlen=40)

        self._tel_worker: _TelemetryWorker | None = None
        self._bark_worker: _BarkTestWorker | None = None
        self._temp_bark_worker: _HighTempBarkWorker | None = None

        self._unsub = self._backend.subscribe(self._on_backend_event_threadsafe)
        self._backend_event_signal.connect(self._handle_backend_event)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(3000)
        self._poll_timer.timeout.connect(lambda: self._poll_telemetry(fetch_frame=False))

        self._last_preview_mtime: float = 0.0
        self._preview_timer = QTimer(self)
        self._preview_timer.setInterval(1200)
        self._preview_timer.timeout.connect(self._poll_live_preview)

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._hide_toast)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_sidebar())

        self._right_area = QWidget()
        right_lay = QVBoxLayout(self._right_area)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(0)
        right_lay.addWidget(self._build_topbar())

        self._pages = QStackedWidget()
        self._pages.addWidget(self._build_home_page())
        self._pages.addWidget(self._build_devices_page())
        self._pages.addWidget(self._build_logs_page())
        self._pages.addWidget(self._build_settings_page())
        right_lay.addWidget(self._pages, 1)
        root.addWidget(self._right_area, 1)

        # Floating top-right alert stack inside right area
        self._alert_stack = AlertStackWidget(self._right_area)
        self._alert_stack.view_logs_clicked.connect(lambda: self._switch_page(2))
        self._alert_stack.temp_dismissed.connect(self._on_temp_dismissed)
        self._alert_stack.error_dismissed.connect(self._on_error_dismissed)

        # Bottom-center toast overlay with smooth slide + fade animation
        self._toast = QLabel(self)
        self._toast.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._toast_opacity = QGraphicsOpacityEffect(self._toast)
        self._toast_opacity.setOpacity(0.0)
        self._toast.setGraphicsEffect(self._toast_opacity)
        self._toast_fade_anim: QPropertyAnimation | None = None
        self._toast_slide_anim: QPropertyAnimation | None = None
        self._toast.hide()

        self.apply_palette(LIGHT_PALETTE)
        self._switch_page(0)
        self._select_goal(self._selected_mode)

    # ---------- Sidebar & Topbar ----------
    def _build_sidebar(self) -> QFrame:
        drawer = QFrame()
        drawer.setObjectName("NavDrawer")
        drawer.setFixedWidth(208)
        lay = QVBoxLayout(drawer)
        lay.setContentsMargins(12, 16, 12, 14)
        lay.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(6, 0, 6, 12)
        brand_row.setSpacing(10)
        self._side_brand_icon = QLabel()
        self._side_brand_icon.setFixedSize(34, 34)
        self._side_brand_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b_col = QVBoxLayout()
        b_col.setSpacing(1)
        b_title = QLabel(t("app.name"))
        b_title.setStyleSheet("font-size: 14.5px; font-weight: 700;")
        b_sub = QLabel(f"{t('app.subtitle')} · v{__version__}")
        b_sub.setProperty("role", "muted")
        b_sub.setStyleSheet("font-size: 10.5px;")
        b_col.addWidget(b_title)
        b_col.addWidget(b_sub)
        brand_row.addWidget(self._side_brand_icon)
        brand_row.addLayout(b_col, 1)
        lay.addLayout(brand_row)

        self._nav_buttons: list[QPushButton] = []
        nav_specs = [
            ("home", t("nav.home")),
            ("smartphone", t("nav.devices")),
            ("terminal", t("nav.logs")),
            ("settings", t("nav.settings")),
        ]
        for idx, (_icon_name, label) in enumerate(nav_specs):
            btn = QPushButton(label)
            btn.setProperty("nav", "true")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=idx: self._switch_page(i))
            self._nav_buttons.append(btn)
            lay.addWidget(btn)

        lay.addStretch(1)

        # Footer: fixed-height slot for Safe Exit button so status pill never jumps
        footer = QWidget()
        fl = QVBoxLayout(footer)
        fl.setContentsMargins(0, 8, 0, 0)
        fl.setSpacing(8)

        exit_slot = QWidget()
        exit_slot.setFixedHeight(42)
        esl = QVBoxLayout(exit_slot)
        esl.setContentsMargins(0, 2, 0, 2)
        self._safe_exit_btn = SafeExitButton(t("nav.safe_exit"))
        self._safe_exit_btn.clicked.connect(self._open_safe_exit)
        esl.addWidget(self._safe_exit_btn)
        fl.addWidget(exit_slot)

        self._status_pill = QFrame()
        self._status_pill.setProperty("card", "stat")
        spl = QHBoxLayout(self._status_pill)
        spl.setContentsMargins(12, 8, 12, 8)
        spl.setSpacing(8)
        self._status_dot = QLabel("●")
        self._status_dot.setStyleSheet("font-size: 11px; color: #16A34A;")
        self._status_text = QLabel(t("nav.status_idle"))
        self._status_text.setStyleSheet("font-size: 12px; font-weight: 600;")
        spl.addWidget(self._status_dot)
        spl.addWidget(self._status_text, 1)
        fl.addWidget(self._status_pill)

        lay.addWidget(footer)
        return drawer

    def _build_topbar(self) -> QFrame:
        bar = DraggableTitleBar()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(56)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(18, 0, 14, 0)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        col.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self._page_title = QLabel()
        self._page_title.setStyleSheet("font-size: 15.5px; font-weight: 700;")
        self._page_desc = QLabel()
        self._page_desc.setProperty("role", "muted")
        self._page_desc.setStyleSheet("font-size: 11px;")
        col.addWidget(self._page_title)
        col.addWidget(self._page_desc)
        lay.addLayout(col, 1)
        lay.addWidget(WindowControlsWidget(bar), 0, Qt.AlignmentFlag.AlignVCenter)
        return bar

    # ---------- Page 1: Home Dashboard ----------
    def _build_home_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 14, 18, 16)
        lay.setSpacing(14)

        # Top row: Device Hero Card + Real-ratio Black-Bezel Phone Preview
        top_row = QHBoxLayout()
        top_row.setSpacing(14)

        hero = QFrame()
        hero.setProperty("card", "true")
        _add_card_shadow(hero)
        hl = QVBoxLayout(hero)
        hl.setContentsMargins(16, 13, 16, 13)
        hl.setSpacing(9)

        h_top = QHBoxLayout()
        h_top.setSpacing(11)
        self._hero_avatar = QLabel()
        self._hero_avatar.setFixedSize(42, 42)
        self._hero_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h_meta = QVBoxLayout()
        h_meta.setSpacing(2)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        self._hero_name = QLabel("--")
        self._hero_name.setStyleSheet("font-size: 16.5px; font-weight: 700;")
        self._hero_serial = QLabel()
        self._hero_serial.setProperty("pill", "serial")
        self._hero_serial.setStyleSheet("padding-bottom: 1px;")
        name_row.addWidget(self._hero_name, 0, Qt.AlignmentFlag.AlignBottom)
        name_row.addWidget(self._hero_serial, 0, Qt.AlignmentFlag.AlignBottom)
        name_row.addStretch(1)
        self._hero_conn = QLabel("--")
        self._hero_conn.setProperty("role", "mono-muted")
        h_meta.addLayout(name_row)
        h_meta.addWidget(self._hero_conn)
        h_top.addWidget(self._hero_avatar)
        h_top.addLayout(h_meta, 1)
        hl.addLayout(h_top)

        policy_bar = QFrame()
        policy_bar.setProperty("card", "policy")
        pl = QHBoxLayout(policy_bar)
        pl.setContentsMargins(8, 5, 8, 5)
        pl.setSpacing(6)
        self._dim_icon, self._hero_dim_lbl, dim_chip = self._make_policy_chip()
        self._sleep_icon, self._hero_sleep_lbl, sleep_chip = self._make_policy_chip()
        pl.addWidget(dim_chip)
        pl.addWidget(sleep_chip)
        pl.addStretch(1)
        hl.addWidget(policy_bar)

        tel_row = QHBoxLayout()
        tel_row.setSpacing(10)

        batt_tile = QFrame()
        batt_tile.setProperty("card", "tile")
        btl = QHBoxLayout(batt_tile)
        btl.setContentsMargins(12, 9, 12, 9)
        btl.setSpacing(10)
        self._battery_ring = BatteryRingWidget()
        btl.addWidget(self._battery_ring)
        b_col = QVBoxLayout()
        b_col.setContentsMargins(0, 0, 0, 0)
        b_col.setSpacing(2)
        b_col.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        chg_row = QHBoxLayout()
        chg_row.setSpacing(3)
        self._bolt_icon = QLabel()
        self._bolt_icon.setFixedSize(15, 15)
        self._bolt_icon.hide()
        self._charge_lbl = QLabel(t("home.hero.battery_unknown"))
        self._charge_lbl.setStyleSheet("font-size: 12.5px; font-weight: 700;")
        chg_row.addWidget(self._bolt_icon)
        chg_row.addWidget(self._charge_lbl)
        chg_row.addStretch(1)
        b_sub = QLabel(t("home.hero.battery_label"))
        b_sub.setProperty("role", "muted")
        b_sub.setStyleSheet("font-size: 11px;")
        b_col.addLayout(chg_row)
        b_col.addWidget(b_sub)
        btl.addLayout(b_col, 1)
        tel_row.addWidget(batt_tile, 1)

        temp_tile = QFrame()
        temp_tile.setProperty("card", "tile")
        ttl = QHBoxLayout(temp_tile)
        ttl.setContentsMargins(14, 9, 14, 9)
        t_col = QVBoxLayout()
        t_col.setContentsMargins(0, 0, 0, 0)
        t_col.setSpacing(2)
        t_col.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self._temp_big = QLabel(t("home.hero.temp_unknown"))
        self._temp_big.setStyleSheet("font-size: 21px; font-weight: 800;")
        self._temp_lbl = QLabel(t("home.hero.temp_normal"))
        self._temp_lbl.setProperty("role", "muted")
        self._temp_lbl.setStyleSheet("font-size: 11px;")
        t_col.addWidget(self._temp_big)
        t_col.addWidget(self._temp_lbl)
        ttl.addLayout(t_col, 1)
        self._temp_icon = QLabel()
        self._temp_icon.setFixedSize(22, 22)
        ttl.addWidget(self._temp_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        tel_row.addWidget(temp_tile, 1)

        hl.addLayout(tel_row)
        top_row.addWidget(hero, 11)

        self._phone_preview = PhonePreviewWidget()
        top_row.addWidget(self._phone_preview, 10)
        lay.addLayout(top_row)

        # Bottom row: Goal Selection Card + Progress/Feed Card
        bot_row = QHBoxLayout()
        bot_row.setSpacing(14)

        goal_card = QFrame()
        goal_card.setProperty("card", "true")
        _add_card_shadow(goal_card)
        gl = QVBoxLayout(goal_card)
        gl.setContentsMargins(16, 14, 16, 14)
        gl.setSpacing(10)

        g_head = QVBoxLayout()
        g_head.setSpacing(2)
        g_title = QLabel(t("home.goal.card_title"))
        g_title.setStyleSheet("font-size: 14.5px; font-weight: 700;")
        g_sub = QLabel(t("home.goal.card_subtitle"))
        g_sub.setProperty("role", "muted")
        g_sub.setStyleSheet("font-size: 11.5px;")
        g_head.addWidget(g_title)
        g_head.addWidget(g_sub)
        gl.addLayout(g_head)

        g_grid = QGridLayout()
        g_grid.setSpacing(10)
        g_grid.setRowStretch(0, 1)
        g_grid.setRowStretch(1, 1)
        g_grid.setColumnStretch(0, 1)
        g_grid.setColumnStretch(1, 1)
        self._goal_cards: dict[str, _GoalCard] = {
            "all": _GoalCard("all", "all_inclusive", t("home.goal.all_title"), t("home.goal.all_desc")),
            "events": _GoalCard(
                "events", "collections_bookmark", t("home.goal.events_title"), t("home.goal.events_desc")
            ),
            "chapters": _GoalCard(
                "chapters", "format_list_numbered", t("home.goal.chapters_title"), t("home.goal.chapters_desc")
            ),
        }
        for card in self._goal_cards.values():
            card.clicked.connect(self._select_goal)
        g_grid.addWidget(self._goal_cards["all"], 0, 0, 1, 2)
        g_grid.addWidget(self._goal_cards["events"], 1, 0)
        g_grid.addWidget(self._goal_cards["chapters"], 1, 1)
        gl.addLayout(g_grid, 1)

        # Count stepper row (hidden in 'all' mode)
        self._count_row = QFrame()
        self._count_row.setProperty("card", "stat")
        cl = QHBoxLayout(self._count_row)
        cl.setContentsMargins(12, 7, 12, 7)
        self._count_lbl = QLabel(t("home.goal.count_events_label"))
        self._count_lbl.setStyleSheet("font-size: 13px; font-weight: 700;")
        dec_btn = QPushButton("−")
        dec_btn.setProperty("btn", "tonal")
        dec_btn.setStyleSheet("min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px; border-radius: 15px; padding: 0; font-size: 16px;")
        dec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        dec_btn.clicked.connect(lambda: self._adjust_count(-1))
        self._count_val = QLabel(str(self._target_count))
        self._count_val.setFixedWidth(28)
        self._count_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._count_val.setStyleSheet("font-size: 15px; font-weight: 700;")
        inc_btn = QPushButton("+")
        inc_btn.setProperty("btn", "tonal")
        inc_btn.setStyleSheet("min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px; border-radius: 15px; padding: 0; font-size: 16px;")
        inc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        inc_btn.clicked.connect(lambda: self._adjust_count(1))
        cl.addWidget(self._count_lbl, 1)
        cl.addWidget(dec_btn)
        cl.addWidget(self._count_val)
        cl.addWidget(inc_btn)
        self._count_row.hide()
        gl.addWidget(self._count_row)

        self._run_btn = QPushButton(t("home.goal.start_btn"))
        self._run_btn.setProperty("btn", "primary")
        self._run_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._run_btn.clicked.connect(self._toggle_run)
        gl.addWidget(self._run_btn)
        bot_row.addWidget(goal_card, 11)

        # Right card: Progress & Key Logs
        prog_card = QFrame()
        prog_card.setProperty("card", "true")
        _add_card_shadow(prog_card)
        prl = QVBoxLayout(prog_card)
        prl.setContentsMargins(16, 14, 16, 14)
        prl.setSpacing(10)

        p_col = QVBoxLayout()
        p_col.setSpacing(2)
        p_title = QLabel(t("home.progress.card_title"))
        p_title.setStyleSheet("font-size: 14.5px; font-weight: 700;")
        self._current_event_lbl = QLabel(t("home.progress.current_event_idle"))
        self._current_event_lbl.setProperty("role", "muted")
        self._current_event_lbl.setWordWrap(True)
        self._current_event_lbl.setStyleSheet("font-size: 11.5px;")
        self._current_chapter_chip = QLabel()
        self._current_chapter_chip.setProperty("role", "muted")
        self._current_chapter_chip.setWordWrap(True)
        self._current_chapter_chip.setStyleSheet("font-size: 11.5px;")
        self._current_chapter_chip.hide()
        p_col.addWidget(p_title)
        p_col.addWidget(self._current_event_lbl)
        p_col.addWidget(self._current_chapter_chip)
        prl.addLayout(p_col)

        self._progress_bar = M3ProgressBar()
        prl.addWidget(self._progress_bar)

        self._stats_row = QHBoxLayout()
        self._stats_row.setSpacing(8)
        prl.addLayout(self._stats_row)

        self._feed_scroll = QScrollArea()
        self._feed_scroll.setWidgetResizable(True)
        self._feed_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._feed_auto_scroll = True
        self._feed_scroll.verticalScrollBar().rangeChanged.connect(self._on_feed_range_changed)
        self._feed_host = QWidget()
        self._feed_lay = QVBoxLayout(self._feed_host)
        self._feed_lay.setContentsMargins(0, 0, 0, 0)
        self._feed_lay.setSpacing(6)
        self._feed_empty = QLabel(t("home.progress.empty_feed"))
        self._feed_empty.setProperty("role", "muted")
        self._feed_empty.setWordWrap(True)
        self._feed_empty.setStyleSheet("font-size: 12px; padding: 10px 4px;")
        self._feed_lay.addWidget(self._feed_empty)
        self._feed_lay.addStretch(1)
        self._feed_scroll.setWidget(self._feed_host)
        prl.addWidget(self._feed_scroll, 1)

        bot_row.addWidget(prog_card, 10)
        lay.addLayout(bot_row, 1)

        self._select_goal("all")
        return page

    def _make_policy_chip(self) -> tuple[QLabel, QLabel, QFrame]:
        chip = QFrame()
        chip.setProperty("card", "true")
        chip.setStyleSheet("border: none; border-radius: 11px; min-height: 22px; max-height: 22px;")
        cl = QHBoxLayout(chip)
        cl.setContentsMargins(8, 0, 8, 0)
        cl.setSpacing(4)
        icon_lbl = QLabel()
        icon_lbl.setFixedSize(14, 14)
        text_lbl = QLabel()
        text_lbl.setProperty("role", "muted")
        text_lbl.setStyleSheet("font-size: 11px; font-weight: 600;")
        cl.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        cl.addWidget(text_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        return icon_lbl, text_lbl, chip

    # ---------- Page 2: Device Management ----------
    def _build_devices_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 14, 18, 16)

        card = QFrame()
        card.setProperty("card", "true")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(18, 16, 18, 16)
        cl.setSpacing(12)

        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(2)
        ttl = QLabel(t("devices.card_title"))
        ttl.setStyleSheet("font-size: 15px; font-weight: 700;")
        sub = QLabel(t("devices.card_subtitle"))
        sub.setProperty("role", "muted")
        sub.setStyleSheet("font-size: 12px;")
        col.addWidget(ttl)
        col.addWidget(sub)
        reg_btn = QPushButton(t("devices.register_btn"))
        reg_btn.setProperty("btn", "tonal")
        reg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reg_btn.clicked.connect(self._open_register_device)
        head.addLayout(col, 1)
        head.addWidget(reg_btn)
        cl.addLayout(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        self._dev_grid = QGridLayout(host)
        self._dev_grid.setContentsMargins(0, 0, 0, 0)
        self._dev_grid.setSpacing(14)
        self._dev_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._dev_grid.setColumnStretch(0, 1)
        self._dev_grid.setColumnStretch(1, 1)
        scroll.setWidget(host)
        cl.addWidget(scroll, 1)

        lay.addWidget(card, 1)
        return page

    # ---------- Page 3: Live Logs ----------
    def _build_logs_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 14, 18, 16)

        card = QFrame()
        card.setProperty("card", "true")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(10)

        head = QHBoxLayout()
        self._log_tab_raw = QPushButton(t("logs.tab_raw"))
        self._log_tab_raw.setProperty("seg", "active")
        self._log_tab_raw.setCursor(Qt.CursorShape.PointingHandCursor)
        self._log_tab_raw.clicked.connect(lambda: self._set_log_mode("raw"))
        self._log_tab_sum = QPushButton(t("logs.tab_summary"))
        self._log_tab_sum.setProperty("seg", "normal")
        self._log_tab_sum.setCursor(Qt.CursorShape.PointingHandCursor)
        self._log_tab_sum.clicked.connect(lambda: self._set_log_mode("summary"))
        head.addWidget(self._log_tab_raw)
        head.addWidget(self._log_tab_sum)
        head.addStretch(1)

        copy_btn = QPushButton(t("logs.copy_btn"))
        copy_btn.setProperty("btn", "tonal")
        copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_btn.clicked.connect(self._copy_logs)
        clear_btn = QPushButton(t("logs.clear_btn"))
        clear_btn.setProperty("btn", "tonal")
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(self._clear_logs)
        head.addWidget(copy_btn)
        head.addSpacing(6)
        head.addWidget(clear_btn)
        cl.addLayout(head)

        self._log_terminal = QPlainTextEdit()
        self._log_terminal.setObjectName("LogTerminal")
        self._log_terminal.setReadOnly(True)
        self._log_terminal.setMaximumBlockCount(2000)
        cl.addWidget(self._log_terminal, 1)

        lay.addWidget(card, 1)
        return page

    # ---------- Page 4: Settings ----------
    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(18, 14, 18, 16)
        lay.setSpacing(14)

        # Bark card
        bark_card = QFrame()
        bark_card.setProperty("card", "true")
        bl = QVBoxLayout(bark_card)
        bl.setContentsMargins(18, 16, 18, 16)
        bl.setSpacing(10)

        b_head = QVBoxLayout()
        b_head.setSpacing(2)
        bt = QLabel(t("settings.bark_title"))
        bt.setStyleSheet("font-size: 15px; font-weight: 700;")
        bs = QLabel(t("settings.bark_subtitle"))
        bs.setProperty("role", "muted")
        bs.setStyleSheet("font-size: 12px;")
        bs.setWordWrap(True)
        bs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        b_head.addWidget(bt)
        b_head.addWidget(bs)
        bl.addLayout(b_head)

        bark_enabled, bark_raw_key = self._backend.get_bark_settings()
        bark_sw_row = QHBoxLayout()
        bark_sw_col = QVBoxLayout()
        bark_sw_col.setSpacing(2)
        bsw_t = QLabel(t("settings.bark_enable_title"))
        bsw_t.setStyleSheet("font-size: 13.5px; font-weight: 700;")
        bsw_d = QLabel(t("settings.bark_enable_desc"))
        bsw_d.setProperty("role", "muted")
        bsw_d.setStyleSheet("font-size: 11.5px;")
        bsw_d.setWordWrap(True)
        bsw_d.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        bark_sw_col.addWidget(bsw_t)
        bark_sw_col.addWidget(bsw_d)
        self._bark_switch = M3Switch(bark_enabled)
        self._bark_switch.toggled.connect(self._on_toggle_bark)
        bark_sw_row.addLayout(bark_sw_col, 1)
        bark_sw_row.addWidget(self._bark_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        bl.addLayout(bark_sw_row)
        bl.addSpacing(4)

        b_lbl = QLabel(t("settings.bark_label"))
        b_lbl.setProperty("role", "muted")
        b_lbl.setStyleSheet("font-size: 12px;")
        self._bark_input = _FocusRevealLineEdit()
        self._bark_input.setPlaceholderText(t("settings.bark_placeholder"))
        self._bark_input.setText(bark_raw_key)
        bl.addWidget(b_lbl)
        bl.addWidget(self._bark_input)

        b_acts = QHBoxLayout()
        save_bark = QPushButton(t("settings.bark_save_btn"))
        save_bark.setProperty("btn", "tonal")
        save_bark.setCursor(Qt.CursorShape.PointingHandCursor)
        save_bark.clicked.connect(self._save_bark)
        test_bark = QPushButton(t("settings.bark_test_btn"))
        test_bark.setProperty("btn", "tonal")
        test_bark.setCursor(Qt.CursorShape.PointingHandCursor)
        test_bark.clicked.connect(self._test_bark)
        b_acts.addWidget(save_bark)
        b_acts.addWidget(test_bark)
        b_acts.addStretch(1)
        bl.addLayout(b_acts)

        bl.addStretch(1)
        lay.addWidget(bark_card, 1)

        # Battery & Env card
        prot_card = QFrame()
        prot_card.setProperty("card", "true")
        pl = QVBoxLayout(prot_card)
        pl.setContentsMargins(18, 16, 18, 16)
        pl.setSpacing(12)

        p_head = QVBoxLayout()
        p_head.setSpacing(2)
        pt = QLabel(t("settings.battery_title"))
        pt.setStyleSheet("font-size: 15px; font-weight: 700;")
        ps = QLabel(t("settings.battery_subtitle"))
        ps.setProperty("role", "muted")
        ps.setStyleSheet("font-size: 12px;")
        ps.setWordWrap(True)
        ps.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        p_head.addWidget(pt)
        p_head.addWidget(ps)
        pl.addLayout(p_head)

        slider_row = QHBoxLayout()
        s_col = QVBoxLayout()
        s_col.setSpacing(2)
        init_batt_txt = t("settings.battery_slider_off") if self._min_battery == 0 else f"{self._min_battery}%"
        self._batt_thresh_lbl = QLabel(t("settings.battery_slider_label", value=init_batt_txt))
        self._batt_thresh_lbl.setStyleSheet("font-size: 13.5px; font-weight: 700;")
        s_desc = QLabel(t("settings.battery_slider_desc"))
        s_desc.setProperty("role", "muted")
        s_desc.setStyleSheet("font-size: 11.5px;")
        s_col.addWidget(self._batt_thresh_lbl)
        s_col.addWidget(s_desc)
        self._batt_slider = QSlider(Qt.Orientation.Horizontal)
        self._batt_slider.setRange(0, 40)
        self._batt_slider.setSingleStep(5)
        self._batt_slider.setPageStep(5)
        self._batt_slider.setValue(self._min_battery)
        self._batt_slider.setFixedWidth(120)
        self._batt_slider.valueChanged.connect(self._on_battery_slider)
        slider_row.addLayout(s_col, 1)
        slider_row.addWidget(self._batt_slider)
        pl.addLayout(slider_row)

        env_row = QHBoxLayout()
        e_col = QVBoxLayout()
        e_col.setSpacing(2)
        et = QLabel(t("settings.env_title"))
        et.setStyleSheet("font-size: 13.5px; font-weight: 700;")
        self._env_status_lbl = QLabel()
        self._env_status_lbl.setProperty("role", "muted")
        self._env_status_lbl.setStyleSheet("font-size: 11.5px;")
        e_ver = QLabel(t("settings.version_label", version=__version__))
        e_ver.setProperty("role", "muted")
        e_ver.setStyleSheet("font-size: 11.5px;")
        e_col.addWidget(et)
        e_col.addWidget(self._env_status_lbl)
        e_col.addWidget(e_ver)
        chk_btn = QPushButton(t("settings.env_check_btn"))
        chk_btn.setProperty("btn", "tonal")
        chk_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        chk_btn.clicked.connect(self._check_env_toast)
        env_row.addLayout(e_col, 1)
        env_row.addWidget(chk_btn)
        pl.addLayout(env_row)

        pl.addStretch(1)
        lay.addWidget(prot_card, 1)
        return page

    # ---------- Theme & Layout ----------
    def apply_palette(self, p: ThemePalette) -> None:
        self._palette = p
        grad = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #39C5BB, stop:1 #006A65)"
        self._side_brand_icon.setStyleSheet(f"background: {grad}; border-radius: 11px;")
        self._side_brand_icon.setPixmap(draw_icon_pixmap("water_drop", "#FFFFFF", 20))
        self._hero_avatar.setStyleSheet(f"background-color: {p.primary}; border-radius: 13px;")
        self._hero_avatar.setPixmap(draw_icon_pixmap("smartphone", p.on_primary, 21))
        self._dim_icon.setPixmap(draw_icon_pixmap("brightness_low", p.primary, 14))
        self._sleep_icon.setPixmap(draw_icon_pixmap("bedtime", p.primary, 14))
        self._bolt_icon.setPixmap(draw_icon_pixmap("bolt", "#F59E0B", 15))
        for card in self._goal_cards.values():
            card.apply_palette(p)
        self._battery_ring.apply_palette(p)
        self._progress_bar.apply_palette(p)
        self._bark_switch.apply_palette(p)
        self._alert_stack.apply_palette(p)
        self._safe_exit_btn.apply_palette(p)
        self._refresh_nav_icons()
        self._sync_temp_style()
        self._sync_run_button()
        self._render_devices_grid()
        self._toast.setStyleSheet(
            f"background-color: {p.on_surface}; color: {p.surface}; "
            "border-radius: 18px; min-height: 36px; max-height: 36px; "
            "padding: 0 20px; font-size: 12.5px; font-weight: 700;"
        )

    def _refresh_nav_icons(self) -> None:
        icon_names = ("home", "smartphone", "terminal", "settings")
        cur = self._pages.currentIndex()
        for idx, btn in enumerate(self._nav_buttons):
            color = self._palette.on_secondary_container if idx == cur else self._palette.on_surface_variant
            btn.setIcon(make_icon(icon_names[idx], color, 18))

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._position_overlays()

    def _position_overlays(self) -> None:
        w = min(430, max(260, self._right_area.width() - 36))
        self._alert_stack.setFixedWidth(w)
        self._alert_stack.adjustSize()
        self._alert_stack.move(self._right_area.width() - w - 18, 62)
        if self._toast.isVisible():
            self._toast.adjustSize()
            self._toast.move((self.width() - self._toast.width()) // 2, self.height() - 56)

    # ---------- Lifecycle ----------
    def on_enter_dashboard(self) -> None:
        self._high_temp_alerted = False
        self._high_temp_dismissed = False
        self._switch_page(0)
        self._sync_hero()
        self._render_devices_grid()
        self._refresh_env_label()
        self._poll_telemetry(fetch_frame=True)
        self._poll_timer.start()

    def on_leave_dashboard(self) -> None:
        self._poll_timer.stop()
        self._preview_timer.stop()

    def cleanup(self) -> None:
        self.on_leave_dashboard()
        self._toast_timer.stop()
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        for worker in (self._tel_worker, self._bark_worker, self._temp_bark_worker):
            if worker is not None and worker.isRunning():
                worker.wait(500)

    @property
    def current_page_index(self) -> int:
        return self._pages.currentIndex()

    # ---------- Navigation & Controls ----------
    def _switch_page(self, index: int) -> None:
        self._pages.setCurrentIndex(index)
        for idx, btn in enumerate(self._nav_buttons):
            btn.setProperty("nav", "active" if idx == index else "true")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._refresh_nav_icons()

        meta = [
            ("topbar.home_title", "topbar.home_desc"),
            ("topbar.devices_title", "topbar.devices_desc"),
            ("topbar.logs_title", "topbar.logs_desc"),
            ("topbar.settings_title", "topbar.settings_desc"),
        ]
        self._page_title.setText(t(meta[index][0]))
        self._page_desc.setText(t(meta[index][1]))

    def _on_back_to_wizard(self) -> None:
        if self._backend.is_running:
            self.show_toast(t("nav.cannot_back_running"))
            return
        self.back_to_wizard_requested.emit()

    def _select_goal(self, mode: str) -> None:
        self._selected_mode = mode
        is_expanded = mode == "all"
        for m, card in self._goal_cards.items():
            card.set_selected(m == mode)
            card.set_expanded(is_expanded)
        show_count = mode in {"events", "chapters"}
        self._count_row.setVisible(show_count)
        if mode == "events":
            self._count_lbl.setText(t("home.goal.count_events_label"))
        elif mode == "chapters":
            self._count_lbl.setText(t("home.goal.count_chapters_label"))
        self._render_progress_stats()

    def _adjust_count(self, delta: int) -> None:
        self._target_count = max(1, self._target_count + delta)
        self._count_val.setText(str(self._target_count))
        self._render_progress_stats()

    def _render_progress_stats(self) -> None:
        while self._stats_row.count():
            item = self._stats_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        total_events = self._completed_events + self._partial_events
        if self._selected_mode == "chapters":
            items = [
                (str(self._completed_chapters), t("home.progress.stat_chapters")),
                (str(total_events), t("home.progress.stat_total_events")),
                (self._story_completion_rate, t("home.progress.stat_completion_rate")),
            ]
        else:
            items = [
                (str(total_events), t("home.progress.stat_total_events")),
                (self._story_completion_rate, t("home.progress.stat_completion_rate")),
            ]
        for num, lbl in items:
            box = QFrame()
            box.setProperty("card", "stat")
            box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            bl = QVBoxLayout(box)
            bl.setContentsMargins(10, 9, 10, 9)
            bl.setSpacing(1)
            n = QLabel(num)
            n.setAlignment(Qt.AlignmentFlag.AlignCenter)
            n.setStyleSheet(f"font-size: 20px; font-weight: 800; color: {self._palette.primary};")
            l_w = QLabel(lbl)
            l_w.setProperty("role", "muted")
            l_w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            l_w.setStyleSheet("font-size: 11px;")
            bl.addWidget(n)
            bl.addWidget(l_w)
            self._stats_row.addWidget(box, 1)

    # ---------- Hero & Telemetry ----------
    def _sync_hero(self) -> None:
        dev = self._backend.active_device()
        if dev is None:
            self._hero_name.setText("--")
            self._hero_serial.setText("")
            self._hero_conn.setText("--")
            return
        self._hero_name.setText(dev.name)
        self._hero_serial.setText(t("app.common.serial_prefix", serial=dev.device_id))
        conn_txt = format_connection(dev.connection)
        self._hero_conn.setText(
            t("home.hero.conn_with_addr", conn=conn_txt, addr=dev.address) if dev.address else conn_txt
        )
        self._hero_dim_lbl.setText(
            t("home.hero.policy_dim", state=t("app.common.on") if dev.dim_screen_on_read else t("app.common.off"))
        )
        self._hero_sleep_lbl.setText(
            t("home.hero.policy_sleep", state=t("app.common.on") if dev.sleep_on_complete else t("app.common.off"))
        )

    def _sync_temp_style(self) -> None:
        if self._is_high_temp:
            self._temp_big.setStyleSheet(f"font-size: 21px; font-weight: 800; color: {self._palette.warn};")
            self._temp_lbl.setText(t("home.hero.temp_high"))
            self._temp_lbl.setStyleSheet(f"font-size: 11px; color: {self._palette.warn}; font-weight: 700;")
            self._temp_icon.setPixmap(draw_icon_pixmap("thermostat", self._palette.warn, 22))
        else:
            self._temp_big.setStyleSheet(f"font-size: 21px; font-weight: 800; color: {self._palette.primary};")
            self._temp_lbl.setText(t("home.hero.temp_normal"))
            self._temp_lbl.setStyleSheet(f"font-size: 11px; color: {self._palette.on_surface_variant};")
            self._temp_icon.setPixmap(draw_icon_pixmap("thermostat", self._palette.primary, 22))

    def _poll_telemetry(self, *, fetch_frame: bool) -> None:
        if self._tel_worker is not None and self._tel_worker.isRunning():
            return
        self._tel_worker = _TelemetryWorker(self._backend, fetch_frame=fetch_frame)
        self._tel_worker.telemetry_ready.connect(self._on_telemetry)
        self._tel_worker.frame_ready.connect(self._on_frame_bytes)
        self._tel_worker.start()

    def _on_telemetry(self, tel: DeviceTelemetry | None) -> None:
        if tel is None:
            return
        if tel.resolved_address:
            dev = self._backend.active_device()
            conn_txt = format_connection(dev.connection if dev else ("wireless" if ":" in tel.resolved_address else "usb"))
            self._hero_conn.setText(t("home.hero.conn_with_addr", conn=conn_txt, addr=tel.resolved_address))
            self._render_devices_grid()
        self._battery_ring.set_percent(tel.battery_percent)
        if tel.is_charging is True:
            self._bolt_icon.show()
            self._charge_lbl.setText(t("home.hero.charging"))
        elif tel.is_charging is False:
            self._bolt_icon.hide()
            self._charge_lbl.setText(t("home.hero.discharging"))
        else:
            self._bolt_icon.hide()
            self._charge_lbl.setText(t("home.hero.battery_unknown"))

        if tel.screen_width and tel.screen_height:
            self._phone_preview.set_device_resolution(tel.screen_width, tel.screen_height)

        if tel.temperature_c is not None:
            temp_str = f"{tel.temperature_c:.1f}°C"
            self._temp_big.setText(temp_str)
            if tel.temperature_c >= HIGH_TEMP_THRESHOLD_C:
                self._is_high_temp = True
                self._sync_temp_style()
                bark_ok = bool(self._backend.get_bark_key())
                if not self._high_temp_alerted and not self._high_temp_dismissed:
                    self._high_temp_alerted = True
                    self._alert_stack.show_high_temp(temp_str, bark_enabled=bark_ok)
                    self._position_overlays()
                    if bark_ok:
                        dev = self._backend.active_device()
                        dev_name = dev.name if dev else t("app.name")
                        self._temp_bark_worker = _HighTempBarkWorker(self._backend, tel.temperature_c, dev_name)
                        self._temp_bark_worker.start()
                elif not self._high_temp_dismissed and self._alert_stack.is_high_temp_visible():
                    # Silently keep the displayed temperature up to date without re-popping or re-pushing Bark.
                    self._alert_stack.update_high_temp_text(temp_str, bark_enabled=bark_ok)
            else:
                self._is_high_temp = False
                self._sync_temp_style()
                if tel.temperature_c <= HIGH_TEMP_THRESHOLD_C - 2.0:
                    self._high_temp_alerted = False

    def _on_frame_bytes(self, png: bytes | None, kind: str) -> None:
        self._phone_preview.set_frame_bytes(png, kind=kind or None)

    def _on_temp_dismissed(self) -> None:
        self._high_temp_dismissed = True
        self._position_overlays()

    def _on_error_dismissed(self) -> None:
        self._set_sidebar_status("running" if self._backend.is_running else "idle")
        self._position_overlays()

    # ---------- Run / Stop & Real Backend Events ----------
    def _toggle_run(self) -> None:
        if self._backend.is_running:
            self._stop_pending = True
            ok, msg = self._backend.request_stop()
            self._run_btn.setEnabled(False)
            self._run_btn.setText(t("home.goal.stopping_btn"))
            self.show_toast(msg)
            return

        self._stop_pending = False
        self._completed_chapters = 0
        self._completed_events = 0
        self._partial_events = 0
        self._story_completion_rate = "--"
        self._current_event_title = ""
        self._current_event_lbl.setText(t("home.progress.current_event_idle"))
        self._current_chapter_chip.hide()
        self._progress_bar.set_indeterminate(True)
        self._render_progress_stats()

        req = RunRequest(
            mode=self._selected_mode,
            count=self._target_count if self._selected_mode != "all" else None,
            min_battery_percent=self._min_battery,
        )
        ok, msg = self._backend.start_run(req)
        if not ok:
            self._progress_bar.set_progress(0.0)
            self.show_toast(msg)
            return
        self._sync_run_button()
        self._set_sidebar_status("running")
        self._last_preview_mtime = 0.0
        self._preview_timer.start()

    def _sync_run_button(self) -> None:
        running = self._backend.is_running
        self._run_btn.setEnabled(True)
        if running:
            self._run_btn.setProperty("btn", "danger")
            self._run_btn.setIcon(make_icon("stop_circle", self._palette.on_error, 18))
            self._run_btn.setText(t("home.goal.stop_btn"))
            self._safe_exit_btn.hide()
            self._set_sidebar_status("running")
        else:
            self._run_btn.setProperty("btn", "primary")
            self._run_btn.setIcon(make_icon("play_arrow", self._palette.on_primary, 18))
            self._run_btn.setText(t("home.goal.start_btn"))
            self._safe_exit_btn.show()
        self._run_btn.style().unpolish(self._run_btn)
        self._run_btn.style().polish(self._run_btn)

    def _set_sidebar_status(self, state: str) -> None:
        if state == "running":
            self._status_dot.setStyleSheet(f"font-size: 11px; color: {self._palette.primary};")
            self._status_text.setText(t("nav.status_running"))
        elif state == "error":
            self._status_dot.setStyleSheet(f"font-size: 11px; color: {self._palette.error};")
            self._status_text.setText(t("nav.status_error"))
        else:
            self._status_dot.setStyleSheet("font-size: 11px; color: #16A34A;")
            self._status_text.setText(t("nav.status_idle"))

    def _on_backend_event_threadsafe(self, ev: RunEvent) -> None:
        self._backend_event_signal.emit(ev)

    def _handle_backend_event(self, ev: RunEvent) -> None:
        if ev.kind == "log":
            self._raw_logs.append(ev.message)
            if self._log_mode == "raw":
                self._log_terminal.appendPlainText(ev.message)
        elif ev.kind == "summary":
            self._summary_logs.append(ev.message)
            if self._log_mode == "summary":
                self._log_terminal.appendPlainText(ev.message)
            self._append_feed(ev.timestamp, ev.message)
        elif ev.kind == "metric":
            self._handle_metric(ev.message, ev.data)
        elif ev.kind == "finished":
            self._preview_timer.stop()
            self._refresh_latest_run_frame("")
            self._stop_pending = False
            self._current_event_title = ""
            self._current_event_lbl.setText(t("home.progress.current_event_idle"))
            self._current_chapter_chip.hide()
            rc = int(ev.data.get("exit_code", 0) or 0)
            self._progress_bar.set_progress(1.0 if rc == 0 else 0.0)
            self._sync_run_button()
            if self._status_text.text() != t("nav.status_error"):
                self._set_sidebar_status("idle")
            self._poll_telemetry(fetch_frame=False)

    def _handle_metric(self, event_name: str, data: dict[str, object]) -> None:
        if event_name == "inventory-complete":
            title = str(data.get("event_title") or "").strip()
            if title:
                self._current_event_title = title
                self._current_event_lbl.setText(t("home.progress.current_event_active", title=title))
            self._current_chapter_chip.hide()
            self._refresh_latest_run_frame("chapter_list")
        elif event_name == "event-identified":
            title = str(data.get("event_title") or "").strip()
            if title:
                self._current_event_title = title
                self._current_event_lbl.setText(t("home.progress.current_event_active", title=title))
            chapter = data.get("chapter")
            ch_title = str(data.get("chapter_title") or "").strip()
            if chapter is not None:
                if ch_title:
                    self._current_chapter_chip.setText(
                        t("home.progress.current_chapter_titled", chapter=chapter, title=ch_title)
                    )
                else:
                    self._current_chapter_chip.setText(t("home.progress.current_chapter_only", chapter=chapter))
                self._current_chapter_chip.show()
        elif event_name in {"target-selected", "continuous-next-chapter"}:
            chapter = data.get("chapter")
            ch_title = str(data.get("chapter_title") or "").strip()
            if chapter is not None:
                if ch_title:
                    self._current_chapter_chip.setText(
                        t("home.progress.current_chapter_titled", chapter=chapter, title=ch_title)
                    )
                else:
                    self._current_chapter_chip.setText(t("home.progress.current_chapter_only", chapter=chapter))
                self._current_chapter_chip.show()
            self._refresh_latest_run_frame("")
        elif event_name == "story-completion-rate":
            rate = str(data.get("rate") or "").strip()
            if rate:
                self._story_completion_rate = rate
                self._render_progress_stats()
        elif event_name in {"chapter-confirmed", "event-confirmed", "run-finished"}:
            self._completed_chapters = int(data.get("completed_chapters", self._completed_chapters) or 0)
            self._completed_events = int(data.get("completed_events", self._completed_events) or 0)
            self._partial_events = int(data.get("partial_events", self._partial_events) or 0)
            self._render_progress_stats()
            self._refresh_latest_run_frame("")
        elif event_name == "return-home-state":
            kind = str(data.get("kind") or "")
            if getattr(self, "_stop_pending", False) and kind in {"event_list", "story_menu", "home"}:
                self._current_event_title = ""
                self._current_event_lbl.setText(t("home.progress.current_event_idle"))
                self._current_chapter_chip.hide()
            self._refresh_latest_run_frame(kind)
        elif event_name == "task-stopped-error":
            reason = str(data.get("error") or t("app.unknown_error"))
            self._set_sidebar_status("error")
            self._alert_stack.show_error(reason, bark_enabled=bool(self._backend.get_bark_key()))
            self._position_overlays()
            self._refresh_latest_run_frame("unknown", force_unknown=True)
        elif event_name in {
            "navigate-state",
            "start-gate-home",
            "start-gate-midway",
            "start-gate-waiting",
            "open-chapter",
            "voice-choice-advanced",
            "reading-progress",
            "read-finished",
            "notice-dialog-seen",
            "reward-dismissed",
        }:
            kind = str(data.get("kind") or ("home" if event_name == "start-gate-home" else ""))
            self._refresh_latest_run_frame(kind)

    def _poll_live_preview(self) -> None:
        if not self._backend.is_running:
            self._preview_timer.stop()
            return
        self._refresh_latest_run_frame("", dedup_mtime=True)

    def _refresh_latest_run_frame(
        self,
        kind_override: str,
        *,
        dedup_mtime: bool = False,
        force_unknown: bool = False,
    ) -> None:
        result = self._backend.read_latest_live_preview()
        if result is None:
            return
        img_bytes, meta_kind, mtime = result
        if dedup_mtime and mtime == self._last_preview_mtime:
            return
        self._last_preview_mtime = mtime
        effective_kind = kind_override or meta_kind
        self._phone_preview.set_frame_bytes(
            img_bytes,
            kind=effective_kind or None,
            force_unknown=force_unknown,
        )

    def _append_feed(self, stamp: str, text: str) -> None:
        self._feed_entries.append((stamp, text))
        self._feed_empty.hide()
        item = QFrame()
        item.setProperty("card", "feed-item")
        item.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        il = QHBoxLayout(item)
        il.setContentsMargins(10, 7, 10, 7)
        il.setSpacing(8)
        ts = QLabel(stamp)
        ts.setStyleSheet(
            f"font-family: 'Sarasa Mono SC', monospace; font-size: 11.5px; font-weight: 700; color: {self._palette.primary};"
        )
        # Allow long file paths without spaces to wrap cleanly without causing horizontal scrolling
        wrapped_text = text.replace("\\", "\\\u200b").replace("/", "/\u200b")
        msg = QLabel(wrapped_text)
        msg.setWordWrap(True)
        msg.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        msg.setStyleSheet("font-size: 12px;")
        il.addWidget(ts, 0, Qt.AlignmentFlag.AlignTop)
        il.addWidget(msg, 1)
        # Insert right before trailing stretch and cap total feed cards to keep UI snappy
        self._feed_auto_scroll = True
        self._feed_lay.insertWidget(max(0, self._feed_lay.count() - 1), item)
        while self._feed_lay.count() - 2 > 80:
            old_item = self._feed_lay.takeAt(1)
            old_w = old_item.widget() if old_item is not None else None
            if old_w is not None:
                old_w.hide()
                old_w.setParent(None)
                old_w.deleteLater()
        self._feed_host.updateGeometry()
        self._feed_lay.activate()
        self._last_feed_item = item
        QTimer.singleShot(0, self._scroll_feed_to_bottom)
        QTimer.singleShot(60, self._scroll_feed_to_bottom)
        QTimer.singleShot(180, self._scroll_feed_to_bottom)

    def _on_feed_range_changed(self, _minimum: int, maximum: int) -> None:
        if self._feed_auto_scroll:
            sb = self._feed_scroll.verticalScrollBar()
            sb.setValue(maximum)
            QTimer.singleShot(0, self._scroll_feed_to_bottom)

    def _scroll_feed_to_bottom(self) -> None:
        if not self._feed_auto_scroll:
            return
        last_item = getattr(self, "_last_feed_item", None)
        if last_item is not None:
            try:
                self._feed_scroll.ensureWidgetVisible(last_item, 0, 8)
            except RuntimeError:
                pass
        sb = self._feed_scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    # ---------- Device Management Page ----------
    def _render_devices_grid(self) -> None:
        while self._dev_grid.count():
            item = self._dev_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        devs = [
            d for d in self._backend.list_devices() if not self._backend.is_device_occupied_by_other(d.device_id)
        ]
        active = self._backend.active_device()
        for idx, dev in enumerate(devs):
            is_act = active is not None and active.name == dev.name
            card = _DeviceManageCard(dev, is_act, self._palette)
            card.edit_clicked.connect(self._on_edit_device)
            card.field_toggled.connect(self._on_toggle_dev_field)
            self._dev_grid.addWidget(card, idx // 2, idx % 2)

    def _open_register_device(self) -> None:
        prev_active = self._backend.registry.active
        dlg = RegisterDeviceDialog(self._backend, self._palette, self)
        if dlg.exec():
            if prev_active and any(d.name == prev_active for d in self._backend.list_devices()):
                self._backend.registry.active = prev_active
                self._backend.registry.save(self._backend.layout.work)
            self._sync_hero()
            self._render_devices_grid()
            if dlg.registered_device:
                self.show_toast(t("dialog.register.saved_toast", name=dlg.registered_device.name))

    def _on_edit_device(self, name: str) -> None:
        dev = next((d for d in self._backend.list_devices() if d.name == name), None)
        if dev is None:
            return
        dlg = EditDeviceDialog(self._backend, dev, self._palette, self)
        if dlg.exec():
            self._sync_hero()
            self._render_devices_grid()

    def _on_toggle_dev_field(self, name: str, field: str, val: bool) -> None:
        if field == "dim":
            self._backend.update_device(name, dim_screen_on_read=val)
        elif field == "sleep":
            self._backend.update_device(name, sleep_on_complete=val)
        self._sync_hero()

    # ---------- Logs & Settings ----------
    def _set_log_mode(self, mode: str) -> None:
        self._log_mode = mode
        self._log_tab_raw.setProperty("seg", "active" if mode == "raw" else "normal")
        self._log_tab_sum.setProperty("seg", "active" if mode == "summary" else "normal")
        for btn in (self._log_tab_raw, self._log_tab_sum):
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        lines = list(self._raw_logs if mode == "raw" else self._summary_logs)
        self._log_terminal.setPlainText("\n".join(lines))

    def _copy_logs(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._log_terminal.toPlainText())
        self.show_toast(t("logs.copied_toast"))

    def _clear_logs(self) -> None:
        self._raw_logs.clear()
        self._summary_logs.clear()
        self._log_terminal.setPlainText(t("logs.cleared_placeholder"))

    def _on_toggle_bark(self, checked: bool) -> None:
        key = self._bark_input.text().strip()
        if checked and not key:
            self._bark_switch.blockSignals(True)
            self._bark_switch.setChecked(False)
            self._bark_switch.blockSignals(False)
            self.show_toast(t("settings.bark_empty_warn"))
            return
        self._backend.set_bark_config(enabled=checked, bark_key=key)
        self.show_toast(t("settings.bark_enabled_toast") if checked else t("settings.bark_disabled_toast"))

    def _save_bark(self) -> None:
        key = self._bark_input.text().strip()
        enabled = bool(key) and self._bark_switch.isChecked()
        if key and not self._bark_switch.isChecked():
            # If user just entered a fresh key while switch was off because key was empty, enable it
            enabled = True
            self._bark_switch.blockSignals(True)
            self._bark_switch.setChecked(True)
            self._bark_switch.blockSignals(False)
        elif not key:
            self._bark_switch.blockSignals(True)
            self._bark_switch.setChecked(False)
            self._bark_switch.blockSignals(False)
        self._backend.set_bark_config(enabled=enabled, bark_key=key)
        self.show_toast(t("settings.bark_saved_toast") if key else t("settings.bark_cleared_toast"))

    def _test_bark(self) -> None:
        if not self._backend.get_bark_key():
            self.show_toast(t("settings.bark_empty_warn"))
            return
        self._bark_worker = _BarkTestWorker(self._backend)
        self._bark_worker.done.connect(
            lambda ok, msg: self.show_toast(
                t("settings.bark_test_ok") if ok else t("settings.bark_test_fail", error=msg)
            )
        )
        self._bark_worker.start()

    def _on_battery_slider(self, val: int) -> None:
        self._min_battery = self._backend.set_min_battery_percent(val)
        txt = t("settings.battery_slider_off") if self._min_battery == 0 else f"{self._min_battery}%"
        self._batt_thresh_lbl.setText(t("settings.battery_slider_label", value=txt))

    def _refresh_env_label(self) -> None:
        env = self._backend.get_environment_status()
        if env.adb_ready and env.ocr_model_ready:
            self._env_status_lbl.setText(t("settings.env_desc_ok"))
        else:
            self._env_status_lbl.setText(t("settings.env_desc_missing"))

    def _check_env_toast(self) -> None:
        env = self._backend.get_environment_status()
        self._refresh_env_label()
        self.show_toast(
            t("settings.env_check_ok_toast") if (env.adb_ready and env.ocr_model_ready) else t("settings.env_check_warn_toast")
        )

    # ---------- Safe Exit ----------
    def _open_safe_exit(self) -> None:
        restored_ms = self._backend.get_active_original_timeout_ms()
        dlg = SafeExitDialog(self._backend, self)
        if dlg.exec():
            self.safe_exit_completed.emit(
                {
                    "mode": self._selected_mode,
                    "completed_chapters": self._completed_chapters,
                    "completed_events": self._completed_events,
                    "partial_events": self._partial_events,
                    "story_completion_rate": self._story_completion_rate,
                    "restored_timeout_ms": restored_ms,
                }
            )

    # ---------- Toast ----------
    def show_toast(self, message: str) -> None:
        self._toast.setText(message)
        self._toast.adjustSize()
        end_x = (self.width() - self._toast.width()) // 2
        end_y = self.height() - 56
        self._toast.move(end_x, end_y + 12)
        self._toast_opacity.setOpacity(0.0)
        self._toast.show()
        self._toast.raise_()

        self._toast_fade_anim = QPropertyAnimation(self._toast_opacity, b"opacity", self)
        self._toast_fade_anim.setDuration(200)
        self._toast_fade_anim.setStartValue(0.0)
        self._toast_fade_anim.setEndValue(1.0)
        self._toast_fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._toast_fade_anim.start()

        self._toast_slide_anim = QPropertyAnimation(self._toast, b"pos", self)
        self._toast_slide_anim.setDuration(200)
        self._toast_slide_anim.setStartValue(QPoint(end_x, end_y + 12))
        self._toast_slide_anim.setEndValue(QPoint(end_x, end_y))
        self._toast_slide_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._toast_slide_anim.start()

        self._toast_timer.start(2600)

    def _hide_toast(self) -> None:
        if not self._toast.isVisible():
            return
        cur = self._toast.pos()
        self._toast_fade_anim = QPropertyAnimation(self._toast_opacity, b"opacity", self)
        self._toast_fade_anim.setDuration(180)
        self._toast_fade_anim.setStartValue(self._toast_opacity.opacity())
        self._toast_fade_anim.setEndValue(0.0)
        self._toast_fade_anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._toast_fade_anim.finished.connect(self._toast.hide)
        self._toast_fade_anim.start()

        self._toast_slide_anim = QPropertyAnimation(self._toast, b"pos", self)
        self._toast_slide_anim.setDuration(180)
        self._toast_slide_anim.setStartValue(cur)
        self._toast_slide_anim.setEndValue(QPoint(cur.x(), cur.y() + 10))
        self._toast_slide_anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._toast_slide_anim.start()
