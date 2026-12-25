"""3-step Material You startup wizard (Welcome -> Env Check -> Device Setup)."""

from __future__ import annotations

import platform

from PySide6.QtCore import QPointF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QRadialGradient
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from shizuku_wizard.backend import AppBackend, EnvironmentStatus, OnlineScanResult, SavedDevice
from shizuku_wizard.gui.dialogs import (
    EditDeviceDialog,
    LanguageDialog,
    RegisterDeviceDialog,
    format_brightness,
    format_connection,
    format_timeout,
)
from shizuku_wizard.gui.icons import draw_icon_pixmap, make_icon
from shizuku_wizard.gui.theme import LIGHT_PALETTE, ThemePalette
from shizuku_wizard.gui.widgets.m3_controls import (
    DraggableTitleBar,
    StatusIconWidget,
    WindowControlsWidget,
)
from shizuku_wizard.i18n import current_language_name, t


class _EnvCheckWorker(QThread):
    done = Signal(object)  # EnvironmentStatus

    def __init__(self, backend: AppBackend) -> None:
        super().__init__()
        self._backend = backend

    def run(self) -> None:
        self.msleep(220)
        self.done.emit(self._backend.get_environment_status())


class _RepairWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, backend: AppBackend) -> None:
        super().__init__()
        self._backend = backend

    def run(self) -> None:
        ok, msg = self._backend.provision_missing_tools()
        self.done.emit(ok, msg)


class _EnterMainWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, backend: AppBackend) -> None:
        super().__init__()
        self._backend = backend

    def run(self) -> None:
        ok, msg = self._backend.verify_active_device_connected()
        if not ok:
            self.done.emit(False, msg)
            return
        try:
            self._backend.activate_display_timeout()
        except Exception:  # noqa: BLE001
            pass
        self.done.emit(True, "")


class _ScanDevicesWorker(QThread):
    done = Signal(object)

    def __init__(self, backend: AppBackend) -> None:
        super().__init__()
        self._backend = backend

    def run(self) -> None:
        result = self._backend.scan_online_devices()
        self.done.emit(result)


class _DevicePickCard(QFrame):
    clicked = Signal(str)
    edit_clicked = Signal(str)

    def __init__(
        self,
        dev: SavedDevice,
        selected: bool,
        parent: QWidget | None = None,
        *,
        locked: bool = False,
    ) -> None:
        super().__init__(parent)
        self._name = dev.name
        self._locked = locked
        self.setProperty("card", "dev-pick-selected" if selected else "dev-pick")
        self.setCursor(Qt.CursorShape.ArrowCursor if locked else Qt.CursorShape.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(4)

        head = QHBoxLayout()
        head.setSpacing(8)
        title_wrap = QWidget()
        title_wrap.setStyleSheet("background: transparent;")
        title_row = QHBoxLayout(title_wrap)
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        name_lbl = QLabel(f"{dev.name} ✓" if selected else dev.name)
        name_lbl.setStyleSheet("font-size: 14.5px; font-weight: 700;")
        sn_lbl = QLabel(t("app.common.serial_prefix", serial=dev.device_id))
        sn_lbl.setProperty("pill", "serial")
        sn_lbl.setStyleSheet("padding-bottom: 1px;")
        title_row.addWidget(name_lbl, 0, Qt.AlignmentFlag.AlignBottom)
        title_row.addWidget(sn_lbl, 0, Qt.AlignmentFlag.AlignBottom)

        edit_btn = QPushButton(t("app.common.edit"))
        edit_btn.setProperty("btn", "icon" if selected else "tonal")
        if selected:
            edit_btn.setStyleSheet(
                "background-color: rgba(255, 255, 255, 0.90); color: #004D49; "
                "border: 1px solid rgba(0, 106, 101, 0.28); "
                "min-height: 28px; max-height: 28px; border-radius: 14px; padding: 0 13px; "
                "font-size: 12px; font-weight: 700;"
            )
        else:
            edit_btn.setStyleSheet(
                "min-height: 28px; max-height: 28px; border-radius: 14px; padding: 0 13px; font-size: 12px;"
            )
        edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        edit_btn.clicked.connect(lambda: self.edit_clicked.emit(self._name))

        head.addWidget(title_wrap, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        head.addWidget(edit_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(head)

        meta = QLabel(
            "\n".join(
                [
                    t("wizard.step3.card_conn", conn=format_connection(dev.connection)),
                    t(
                        "wizard.step3.card_baseline",
                        timeout=format_timeout(dev.default_timeout_ms),
                        brightness=format_brightness(dev.default_brightness, dev.default_brightness_mode),
                    ),
                    t(
                        "wizard.step3.card_policy",
                        dim=t("app.common.enabled") if dev.dim_screen_on_read else t("app.common.disabled"),
                        sleep=t("app.common.enabled") if dev.sleep_on_complete else t("app.common.disabled"),
                    ),
                ]
            )
        )
        meta.setProperty("role", "muted")
        meta.setStyleSheet("font-size: 12px;")
        lay.addWidget(meta)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if not self._locked:
            self.clicked.emit(self._name)
        super().mousePressEvent(event)


class WizardView(QWidget):
    """3-step startup wizard shell."""

    enter_main_requested = Signal()
    locale_changed = Signal(str)

    def __init__(self, backend: AppBackend, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._palette = LIGHT_PALETTE
        self._env_worker: _EnvCheckWorker | None = None
        self._repair_worker: _RepairWorker | None = None
        self._scan_worker: _ScanDevicesWorker | None = None
        self._enter_worker: _EnterMainWorker | None = None
        self._last_scan: OnlineScanResult | None = None
        self.had_multiple_online_devices: bool = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Topbar: symmetric 3-column draggable bar so the 3 step pills stay dead-center
        topbar = DraggableTitleBar()
        topbar.setObjectName("WizardTopBar")
        topbar.setFixedHeight(56)
        tb = QGridLayout(topbar)
        tb.setContentsMargins(20, 0, 14, 0)
        tb.setColumnStretch(0, 1)
        tb.setColumnStretch(1, 0)
        tb.setColumnStretch(2, 1)

        brand_wrap = QWidget()
        brand_row = QHBoxLayout(brand_wrap)
        brand_row.setContentsMargins(0, 0, 0, 0)
        brand_row.setSpacing(10)
        self._brand_icon = QLabel()
        self._brand_icon.setFixedSize(34, 34)
        self._brand_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand_txt = QLabel(t("app.name"))
        brand_txt.setStyleSheet("font-size: 16px; font-weight: 700;")
        brand_row.addWidget(self._brand_icon)
        brand_row.addWidget(brand_txt)
        brand_row.addStretch(1)
        tb.addWidget(brand_wrap, 0, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        pills_wrap = QWidget()
        pills_row = QHBoxLayout(pills_wrap)
        pills_row.setContentsMargins(0, 0, 0, 0)
        pills_row.setSpacing(8)
        self._step_pills: list[QLabel] = []
        for key in ("wizard.topbar.step1", "wizard.topbar.step2", "wizard.topbar.step3"):
            pill = QLabel(t(key))
            pill.setProperty("pill", "step")
            pill.setFixedHeight(28)
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._step_pills.append(pill)
            pills_row.addWidget(pill, 0, Qt.AlignmentFlag.AlignVCenter)
        tb.addWidget(pills_wrap, 0, 1, Qt.AlignmentFlag.AlignCenter)

        right_wrap = QWidget()
        right_row = QHBoxLayout(right_wrap)
        right_row.setContentsMargins(0, 0, 0, 0)
        right_row.setSpacing(10)
        right_row.addStretch(1)

        self._lang_btn = QPushButton(current_language_name())
        self._lang_btn.setProperty("btn", "tonal")
        self._lang_btn.setStyleSheet(
            "min-height: 30px; max-height: 30px; border-radius: 15px; padding: 0 13px; font-size: 12px;"
        )
        self._lang_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._lang_btn.clicked.connect(self._open_language_dialog)
        right_row.addWidget(self._lang_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        div = QFrame()
        div.setFixedSize(1, 18)
        div.setStyleSheet("background-color: rgba(111, 121, 120, 0.25);")
        right_row.addWidget(div, 0, Qt.AlignmentFlag.AlignVCenter)

        self._win_controls = WindowControlsWidget(right_wrap)
        right_row.addWidget(self._win_controls, 0, Qt.AlignmentFlag.AlignVCenter)
        tb.addWidget(right_wrap, 0, 2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        root.addWidget(topbar)

        # Center card container
        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(32, 16, 32, 24)
        body_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._card = QFrame()
        self._card.setProperty("card", "wizard")
        self._card.setFixedWidth(680)
        self._card.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)
        shadow = QGraphicsDropShadowEffect(self._card)
        shadow.setBlurRadius(36)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 40, 38, 30))
        self._card.setGraphicsEffect(shadow)
        card_lay = QVBoxLayout(self._card)
        card_lay.setContentsMargins(40, 34, 40, 34)

        self._stack = QStackedWidget()
        self._stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._stack.addWidget(self._build_step1())
        self._stack.addWidget(self._build_step2())
        self._stack.addWidget(self._build_step3())
        card_lay.addWidget(self._stack)

        body_lay.addWidget(self._card, 0, Qt.AlignmentFlag.AlignCenter)
        root.addWidget(body, 1)

        self.apply_palette(LIGHT_PALETTE)
        self.go_step(0)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self._palette.surface))
        w, h = float(self.width()), float(self.height())
        # Soft radial Miku-teal ambient glow matching the prototype
        g1 = QRadialGradient(QPointF(w * 0.16, h * 0.15), max(w, h) * 0.55)
        g1.setColorAt(0.0, QColor(57, 197, 187, 46 if self._palette.mode == "light" else 34))
        g1.setColorAt(1.0, QColor(57, 197, 187, 0))
        p.fillRect(self.rect(), g1)

        g2 = QRadialGradient(QPointF(w * 0.86, h * 0.85), max(w, h) * 0.55)
        g2.setColorAt(0.0, QColor(0, 106, 101, 34 if self._palette.mode == "light" else 30))
        g2.setColorAt(1.0, QColor(0, 106, 101, 0))
        p.fillRect(self.rect(), g2)
        p.end()

    def apply_palette(self, p: ThemePalette) -> None:
        self._palette = p
        grad = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #39C5BB, stop:1 #006A65)"
        self._brand_icon.setStyleSheet(f"background: {grad}; border-radius: 11px;")
        self._brand_icon.setPixmap(draw_icon_pixmap("water_drop", "#FFFFFF", 20))
        self._lang_btn.setIcon(make_icon("language", p.on_secondary_container, 16))
        self._welcome_logo.setStyleSheet(f"background: {grad}; border-radius: 22px;")
        self._welcome_logo.setPixmap(draw_icon_pixmap("water_drop", "#FFFFFF", 40))
        for icon in (self._py_icon, self._adb_icon, self._ocr_icon, self._enter_spinner):
            icon.apply_palette(p)
        self.update()

    def _build_step1(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(14)
        lay.setContentsMargins(16, 18, 16, 18)

        self._welcome_logo = QLabel()
        self._welcome_logo.setFixedSize(74, 74)
        self._welcome_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._welcome_logo, 0, Qt.AlignmentFlag.AlignCenter)

        title = QLabel(t("wizard.step1.title"))
        title.setStyleSheet("font-size: 26px; font-weight: 700;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(title)

        desc = QLabel(t("wizard.step1.desc"))
        desc.setProperty("role", "muted")
        desc.setStyleSheet("font-size: 13.5px;")
        desc.setWordWrap(True)
        desc.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(desc)
        lay.addSpacing(12)

        btn = QPushButton(t("wizard.step1.next_btn"))
        btn.setProperty("btn", "primary")
        btn.setMinimumWidth(240)
        btn.setFixedHeight(46)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda: self.go_step(1))
        lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignCenter)
        return w

    def _build_step2(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        self._env_title = QLabel(t("wizard.step2.title_checking"))
        self._env_title.setStyleSheet("font-size: 21px; font-weight: 700;")
        lay.addWidget(self._env_title)

        sub = QLabel(t("wizard.step2.subtitle"))
        sub.setProperty("role", "muted")
        sub.setStyleSheet("font-size: 13px;")
        lay.addWidget(sub)
        lay.addSpacing(4)

        self._py_icon = StatusIconWidget("ok")
        lay.addWidget(
            self._make_env_row(
                t("wizard.step2.item_python_title"),
                t("wizard.step2.item_python_desc", version=platform.python_version()),
                self._py_icon,
            )
        )

        self._adb_icon = StatusIconWidget("loading")
        lay.addWidget(self._make_env_row(t("wizard.step2.item_adb_title"), t("wizard.step2.item_adb_desc"), self._adb_icon))

        self._ocr_icon = StatusIconWidget("loading")
        lay.addWidget(self._make_env_row(t("wizard.step2.item_ocr_title"), t("wizard.step2.item_ocr_desc"), self._ocr_icon))

        # Repair alert box
        self._repair_box = QWidget()
        rl = QVBoxLayout(self._repair_box)
        rl.setContentsMargins(0, 4, 0, 0)
        rl.setSpacing(8)
        self._repair_card = QFrame()
        self._repair_card.setProperty("card", "alert-warn")
        self._repair_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        rcl = QVBoxLayout(self._repair_card)
        rcl.setContentsMargins(14, 12, 14, 12)
        self._repair_alert = QLabel(t("wizard.step2.missing_alert"))
        self._repair_alert.setWordWrap(True)
        self._repair_alert.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._repair_alert.setStyleSheet(f"color: {self._palette.warn}; font-size: 12.5px;")
        rcl.addWidget(self._repair_alert)
        rl.addWidget(self._repair_card)

        self._repair_btn = QPushButton(t("wizard.step2.repair_btn"))
        self._repair_btn.setProperty("btn", "tonal")
        self._repair_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._repair_btn.clicked.connect(self._run_repair)
        rl.addWidget(self._repair_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self._repair_box.hide()
        lay.addWidget(self._repair_box)

        lay.addSpacing(8)
        acts = QHBoxLayout()
        back_btn = QPushButton(t("wizard.step2.back_btn"))
        back_btn.setProperty("btn", "text")
        back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        back_btn.clicked.connect(lambda: self.go_step(0))
        self._env_next_btn = QPushButton(t("wizard.step2.next_btn"))
        self._env_next_btn.setProperty("btn", "primary")
        self._env_next_btn.setEnabled(False)
        self._env_next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._env_next_btn.clicked.connect(lambda: self.go_step(2))
        acts.addWidget(back_btn)
        acts.addStretch(1)
        acts.addWidget(self._env_next_btn)
        lay.addLayout(acts)
        return w

    def _make_env_row(self, title: str, desc: str, icon: StatusIconWidget) -> QFrame:
        row = QFrame()
        row.setProperty("card", "check-row")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(14, 11, 14, 11)
        col = QVBoxLayout()
        col.setSpacing(2)
        tl = QLabel(title)
        tl.setStyleSheet("font-size: 13.5px; font-weight: 700;")
        dl = QLabel(desc)
        dl.setProperty("role", "muted")
        dl.setWordWrap(True)
        dl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        dl.setStyleSheet("font-size: 12px;")
        col.addWidget(tl)
        col.addWidget(dl)
        lay.addLayout(col, 1)
        lay.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _build_step3(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(12)

        header = QVBoxLayout()
        header.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        title = QLabel(t("wizard.step3.title"))
        title.setStyleSheet("font-size: 21px; font-weight: 700;")
        top.addWidget(title, 1, Qt.AlignmentFlag.AlignVCenter)

        refresh_btn = QPushButton(t("wizard.step3.refresh_btn"))
        refresh_btn.setProperty("btn", "tonal")
        refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_btn.clicked.connect(self.refresh_devices)
        self._refresh_dev_btn = refresh_btn
        top.addWidget(refresh_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        reg_btn = QPushButton(t("wizard.step3.register_btn"))
        reg_btn.setProperty("btn", "tonal")
        reg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reg_btn.clicked.connect(self._open_register)
        top.addWidget(reg_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addLayout(top)

        sub = QLabel(t("wizard.step3.subtitle"))
        sub.setProperty("role", "muted")
        sub.setWordWrap(True)
        sub.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        sub.setStyleSheet("font-size: 12.5px;")
        header.addWidget(sub)
        lay.addLayout(header)

        self._scan_info_box = QFrame()
        self._scan_info_box.setObjectName("scanInfoBox")
        self._scan_info_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._scan_info_box.setStyleSheet(
            "#scanInfoBox { background-color: #D7F5F2; border: 1px solid #9BD9D3; border-radius: 14px; }"
        )
        sil = QHBoxLayout(self._scan_info_box)
        sil.setContentsMargins(14, 12, 14, 12)
        sil.setSpacing(10)
        self._scan_spinner = StatusIconWidget("loading")
        self._scan_spinner.hide()
        self._scan_info_lbl = QLabel()
        self._scan_info_lbl.setWordWrap(True)
        self._scan_info_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._scan_info_lbl.setStyleSheet(
            "background: transparent; border: none; color: #004D49; font-size: 12.5px; font-weight: 600;"
        )
        sil.addWidget(self._scan_spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        sil.addWidget(self._scan_info_lbl, 1)
        self._scan_info_box.hide()
        lay.addWidget(self._scan_info_box)

        self._dev_grid_host = QWidget()
        self._dev_grid = QGridLayout(self._dev_grid_host)
        self._dev_grid.setContentsMargins(0, 4, 0, 4)
        self._dev_grid.setSpacing(12)
        lay.addWidget(self._dev_grid_host)

        self._conn_err_box = QFrame()
        self._conn_err_box.setObjectName("connErrBox")
        self._conn_err_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._conn_err_box.setStyleSheet(
            "#connErrBox { background-color: #FFDAD6; border: 1px solid #F2B8B5; border-radius: 14px; }"
        )
        cel = QVBoxLayout(self._conn_err_box)
        cel.setContentsMargins(14, 12, 14, 12)
        self._conn_err_lbl = QLabel()
        self._conn_err_lbl.setWordWrap(True)
        self._conn_err_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._conn_err_lbl.setStyleSheet(
            "background: transparent; border: none; color: #690005; font-size: 12.5px; font-weight: 600;"
        )
        cel.addWidget(self._conn_err_lbl)
        self._conn_err_box.hide()
        lay.addWidget(self._conn_err_box)

        acts = QHBoxLayout()
        self._step3_back_btn = QPushButton(t("wizard.step3.back_btn"))
        self._step3_back_btn.setProperty("btn", "text")
        self._step3_back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._step3_back_btn.clicked.connect(lambda: self.go_step(1))
        self._enter_spinner = StatusIconWidget("loading")
        self._enter_spinner.hide()
        self._enter_btn = QPushButton(t("wizard.step3.enter_btn"))
        self._enter_btn.setProperty("btn", "primary")
        self._enter_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._enter_btn.clicked.connect(self._on_enter_main)
        acts.addWidget(self._step3_back_btn)
        acts.addStretch(1)
        acts.addWidget(self._enter_spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        acts.addSpacing(8)
        acts.addWidget(self._enter_btn)
        lay.addLayout(acts)
        return w

    def _relayout_card(self) -> None:
        for w in (
            self._repair_alert,
            self._repair_card,
            self._repair_box,
            self._scan_info_lbl,
            self._scan_info_box,
            self._conn_err_lbl,
            self._conn_err_box,
        ):
            w.updateGeometry()
        cur = self._stack.currentWidget()
        if cur is not None and cur.layout() is not None:
            cur.layout().activate()
            cur.updateGeometry()
        self._stack.updateGeometry()
        if self._card.layout() is not None:
            self._card.layout().activate()
        self._card.adjustSize()
        QTimer.singleShot(0, self._card.adjustSize)

    def go_step(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        for i in range(self._stack.count()):
            page = self._stack.widget(i)
            if page is not None:
                policy = QSizePolicy.Policy.Preferred if i == index else QSizePolicy.Policy.Ignored
                page.setSizePolicy(QSizePolicy.Policy.Expanding, policy)
        self._relayout_card()
        for i, pill in enumerate(self._step_pills):
            state = "step-done" if i < index else ("step-active" if i == index else "step")
            pill.setProperty("pill", state)
            pill.style().unpolish(pill)
            pill.style().polish(pill)
        if index == 1:
            self._start_env_check()
        elif index == 2:
            self.refresh_devices()

    def _start_env_check(self) -> None:
        self._env_title.setText(t("wizard.step2.title_checking"))
        self._repair_box.hide()
        self._env_next_btn.setEnabled(False)
        self._py_icon.set_state("loading")
        self._adb_icon.set_state("loading")
        self._ocr_icon.set_state("loading")
        self._env_worker = _EnvCheckWorker(self._backend)
        self._env_worker.done.connect(self._on_env_checked)
        self._env_worker.start()

    def _on_env_checked(self, env: EnvironmentStatus) -> None:
        self._py_icon.set_state("ok")
        self._adb_icon.set_state("ok" if env.adb_ready else "error")
        self._ocr_icon.set_state("ok" if env.ocr_model_ready else "error")

        if env.adb_ready and env.ocr_model_ready:
            self._env_title.setText(t("wizard.step2.title_ok"))
            self._repair_box.hide()
            self._env_next_btn.setEnabled(True)
        else:
            self._env_title.setText(t("wizard.step2.title_checking"))
            self._repair_alert.setText(t("wizard.step2.missing_alert"))
            self._repair_box.show()
            self._env_next_btn.setEnabled(False)
        self._relayout_card()

    def _run_repair(self) -> None:
        self._env_title.setText(t("wizard.step2.title_repairing"))
        self._repair_btn.setEnabled(False)
        self._adb_icon.set_state("loading")
        self._ocr_icon.set_state("loading")
        self._repair_worker = _RepairWorker(self._backend)
        self._repair_worker.done.connect(self._on_repair_done)
        self._repair_worker.start()

    def _on_repair_done(self, ok: bool, msg: str) -> None:
        self._repair_btn.setEnabled(True)
        if ok:
            self._start_env_check()
        else:
            self._env_title.setText(t("wizard.step2.title_failed"))
            env = self._backend.get_environment_status()
            self._adb_icon.set_state("ok" if env.adb_ready else "error")
            self._ocr_icon.set_state("ok" if env.ocr_model_ready else "error")
            self._repair_alert.setText(t("wizard.step2.repair_failed_alert", error=msg))
            self._repair_box.show()
            self._relayout_card()

    def refresh_devices(self) -> None:
        if self._scan_worker is not None and self._scan_worker.isRunning():
            return
        self._clear_dev_grid()
        self._conn_err_box.hide()
        self._scan_info_lbl.setText(t("wizard.step3.scanning_hint"))
        self._scan_spinner.set_state("loading")
        self._scan_spinner.show()
        self._scan_info_box.show()
        self._enter_btn.setEnabled(False)
        self._refresh_dev_btn.setEnabled(False)
        self._scan_worker = _ScanDevicesWorker(self._backend)
        self._scan_worker.done.connect(self._on_devices_scanned)
        self._scan_worker.start()

    def _clear_dev_grid(self) -> None:
        while self._dev_grid.count():
            item = self._dev_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _on_devices_scanned(self, result: OnlineScanResult) -> None:
        self._last_scan = result
        self._scan_spinner.hide()
        self._refresh_dev_btn.setEnabled(True)
        self._render_scanned_devices(result)

    def _render_scanned_devices(self, result: OnlineScanResult) -> None:
        self._clear_dev_grid()
        self._conn_err_box.hide()
        self._scan_info_box.hide()
        self.had_multiple_online_devices = len(result.available_registered) >= 2

        if result.total_online_count == 0:
            self._conn_err_lbl.setText(t("wizard.step3.no_online_device"))
            self._conn_err_box.show()
            self._enter_btn.setEnabled(False)
            self._relayout_card()
            return

        avail = result.available_registered
        if not avail:
            if result.unregistered_online:
                self._scan_info_lbl.setText(
                    t("wizard.step3.unregistered_only", count=len(result.unregistered_online))
                )
                self._scan_info_box.show()
            else:
                self._conn_err_lbl.setText(t("wizard.step3.all_occupied"))
                self._conn_err_box.show()
            self._enter_btn.setEnabled(False)
            self._relayout_card()
            return

        if len(avail) == 1:
            only = avail[0]
            self._backend.set_session_active_device(only.name)
            self._scan_info_lbl.setText(t("wizard.step3.single_locked_hint"))
            self._scan_info_box.show()
            card = _DevicePickCard(only, True, locked=True)
            card.edit_clicked.connect(self._edit_device)
            self._dev_grid.addWidget(card, 0, 0, 1, 2)
            self._enter_btn.setEnabled(True)
            self._relayout_card()
            return

        # Multiple connected & unoccupied registered devices: show ONLY them and let user pick
        active = self._backend.active_device()
        avail_names = {d.name for d in avail}
        if active is None or active.name not in avail_names:
            self._backend.set_session_active_device(avail[0].name)
            active = avail[0]

        self._scan_info_lbl.setText(t("wizard.step3.multi_select_hint", count=len(avail)))
        self._scan_info_box.show()
        for idx, dev in enumerate(avail):
            is_sel = active is not None and active.name == dev.name
            card = _DevicePickCard(dev, is_sel, locked=False)
            card.clicked.connect(self._select_device)
            card.edit_clicked.connect(self._edit_device)
            self._dev_grid.addWidget(card, idx // 2, idx % 2)
        self._enter_btn.setEnabled(True)
        self._relayout_card()

    def _select_device(self, name: str) -> None:
        self._conn_err_box.hide()
        target = next((d for d in self._backend.list_devices() if d.name == name), None)
        if target is None or self._backend.is_device_occupied_by_other(target.device_id):
            return
        self._backend.set_session_active_device(name)
        if self._last_scan is not None:
            self._render_scanned_devices(self._last_scan)
        else:
            self.refresh_devices()

    def cleanup(self) -> None:
        for worker in (self._env_worker, self._repair_worker, self._scan_worker, self._enter_worker):
            if worker is not None and worker.isRunning():
                worker.wait(500)

    def _open_register(self) -> None:
        dlg = RegisterDeviceDialog(self._backend, self._palette, self)
        if dlg.exec():
            self.refresh_devices()

    def _edit_device(self, name: str) -> None:
        dev = next((d for d in self._backend.list_devices() if d.name == name), None)
        if dev is None:
            return
        dlg = EditDeviceDialog(self._backend, dev, self._palette, self)
        if dlg.exec():
            self.refresh_devices()

    def _on_enter_main(self) -> None:
        if self._enter_worker is not None and self._enter_worker.isRunning():
            return
        self._conn_err_box.hide()
        self._enter_btn.setEnabled(False)
        self._step3_back_btn.setEnabled(False)
        self._enter_spinner.set_state("loading")
        self._enter_spinner.show()
        self._enter_worker = _EnterMainWorker(self._backend)
        self._enter_worker.done.connect(self._on_enter_main_ready)
        self._enter_worker.start()

    @property
    def current_step(self) -> int:
        return self._stack.currentIndex()

    def _open_language_dialog(self) -> None:
        dlg = LanguageDialog(self)
        if dlg.exec():
            self.locale_changed.emit(dlg.selected_locale)

    def _on_enter_main_ready(self, ok: bool, error_msg: str) -> None:
        self._enter_spinner.hide()
        self._enter_btn.setEnabled(True)
        self._step3_back_btn.setEnabled(True)
        if not ok:
            self._conn_err_lbl.setText(error_msg)
            self._conn_err_box.show()
            self._relayout_card()
            return
        self._conn_err_box.hide()
        self.enter_main_requested.emit()
