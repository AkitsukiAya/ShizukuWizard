"""Native Material You dialogs: Register Device, Edit Device, Safe Exit."""

from __future__ import annotations

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from shizuku_wizard.backend import AppBackend, ProbedDevice, SavedDevice
from shizuku_wizard.gui.theme import LIGHT_PALETTE, ThemePalette
from shizuku_wizard.gui.widgets.m3_controls import M3Switch
from shizuku_wizard.i18n import available_locales, get_i18n, t


def format_timeout(ms: int | None) -> str:
    if not ms or ms <= 0:
        return t("format.timeout_unknown")
    sec = max(1, round(ms / 1000))
    if sec >= 60 and sec % 60 == 0:
        return t("format.timeout_minutes", min=sec // 60)
    return t("format.timeout_seconds", sec=sec)


def format_brightness(val: int | None, mode: int | None) -> str:
    if val is None:
        return t("format.brightness_unknown")
    if mode == 1:
        return t("format.brightness_auto", val=val)
    return t("format.brightness_manual", val=val)


def format_connection(conn: str) -> str:
    if conn == "usb":
        return t("home.hero.conn_usb")
    return t("home.hero.conn_wireless")


class _ProbeWorker(QThread):
    finished_probe = Signal(object, str, str)  # ProbedDevice | None, connection_mode, error

    def __init__(self, backend: AppBackend, manual_addr: str = "", manual_mode: str = "auto") -> None:
        super().__init__()
        self._backend = backend
        self._manual_addr = manual_addr.strip()
        self._manual_mode = manual_mode

    def run(self) -> None:
        try:
            if self._manual_addr:
                probed = self._backend.probe_device(self._manual_addr)
                self.finished_probe.emit(probed, "wireless", "")
                return

            if self._manual_mode in {"auto", "wireless"}:
                wireless = self._backend.discover_wireless()
                if wireless:
                    probed = self._backend.probe_device(wireless[0])
                    self.finished_probe.emit(probed, "wireless", "")
                    return

            if self._manual_mode in {"auto", "usb"}:
                connected = self._backend.list_connected_adb_devices()
                online = [d["serial"] for d in connected if d.get("state") == "device"]
                if online:
                    serial = online[0]
                    conn_type = "wireless" if ":" in serial else "usb"
                    probed = self._backend.probe_device(serial)
                    self.finished_probe.emit(probed, conn_type, "")
                    return

            self.finished_probe.emit(None, "auto", "")
        except Exception as exc:  # noqa: BLE001
            self.finished_probe.emit(None, "auto", str(exc))


class RegisterDeviceDialog(QDialog):
    """Auto-detect ADB device (wireless/USB) -> guide if missing -> save with screen policies."""

    def __init__(self, backend: AppBackend, palette: ThemePalette = LIGHT_PALETTE, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._palette = palette
        self._probed: ProbedDevice | None = None
        self._probed_conn: str = "wireless"
        self._manual_mode: str = "wireless"
        self._worker: _ProbeWorker | None = None
        self.registered_device: SavedDevice | None = None

        self.setWindowTitle(t("dialog.register.title"))
        self.setModal(True)
        self.setMinimumWidth(480)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(12)

        title = QLabel(t("dialog.register.title"))
        title.setStyleSheet("font-size: 18px; font-weight: 700;")
        root.addWidget(title)

        self._desc = QLabel(t("dialog.register.desc_searching"))
        self._desc.setProperty("role", "muted")
        self._desc.setWordWrap(True)
        self._desc.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        root.addWidget(self._desc)

        # Not-found section
        self._not_found_box = QWidget(self)
        nfl = QVBoxLayout(self._not_found_box)
        nfl.setContentsMargins(0, 0, 0, 0)
        nfl.setSpacing(10)

        warn_card = QFrame()
        warn_card.setProperty("card", "alert-warn")
        warn_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        wl = QVBoxLayout(warn_card)
        wl.setContentsMargins(14, 12, 14, 12)
        self._warn_title = QLabel(t("dialog.register.not_found_title"))
        self._warn_title.setStyleSheet(f"color: {palette.warn}; font-weight: 700; font-size: 13px;")
        self._warn_body = QLabel(t("dialog.register.not_found_body"))
        self._warn_body.setStyleSheet(f"color: {palette.warn}; font-size: 12px;")
        self._warn_body.setWordWrap(True)
        self._warn_body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        wl.addWidget(self._warn_title)
        wl.addWidget(self._warn_body)
        nfl.addWidget(warn_card)

        seg_row = QHBoxLayout()
        seg_row.setSpacing(6)
        self._tab_wireless = QPushButton(t("dialog.register.tab_wireless"))
        self._tab_wireless.setProperty("seg", "active")
        self._tab_wireless.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tab_wireless.clicked.connect(lambda: self._set_manual_tab("wireless"))
        self._tab_usb = QPushButton(t("dialog.register.tab_usb"))
        self._tab_usb.setProperty("seg", "normal")
        self._tab_usb.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tab_usb.clicked.connect(lambda: self._set_manual_tab("usb"))
        seg_row.addWidget(self._tab_wireless)
        seg_row.addWidget(self._tab_usb)
        seg_row.addStretch(1)
        nfl.addLayout(seg_row)

        self._wireless_wrap = QWidget()
        w_l = QVBoxLayout(self._wireless_wrap)
        w_l.setContentsMargins(0, 0, 0, 0)
        w_l.setSpacing(5)
        pair_hint = QLabel(t("dialog.register.wireless_pair_hint"))
        pair_hint.setProperty("role", "muted")
        pair_hint.setStyleSheet("font-size: 12px;")
        self._addr_input = QLineEdit()
        self._addr_input.setPlaceholderText(t("dialog.register.wireless_placeholder"))
        w_l.addWidget(pair_hint)
        w_l.addWidget(self._addr_input)
        nfl.addWidget(self._wireless_wrap)

        self._usb_hint = QLabel(t("dialog.register.usb_hint"))
        self._usb_hint.setProperty("role", "muted")
        self._usb_hint.setWordWrap(True)
        self._usb_hint.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._usb_hint.setStyleSheet("font-size: 12.5px;")
        self._usb_hint.hide()
        nfl.addWidget(self._usb_hint)

        self._retry_btn = QPushButton(t("dialog.register.retry_btn"))
        self._retry_btn.setProperty("btn", "tonal")
        self._retry_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._retry_btn.clicked.connect(self._retry_manual)
        nfl.addWidget(self._retry_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self._not_found_box.hide()
        root.addWidget(self._not_found_box)

        # Found section
        self._found_box = QWidget(self)
        fl = QVBoxLayout(self._found_box)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(10)

        self._ok_card = QFrame()
        self._ok_card.setProperty("card", "alert-ok")
        self._ok_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        okl = QVBoxLayout(self._ok_card)
        okl.setContentsMargins(14, 12, 14, 12)
        self._found_label = QLabel()
        self._found_label.setWordWrap(True)
        self._found_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._found_label.setStyleSheet(f"color: {palette.ok}; font-size: 12.5px; font-weight: 600;")
        self._found_serial = QLabel()
        self._found_serial.setProperty("pill", "serial")
        okl.addWidget(self._found_label)
        okl.addWidget(self._found_serial)
        fl.addWidget(self._ok_card)

        self._dup_label = QLabel()
        self._dup_label.setWordWrap(True)
        self._dup_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._dup_label.setStyleSheet(f"color: {palette.error}; font-size: 12.5px; font-weight: 700;")
        self._dup_label.hide()
        fl.addWidget(self._dup_label)

        name_lbl = QLabel(t("dialog.register.name_label"))
        name_lbl.setProperty("role", "muted")
        name_lbl.setStyleSheet("font-size: 12px;")
        self._name_input = QLineEdit()
        fl.addWidget(name_lbl)
        fl.addWidget(self._name_input)

        self._dim_switch = M3Switch(True)
        self._dim_switch.apply_palette(palette)
        fl.addWidget(self._build_switch_row(t("devices.switch_dim_title"), t("devices.switch_dim_desc"), self._dim_switch))

        self._sleep_switch = M3Switch(True)
        self._sleep_switch.apply_palette(palette)
        fl.addWidget(self._build_switch_row(t("devices.switch_sleep_title"), t("devices.switch_sleep_desc"), self._sleep_switch))

        self._found_box.hide()
        root.addWidget(self._found_box)

        # Actions
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel_btn = QPushButton(t("app.common.cancel"))
        cancel_btn.setProperty("btn", "text")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        self._save_btn = QPushButton(t("dialog.register.save_btn"))
        self._save_btn.setProperty("btn", "primary")
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.setEnabled(False)
        self._save_btn.clicked.connect(self._on_save)
        actions.addWidget(cancel_btn)
        actions.addWidget(self._save_btn)
        root.addLayout(actions)

        self._start_probe("", "auto")

    def _build_switch_row(self, title: str, desc: str, sw: M3Switch) -> QWidget:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(2)
        t_lbl = QLabel(title)
        t_lbl.setStyleSheet("font-size: 13.5px; font-weight: 600;")
        d_lbl = QLabel(desc)
        d_lbl.setProperty("role", "muted")
        d_lbl.setStyleSheet("font-size: 11.5px;")
        d_lbl.setWordWrap(True)
        d_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        col.addWidget(t_lbl)
        col.addWidget(d_lbl)
        lay.addLayout(col, 1)
        lay.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _set_manual_tab(self, mode: str) -> None:
        self._manual_mode = mode
        self._tab_wireless.setProperty("seg", "active" if mode == "wireless" else "normal")
        self._tab_usb.setProperty("seg", "active" if mode == "usb" else "normal")
        self._tab_wireless.style().unpolish(self._tab_wireless)
        self._tab_wireless.style().polish(self._tab_wireless)
        self._tab_usb.style().unpolish(self._tab_usb)
        self._tab_usb.style().polish(self._tab_usb)
        self._wireless_wrap.setVisible(mode == "wireless")
        self._usb_hint.setVisible(mode == "usb")
        self._relayout_dialog()

    def _relayout_dialog(self) -> None:
        for w in (self._desc, self._warn_body, self._usb_hint, self._found_label, self._dup_label):
            w.updateGeometry()
        if self.layout() is not None:
            self.layout().activate()
        self.adjustSize()
        QTimer.singleShot(0, self.adjustSize)

    def _start_probe(self, manual_addr: str, manual_mode: str) -> None:
        self._desc.setText(t("dialog.register.desc_searching"))
        self._retry_btn.setEnabled(False)
        self._save_btn.setEnabled(False)
        self._worker = _ProbeWorker(self._backend, manual_addr, manual_mode)
        self._worker.finished_probe.connect(self._on_probe_done)
        self._worker.start()

    def _retry_manual(self) -> None:
        addr = self._addr_input.text().strip() if self._manual_mode == "wireless" else ""
        self._start_probe(addr, self._manual_mode)

    def _on_probe_done(self, probed: ProbedDevice | None, conn_type: str, err: str) -> None:
        self._retry_btn.setEnabled(True)
        if probed is None:
            self._desc.setText(t("dialog.register.desc_not_found"))
            if err:
                self._warn_body.setText(
                    f"{t('dialog.register.not_found_body')}\n{t('dialog.register.connect_failed', error=err)}"
                )
            else:
                self._warn_body.setText(t("dialog.register.not_found_body"))
            self._found_box.hide()
            self._not_found_box.show()
            self._save_btn.setEnabled(False)
            self._relayout_dialog()
            return

        self._probed = probed
        self._probed_conn = conn_type
        self._desc.setText(t("dialog.register.desc_searching"))
        self._not_found_box.hide()
        self._found_box.show()

        self._found_label.setText(
            t(
                "dialog.register.found_banner",
                model=probed.default_name,
                conn=format_connection(conn_type),
                timeout=format_timeout(probed.screen_timeout_ms),
                brightness=format_brightness(probed.screen_brightness, probed.screen_brightness_mode),
            )
        )
        self._found_serial.setText(t("app.common.serial_prefix", serial=probed.device_id))
        self._name_input.setText(probed.default_name)

        existing = self._backend.registry.find_by_device_id(probed.device_id)
        if existing is not None:
            self._dup_label.setText(
                t("dialog.register.duplicate_warning", serial=probed.device_id, name=existing.name)
            )
            self._dup_label.show()
            self._save_btn.setEnabled(False)
        else:
            self._dup_label.hide()
            self._save_btn.setEnabled(True)
        self._relayout_dialog()

    def _on_save(self) -> None:
        if self._probed is None:
            return
        name = self._name_input.text().strip() or self._probed.default_name
        dev = SavedDevice(
            name=name,
            device_id=self._probed.device_id,
            connection=self._probed_conn if self._probed_conn in {"wireless", "usb"} else "auto",
            address=self._probed.address,
            dim_screen_on_read=self._dim_switch.isChecked(),
            sleep_on_complete=self._sleep_switch.isChecked(),
            default_timeout_ms=self._probed.screen_timeout_ms,
            default_brightness=self._probed.screen_brightness,
            default_brightness_mode=self._probed.screen_brightness_mode,
        )
        existing = self._backend.register_device(dev, make_active=True)
        if existing is not None:
            self._dup_label.setText(
                t("dialog.register.duplicate_warning", serial=dev.device_id, name=existing.name)
            )
            self._dup_label.show()
            return
        self.registered_device = self._backend.registry.find_by_device_id(dev.device_id) or dev
        self.accept()


class EditDeviceDialog(QDialog):
    """Edit registered device name & display protection settings, or delete device."""

    def __init__(
        self,
        backend: AppBackend,
        device: SavedDevice,
        palette: ThemePalette = LIGHT_PALETTE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._device = device
        self.deleted = False

        self.setWindowTitle(t("dialog.edit.title"))
        self.setModal(True)
        self.setMinimumWidth(440)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel(t("dialog.edit.title"))
        title.setStyleSheet("font-size: 18px; font-weight: 700;")
        serial = QLabel(t("app.common.serial_prefix", serial=device.device_id))
        serial.setProperty("pill", "serial")
        head.addWidget(title, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(serial, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        root.addLayout(head)

        sub = QLabel(t("dialog.edit.subtitle"))
        sub.setProperty("role", "muted")
        sub.setStyleSheet("font-size: 12.5px;")
        root.addWidget(sub)

        name_lbl = QLabel(t("dialog.edit.name_label"))
        name_lbl.setProperty("role", "muted")
        name_lbl.setStyleSheet("font-size: 12px;")
        self._name_input = QLineEdit(device.name)
        root.addWidget(name_lbl)
        root.addWidget(self._name_input)

        self._dim_switch = M3Switch(device.dim_screen_on_read)
        self._dim_switch.apply_palette(palette)
        root.addWidget(self._build_row(t("devices.switch_dim_title"), t("devices.switch_dim_desc"), self._dim_switch))

        self._sleep_switch = M3Switch(device.sleep_on_complete)
        self._sleep_switch.apply_palette(palette)
        root.addWidget(self._build_row(t("devices.switch_sleep_title"), t("devices.switch_sleep_desc"), self._sleep_switch))

        self._warn_lbl = QLabel()
        self._warn_lbl.setStyleSheet(f"color: {palette.error}; font-size: 12px;")
        self._warn_lbl.hide()
        root.addWidget(self._warn_lbl)

        acts = QHBoxLayout()
        del_btn = QPushButton(t("dialog.edit.delete_btn"))
        del_btn.setProperty("btn", "text-danger")
        del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_btn.clicked.connect(self._on_delete)
        acts.addWidget(del_btn)
        acts.addStretch(1)

        cancel_btn = QPushButton(t("app.common.cancel"))
        cancel_btn.setProperty("btn", "text")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton(t("dialog.edit.save_btn"))
        save_btn.setProperty("btn", "primary")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._on_save)
        acts.addWidget(cancel_btn)
        acts.addWidget(save_btn)
        root.addLayout(acts)

    def _build_row(self, title: str, desc: str, sw: M3Switch) -> QWidget:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(2)
        tl = QLabel(title)
        tl.setStyleSheet("font-size: 13.5px; font-weight: 600;")
        dl = QLabel(desc)
        dl.setProperty("role", "muted")
        dl.setStyleSheet("font-size: 11.5px;")
        dl.setWordWrap(True)
        dl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        col.addWidget(tl)
        col.addWidget(dl)
        lay.addLayout(col, 1)
        lay.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _show_warn(self, message: str) -> None:
        self._warn_lbl.setText(message)
        self._warn_lbl.setWordWrap(True)
        self._warn_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._warn_lbl.show()
        if self.layout() is not None:
            self.layout().activate()
        self.adjustSize()
        QTimer.singleShot(0, self.adjustSize)

    def _on_save(self) -> None:
        new_name = self._name_input.text().strip() or self._device.name
        if self._backend.registry.has_name_conflict(new_name, exclude_device_id=self._device.device_id):
            self._show_warn(t("dialog.edit.duplicate_name_warn", name=new_name))
            return
        self._backend.update_device(
            self._device.name,
            new_name=new_name,
            dim_screen_on_read=self._dim_switch.isChecked(),
            sleep_on_complete=self._sleep_switch.isChecked(),
        )
        self.accept()

    def _on_delete(self) -> None:
        active = self._backend.active_device()
        if self._device.device_id == self._backend.occupied_device_id or (
            self._backend.is_running and active is not None and active.device_id == self._device.device_id
        ):
            self._show_warn(t("dialog.edit.cannot_delete_active_warn"))
            return
        if len(self._backend.list_devices()) <= 1:
            self._show_warn(t("dialog.edit.keep_one_warn"))
            return
        if not self._backend.remove_device(self._device.name):
            self._show_warn(t("dialog.edit.cannot_delete_active_warn"))
            return
        self.deleted = True
        self.accept()


class _ExitWorker(QThread):
    step1_done = Signal()
    all_done = Signal()

    def __init__(self, backend: AppBackend) -> None:
        super().__init__()
        self._backend = backend

    def run(self) -> None:
        try:
            self._backend.restore_display_timeout()
        except Exception:  # noqa: BLE001
            pass
        self.step1_done.emit()
        try:
            self._backend.release_device_occupancy()
        except Exception:  # noqa: BLE001
            pass
        self.msleep(180)
        self.all_done.emit()


class SafeExitDialog(QDialog):
    """Restores device screen-off timeout and cleans up before showing Goodbye page."""

    def __init__(self, backend: AppBackend, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._worker: _ExitWorker | None = None

        self.setWindowTitle(t("dialog.exit.title"))
        self.setModal(True)
        self.setMinimumWidth(440)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(12)

        title = QLabel(t("dialog.exit.title"))
        title.setStyleSheet("font-size: 18px; font-weight: 700;")
        root.addWidget(title)

        active = backend.active_device()
        orig_timeout_ms = backend.get_active_original_timeout_ms()
        if active is not None:
            detail1 = t(
                "dialog.exit.step1_detail",
                name=active.name,
                timeout=format_timeout(orig_timeout_ms),
            )
        else:
            detail1 = t("dialog.exit.step1_detail_none")

        self._s1_tag = QLabel(t("dialog.exit.status_pending"))
        self._s1_tag.setProperty("pill", "status-wait")
        root.addWidget(self._build_check_row(t("dialog.exit.step1_title"), detail1, self._s1_tag))

        self._s2_tag = QLabel(t("dialog.exit.status_pending"))
        self._s2_tag.setProperty("pill", "status-wait")
        root.addWidget(
            self._build_check_row(t("dialog.exit.step2_title"), t("dialog.exit.step2_detail"), self._s2_tag)
        )

        acts = QHBoxLayout()
        acts.addStretch(1)
        self._cancel_btn = QPushButton(t("app.common.cancel"))
        self._cancel_btn.setProperty("btn", "text")
        self._cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel_btn.clicked.connect(self.reject)
        self._confirm_btn = QPushButton(t("dialog.exit.confirm_btn"))
        self._confirm_btn.setProperty("btn", "danger")
        self._confirm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._confirm_btn.clicked.connect(self._run_sequence)
        acts.addWidget(self._cancel_btn)
        acts.addWidget(self._confirm_btn)
        root.addLayout(acts)

    def _build_check_row(self, title: str, detail: str, tag: QLabel) -> QFrame:
        card = QFrame()
        card.setProperty("card", "check-row")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        lay = QHBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        col = QVBoxLayout()
        col.setSpacing(2)
        tl = QLabel(title)
        tl.setStyleSheet("font-size: 13.5px; font-weight: 700;")
        dl = QLabel(detail)
        dl.setProperty("role", "muted")
        dl.setStyleSheet("font-size: 12px;")
        dl.setWordWrap(True)
        dl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        col.addWidget(tl)
        col.addWidget(dl)
        lay.addLayout(col, 1)
        lay.addWidget(tag, 0, Qt.AlignmentFlag.AlignVCenter)
        return card

    def _run_sequence(self) -> None:
        self._cancel_btn.setEnabled(False)
        self._confirm_btn.setEnabled(False)
        self._confirm_btn.setText(t("dialog.exit.running_btn"))
        self._s1_tag.setText(t("dialog.exit.status_running"))
        self._worker = _ExitWorker(self._backend)
        self._worker.step1_done.connect(self._on_step1)
        self._worker.all_done.connect(self._on_all_done)
        self._worker.start()

    def _on_step1(self) -> None:
        self._s1_tag.setText(t("dialog.exit.status_done"))
        self._s1_tag.setProperty("pill", "status-ok")
        self._s1_tag.style().unpolish(self._s1_tag)
        self._s1_tag.style().polish(self._s1_tag)
        self._s2_tag.setText(t("dialog.exit.status_running"))

    def _on_all_done(self) -> None:
        self._s2_tag.setText(t("dialog.exit.status_done"))
        self._s2_tag.setProperty("pill", "status-ok")
        self._s2_tag.style().unpolish(self._s2_tag)
        self._s2_tag.style().polish(self._s2_tag)
        self.accept()


class _LanguageOptionCard(QFrame):
    clicked = Signal(str)
    double_clicked = Signal(str)

    def __init__(self, code: str, display_name: str, selected: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._code = code
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(10)

        self._name_lbl = QLabel(display_name)
        self._name_lbl.setStyleSheet("font-size: 14.5px; font-weight: 700;")
        self._code_lbl = QLabel(code)
        self._code_lbl.setProperty("pill", "serial")
        self._check_lbl = QLabel("✓")
        self._check_lbl.setStyleSheet("font-size: 15px; font-weight: 800; color: #006A65;")

        lay.addWidget(self._name_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self._code_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addStretch(1)
        lay.addWidget(self._check_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        self.set_selected(selected)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("card", "dev-pick-selected" if selected else "dev-pick")
        self._check_lbl.setVisible(selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        self.clicked.emit(self._code)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # type: ignore[override]
        self.double_clicked.emit(self._code)
        super().mouseDoubleClickEvent(event)


class LanguageDialog(QDialog):
    """Material You language picker populated dynamically from locales/*.json."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._selected_code: str = get_i18n().locale
        self._cards: dict[str, _LanguageOptionCard] = {}

        self.setWindowTitle(t("dialog.language.title"))
        self.setModal(True)
        self.setMinimumWidth(420)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(12)

        title = QLabel(t("dialog.language.title"))
        title.setStyleSheet("font-size: 18px; font-weight: 700;")
        sub = QLabel(t("dialog.language.subtitle"))
        sub.setProperty("role", "muted")
        sub.setStyleSheet("font-size: 12.5px;")
        sub.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(sub)

        list_col = QVBoxLayout()
        list_col.setSpacing(8)
        for code, display_name in available_locales():
            card = _LanguageOptionCard(code, display_name, selected=(code == self._selected_code), parent=self)
            card.clicked.connect(self._on_pick)
            card.double_clicked.connect(self._on_double_pick)
            self._cards[code] = card
            list_col.addWidget(card)
        root.addLayout(list_col)

        acts = QHBoxLayout()
        acts.addStretch(1)
        cancel_btn = QPushButton(t("app.common.cancel"))
        cancel_btn.setProperty("btn", "text")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)

        apply_btn = QPushButton(t("dialog.language.apply_btn"))
        apply_btn.setProperty("btn", "primary")
        apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_btn.clicked.connect(self.accept)

        acts.addWidget(cancel_btn)
        acts.addWidget(apply_btn)
        root.addLayout(acts)

    @property
    def selected_locale(self) -> str:
        return self._selected_code

    def _on_pick(self, code: str) -> None:
        self._selected_code = code
        for c, card in self._cards.items():
            card.set_selected(c == code)

    def _on_double_pick(self, code: str) -> None:
        self._on_pick(code)
        self.accept()
