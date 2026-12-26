"""Session summary / Goodbye view shown after Safe Exit restores device settings."""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QRadialGradient
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from shizuku_wizard.gui.dialogs import format_timeout
from shizuku_wizard.gui.icons import draw_icon_pixmap
from shizuku_wizard.gui.theme import LIGHT_PALETTE, ThemePalette
from shizuku_wizard.gui.widgets.m3_controls import DraggableTitleBar, WindowControlsWidget
from shizuku_wizard.i18n import t


class GoodbyeView(QWidget):
    restart_requested = Signal()
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = LIGHT_PALETTE

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Topbar
        topbar = DraggableTitleBar()
        topbar.setObjectName("WizardTopBar")
        topbar.setFixedHeight(56)
        tb = QHBoxLayout(topbar)
        tb.setContentsMargins(20, 0, 14, 0)

        self._brand_icon = QLabel()
        self._brand_icon.setFixedSize(34, 34)
        self._brand_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand_txt = QLabel(t("app.name"))
        brand_txt.setStyleSheet("font-size: 16px; font-weight: 700;")
        tb.addWidget(self._brand_icon)
        tb.addSpacing(8)
        tb.addWidget(brand_txt)
        tb.addStretch(1)
        tb.addWidget(WindowControlsWidget(topbar), 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(topbar)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setProperty("card", "wizard")
        card.setFixedWidth(620)
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(36)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 40, 38, 30))
        card.setGraphicsEffect(shadow)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(36, 30, 36, 30)
        cl.setSpacing(14)

        self._hero_icon = QLabel()
        self._hero_icon.setFixedSize(64, 64)
        self._hero_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(self._hero_icon, 0, Qt.AlignmentFlag.AlignCenter)

        title = QLabel(t("goodbye.title"))
        title.setStyleSheet("font-size: 25px; font-weight: 700;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(title)

        sub = QLabel(t("goodbye.subtitle"))
        sub.setProperty("role", "muted")
        sub.setStyleSheet("font-size: 13.5px;")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(sub)

        self._stats_row = QHBoxLayout()
        self._stats_row.setSpacing(10)
        cl.addLayout(self._stats_row)

        badges = QHBoxLayout()
        badges.setSpacing(8)
        badges.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._badge_timeout = QLabel(t("goodbye.badge_timeout_default"))
        self._badge_timeout.setProperty("pill", "status-ok")
        b2 = QLabel(t("goodbye.badge_brightness"))
        b2.setProperty("pill", "status-ok")
        b3 = QLabel(t("goodbye.badge_lock"))
        b3.setProperty("pill", "status-ok")
        badges.addWidget(self._badge_timeout)
        badges.addWidget(b2)
        badges.addWidget(b3)
        cl.addLayout(badges)
        cl.addSpacing(8)

        acts = QHBoxLayout()
        acts.setAlignment(Qt.AlignmentFlag.AlignCenter)
        acts.setSpacing(12)
        restart_btn = QPushButton(t("goodbye.restart_btn"))
        restart_btn.setProperty("btn", "tonal")
        restart_btn.setStyleSheet("min-height: 44px; max-height: 44px; border-radius: 22px; padding: 0 22px; font-size: 14px;")
        restart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        restart_btn.clicked.connect(self.restart_requested.emit)
        close_btn = QPushButton(t("goodbye.close_btn"))
        close_btn.setProperty("btn", "primary")
        close_btn.setStyleSheet("min-height: 44px; max-height: 44px; border-radius: 22px; padding: 0 22px; font-size: 14px;")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close_requested.emit)
        acts.addWidget(restart_btn)
        acts.addWidget(close_btn)
        cl.addLayout(acts)

        bl.addWidget(card)
        root.addWidget(body, 1)
        self.apply_palette(LIGHT_PALETTE)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self._palette.surface))
        w, h = float(self.width()), float(self.height())
        g1 = QRadialGradient(QPointF(w * 0.18, h * 0.15), max(w, h) * 0.55)
        g1.setColorAt(0.0, QColor(57, 197, 187, 46 if self._palette.mode == "light" else 34))
        g1.setColorAt(1.0, QColor(57, 197, 187, 0))
        p.fillRect(self.rect(), g1)
        g2 = QRadialGradient(QPointF(w * 0.85, h * 0.85), max(w, h) * 0.55)
        g2.setColorAt(0.0, QColor(0, 106, 101, 34 if self._palette.mode == "light" else 30))
        g2.setColorAt(1.0, QColor(0, 106, 101, 0))
        p.fillRect(self.rect(), g2)
        p.end()

    def apply_palette(self, p: ThemePalette) -> None:
        self._palette = p
        grad = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #39C5BB, stop:1 #006A65)"
        self._brand_icon.setStyleSheet(f"background: {grad}; border-radius: 11px;")
        self._brand_icon.setPixmap(draw_icon_pixmap("water_drop", "#FFFFFF", 20))
        self._hero_icon.setStyleSheet(f"background: {grad}; border-radius: 18px;")
        self._hero_icon.setPixmap(draw_icon_pixmap("waving_hand", "#FFFFFF", 36))
        self.update()

    def set_summary(
        self,
        *,
        mode: str,
        completed_chapters: int,
        completed_events: int,
        partial_events: int,
        story_completion_rate: str = "--",
        restored_timeout_ms: int | None,
    ) -> None:
        while self._stats_row.count():
            item = self._stats_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        total_events = completed_events + partial_events
        if mode == "chapters":
            items = [
                (str(completed_chapters), t("home.progress.stat_chapters")),
                (str(total_events), t("home.progress.stat_total_events")),
                (story_completion_rate or "--", t("home.progress.stat_completion_rate")),
            ]
        else:
            items = [
                (str(total_events), t("home.progress.stat_total_events")),
                (story_completion_rate or "--", t("home.progress.stat_completion_rate")),
            ]

        for num, lbl in items:
            box = QFrame()
            box.setProperty("card", "stat")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(12, 12, 12, 12)
            bl.setSpacing(2)
            n = QLabel(num)
            n.setAlignment(Qt.AlignmentFlag.AlignCenter)
            n.setStyleSheet(f"font-size: 22px; font-weight: 800; color: {self._palette.primary};")
            l_w = QLabel(lbl)
            l_w.setProperty("role", "muted")
            l_w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            l_w.setStyleSheet("font-size: 11.5px;")
            bl.addWidget(n)
            bl.addWidget(l_w)
            self._stats_row.addWidget(box, 1)

        if restored_timeout_ms:
            self._badge_timeout.setText(t("goodbye.badge_timeout", timeout=format_timeout(restored_timeout_ms)))
        else:
            self._badge_timeout.setText(t("goodbye.badge_timeout_default"))
