"""Pure-Qt Material You custom widgets (zero webviews, QPainter-rendered)."""

from __future__ import annotations

import math
import time
from io import BytesIO

from PIL import Image, ImageFilter
from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from shizuku_wizard.gui.icons import draw_icon_pixmap
from shizuku_wizard.gui.theme import LIGHT_PALETTE, ThemePalette
from shizuku_wizard.i18n import t


class SafeExitButton(QPushButton):
    """Pure-QPainter Material 3 stadium pill button (100% uniform border, zero QSS seam)."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._palette: ThemePalette = LIGHT_PALETTE
        self._hovered: bool = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(38)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        rect = QRectF(1.25, 1.25, w - 2.5, h - 2.5)
        r = rect.height() / 2.0

        bg = QColor(self._palette.error if self._hovered else self._palette.error_container)
        fg = self._palette.on_error if self._hovered else self._palette.on_error_container

        p.setBrush(bg)
        p.setPen(QPen(QColor(self._palette.error), 1.5))
        p.drawRoundedRect(rect, r, r)

        font = QFont(self.font())
        font.setPixelSize(13)
        font.setBold(True)
        p.setFont(font)
        fm = QFontMetrics(font)
        icon_sz = 16
        gap = 6
        tw = fm.horizontalAdvance(self.text())
        total_w = icon_sz + gap + tw
        start_x = (w - total_w) / 2.0

        icon_px = draw_icon_pixmap("logout", fg, icon_sz)
        p.drawPixmap(QPointF(start_x, (h - icon_sz) / 2.0), icon_px)
        p.setPen(QColor(fg))
        p.drawText(
            QRectF(start_x + icon_sz + gap, 0, tw + 4, h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self.text(),
        )
        p.end()


class M3Switch(QCheckBox):
    """Material 3 pill toggle switch drawn natively with QPainter."""

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette: ThemePalette = LIGHT_PALETTE
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(50, 30)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(50, 30)

    def hitButton(self, pos) -> bool:  # type: ignore[override]
        return self.rect().contains(pos)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        r = h / 2.0

        if self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self._palette.primary))
            p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), r, r)
            thumb_d = 22.0
            thumb_x = w - thumb_d - 4.0
            thumb_y = (h - thumb_d) / 2.0
            p.setBrush(QColor(self._palette.on_primary))
            p.drawEllipse(QRectF(thumb_x, thumb_y, thumb_d, thumb_d))
        else:
            p.setPen(QPen(QColor(self._palette.outline), 1.8))
            p.setBrush(QColor(self._palette.surface_container_highest))
            p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), r, r)
            thumb_d = 15.0
            thumb_x = 7.0
            thumb_y = (h - thumb_d) / 2.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self._palette.outline))
            p.drawEllipse(QRectF(thumb_x, thumb_y, thumb_d, thumb_d))
        p.end()


class BatteryRingWidget(QWidget):
    """Material 3 circular battery progress indicator drawn with QPainter."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._percent: int | None = None
        self._palette: ThemePalette = LIGHT_PALETTE
        self.setFixedSize(52, 52)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def set_percent(self, percent: int | None) -> None:
        self._percent = None if percent is None else max(0, min(100, int(percent)))
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(4.5, 4.5, self.width() - 9.0, self.height() - 9.0)

        track_pen = QPen(QColor(self._palette.surface_container_highest), 4.5)
        track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(track_pen)
        p.drawArc(rect, 0, 360 * 16)

        if self._percent is not None:
            fill_color = self._palette.error if self._percent <= 15 else self._palette.primary
            fill_pen = QPen(QColor(fill_color), 4.5)
            fill_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(fill_pen)
            span = int(-360 * 16 * (self._percent / 100.0))
            p.drawArc(rect, 90 * 16, span)

        p.setPen(QColor(self._palette.on_surface))
        font = QFont(self.font())
        label = f"{self._percent}%" if self._percent is not None else "--%"
        font.setPixelSize(11 if len(label) >= 4 else 12)
        font.setBold(True)
        p.setFont(font)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, label)
        p.end()


class StatusIconWidget(QWidget):
    """Animated Material 3 circular spinner / green check / red cross status icon."""

    def __init__(self, state: str = "loading", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = state
        self._angle = 0
        self._palette: ThemePalette = LIGHT_PALETTE
        self.setFixedSize(26, 26)
        self._timer = QTimer(self)
        self._timer.setInterval(24)
        self._timer.timeout.connect(self._tick)
        if state == "loading":
            self._timer.start()

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def set_state(self, state: str) -> None:
        self._state = state
        if state == "loading":
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self._angle = (self._angle - 14) % 360
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())

        if self._state == "loading":
            rect = QRectF(4, 4, w - 8, h - 8)
            track = QPen(QColor(self._palette.surface_container_highest), 2.8)
            p.setPen(track)
            p.drawEllipse(rect)
            arc_pen = QPen(QColor(self._palette.primary), 2.8)
            arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(arc_pen)
            p.drawArc(rect, self._angle * 16, 110 * 16)
        elif self._state == "ok":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self._palette.ok_bg))
            p.drawEllipse(QRectF(2, 2, w - 4, h - 4))
            pen = QPen(
                QColor(self._palette.ok),
                2.4,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            p.setPen(pen)
            p.drawLine(QPointF(w * 0.29, h * 0.52), QPointF(w * 0.44, h * 0.67))
            p.drawLine(QPointF(w * 0.44, h * 0.67), QPointF(w * 0.72, h * 0.35))
        else:  # error / missing
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self._palette.error_container))
            p.drawEllipse(QRectF(2, 2, w - 4, h - 4))
            pen = QPen(
                QColor(self._palette.error),
                2.4,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
            p.setPen(pen)
            p.drawLine(QPointF(w * 0.34, h * 0.34), QPointF(w * 0.66, h * 0.66))
            p.drawLine(QPointF(w * 0.66, h * 0.34), QPointF(w * 0.34, h * 0.66))
        p.end()


class M3ProgressBar(QWidget):
    """Pure-QPainter 60fps Material 3 rounded progress bar with smooth eased motion."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette: ThemePalette = LIGHT_PALETTE
        self._value: float = 0.0
        self._indeterminate: bool = False
        self._t0: float = time.monotonic()
        self.setFixedHeight(8)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self.update)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def set_progress(self, fraction: float) -> None:
        self._indeterminate = False
        self._timer.stop()
        self._value = max(0.0, min(1.0, float(fraction)))
        self.update()

    def set_indeterminate(self, active: bool) -> None:
        self._indeterminate = active
        if active:
            self._t0 = time.monotonic()
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = h / 2.0

        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, w, h), r, r)
        p.setClipPath(clip)
        p.fillRect(QRectF(0, 0, w, h), QColor(self._palette.surface_container_highest))

        grad = QLinearGradient(0, 0, w, 0)
        grad.setColorAt(0.0, QColor("#39C5BB"))
        grad.setColorAt(1.0, QColor(self._palette.primary))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)

        if self._indeterminate:
            # Smooth 1.6s eased Material 3 indeterminate cycle using monotonic wall time
            cycle = ((time.monotonic() - self._t0) % 1.6) / 1.6
            eased = 0.5 - 0.5 * math.cos(math.pi * cycle)
            bar_w = w * (0.22 + 0.18 * math.sin(math.pi * cycle))
            bar_x = (eased * (w + bar_w)) - bar_w
            p.drawRoundedRect(QRectF(bar_x, 0, bar_w, h), r, r)
        elif self._value > 0.0:
            bar_w = max(h, w * self._value)
            p.drawRoundedRect(QRectF(0, 0, bar_w, h), r, r)
        p.end()


class PhonePreviewWidget(QWidget):
    """Pure-QPainter real-aspect-ratio black-bezel landscape device preview."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._aspect_ratio: float = 2388.0 / 1080.0
        self._pixmap: QPixmap | None = None
        self._blurred_pixmap: QPixmap | None = None
        self._is_unknown: bool = False
        self._last_known_ts: float = 0.0
        self._unknown_grace_s: float = 4.5
        self._badge_text: str = t("home.preview.badge_waiting")
        self.setMinimumHeight(168)

        # Double-layered uniform thick Gaussian black shadow prompt (ultra-legible even on white blur)
        self._prompt_shadow = QLabel(t("home.preview.unknown_prompt"), self)
        self._prompt_shadow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._prompt_shadow.setWordWrap(True)
        self._prompt_shadow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._prompt_shadow.setStyleSheet(
            "QLabel { background: transparent; color: rgba(0, 0, 0, 235); font-size: 13.5px; font-weight: 700; padding: 8px 16px; }"
        )
        s_back = QGraphicsDropShadowEffect(self._prompt_shadow)
        s_back.setBlurRadius(12)
        s_back.setOffset(0, 0)
        s_back.setColor(QColor(0, 0, 0, 255))
        self._prompt_shadow.setGraphicsEffect(s_back)
        self._prompt_shadow.hide()

        self._prompt_label = QLabel(t("home.preview.unknown_prompt"), self)
        self._prompt_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._prompt_label.setWordWrap(True)
        self._prompt_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._prompt_label.setStyleSheet(
            "QLabel { background: transparent; color: #FFFFFF; font-size: 13.5px; font-weight: 700; padding: 8px 16px; }"
        )
        shadow = QGraphicsDropShadowEffect(self._prompt_label)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 0)
        shadow.setColor(QColor(0, 0, 0, 255))
        self._prompt_label.setGraphicsEffect(shadow)
        self._prompt_label.hide()

    def set_device_resolution(self, width: int | None, height: int | None) -> None:
        if width and height and width > 0 and height > 0:
            long_s = max(width, height)
            short_s = min(width, height)
            self._aspect_ratio = max(1.25, min(2.45, long_s / short_s))
            self.update()

    def set_frame_bytes(
        self,
        png_bytes: bytes | None,
        *,
        kind: str | None = None,
        force_unknown: bool = False,
    ) -> None:
        if not png_bytes:
            self._pixmap = None
            self._blurred_pixmap = None
            self._is_unknown = False
            self._last_known_ts = 0.0
            self._badge_text = t("home.preview.badge_waiting")
            self.update()
            return

        try:
            pil_img = Image.open(BytesIO(png_bytes)).convert("RGBA")
        except Exception:  # noqa: BLE001
            return

        was_portrait = pil_img.height > pil_img.width
        if was_portrait:
            # Portrait capture is rotated 90° into landscape and treated as unrecognized
            pil_img = pil_img.transpose(Image.Transpose.ROTATE_90)
            self._is_unknown = True
            self._badge_text = t("home.preview.badge_unknown")
        else:
            known_kinds = {
                "home": "home.preview.kind_home",
                "story_menu": "home.preview.kind_story_menu",
                "event_list": "home.preview.kind_event_list",
                "chapter_list": "home.preview.kind_chapter_list",
                "start_dialog": "home.preview.kind_chapter_list",
                "filter_dialog": "home.preview.kind_filter_dialog",
                "story": "home.preview.kind_story",
                "narration": "home.preview.kind_story",
                "story_pause_menu": "home.preview.kind_story",
                "skip_confirm": "home.preview.kind_story",
                "reward": "home.preview.kind_reward",
                "notice_dialog": "home.preview.kind_notice_dialog",
                "loading": "home.preview.kind_loading",
                "other_button": "home.preview.kind_loading",
                "download_dialog": "home.preview.kind_loading",
                "downloading": "home.preview.kind_loading",
                "title_screen": "home.preview.kind_loading",
                "daily_reset_dialog": "home.preview.kind_loading",
                "network_error_dialog": "home.preview.kind_loading",
            }
            now = time.monotonic()
            if kind and kind in known_kinds:
                self._is_unknown = False
                self._last_known_ts = now
                self._badge_text = t("home.preview.badge_known", kind=t(known_kinds[kind]))
            elif kind is None:
                self._is_unknown = False
                self._last_known_ts = now
                self._badge_text = t("home.preview.badge_known", kind=t("home.preview.kind_home"))
            elif (
                not force_unknown
                and self._last_known_ts > 0.0
                and (now - self._last_known_ts) < self._unknown_grace_s
            ):
                # Short black-screen / fade transition right after a known frame:
                # treat as transient loading instead of flashing the unknown blur warning.
                self._is_unknown = False
                self._badge_text = t("home.preview.badge_known", kind=t("home.preview.kind_loading"))
            else:
                self._is_unknown = True
                self._badge_text = t("home.preview.badge_unknown")

        self.set_device_resolution(pil_img.width, pil_img.height)
        # Downscale gently for fast, crisp preview rendering
        max_w = 720
        if pil_img.width > max_w:
            ratio = max_w / pil_img.width
            pil_img = pil_img.resize(
                (max_w, max(1, int(round(pil_img.height * ratio)))),
                Image.Resampling.LANCZOS,
            )

        self._pixmap = self._pil_to_pixmap(pil_img)
        if self._is_unknown:
            blurred = pil_img.filter(ImageFilter.GaussianBlur(radius=14))
            self._blurred_pixmap = self._pil_to_pixmap(blurred)
        else:
            self._blurred_pixmap = None
        self.update()

    @staticmethod
    def _pil_to_pixmap(img: Image.Image) -> QPixmap:
        raw = img.tobytes("raw", "RGBA")
        qimg = QImage(raw, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888).copy()
        return QPixmap.fromImage(qimg)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        avail_w = max(120.0, float(self.width()) - 6.0)
        avail_h = max(120.0, min(float(self.height()) - 6.0, 174.0))
        target_h = avail_h
        target_w = target_h * self._aspect_ratio
        if target_w > avail_w:
            target_w = avail_w
            target_h = target_w / self._aspect_ratio

        x = (self.width() - target_w) / 2.0
        y = (self.height() - target_h) / 2.0
        outer = QRectF(x, y, target_w, target_h)

        # Subtle metallic outer rim + sleek 6px black phone bezel
        p.setPen(QPen(QColor(21, 24, 26, 70), 1.5))
        p.setBrush(QColor("#15181A"))
        p.drawRoundedRect(outer, 22.0, 22.0)

        bezel = 6.0
        inner = outer.adjusted(bezel, bezel, -bezel, -bezel)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(inner, 16.0, 16.0)

        p.save()
        p.setClipPath(clip_path)

        display_px = self._blurred_pixmap if (self._is_unknown and self._blurred_pixmap) else self._pixmap
        if display_px is not None:
            # Cover-fit tightly into the rounded screen rect (overflow clipped cleanly)
            pw, ph = float(display_px.width()), float(display_px.height())
            scale = max(inner.width() / pw, inner.height() / ph)
            dw, dh = pw * scale, ph * scale
            dx = inner.x() + (inner.width() - dw) / 2.0
            dy = inner.y() + (inner.height() - dh) / 2.0
            p.drawPixmap(QRectF(dx, dy, dw, dh), display_px, QRectF(0, 0, pw, ph))
        else:
            grad = QLinearGradient(inner.topLeft(), inner.bottomRight())
            grad.setColorAt(0.0, QColor("#1A434A"))
            grad.setColorAt(0.55, QColor("#256A6C"))
            grad.setColorAt(1.0, QColor("#67CFC4"))
            p.fillRect(inner, grad)

        if self._is_unknown:
            p.fillRect(inner, QColor(14, 21, 20, 88))
            prompt_txt = t("home.preview.unknown_prompt")
            self._prompt_shadow.setText(prompt_txt)
            self._prompt_shadow.setGeometry(inner.toRect())
            self._prompt_shadow.show()
            self._prompt_label.setText(prompt_txt)
            self._prompt_label.setGeometry(inner.toRect())
            self._prompt_label.show()
            self._prompt_label.raise_()
        else:
            self._prompt_shadow.hide()
            self._prompt_label.hide()

        # Top-left translucent pill badge (drawn cleanly inside screen clip)
        b_font = QFont(self.font())
        b_font.setPointSize(8)
        b_font.setBold(True)
        p.setFont(b_font)
        fm = QFontMetrics(b_font)
        tw = fm.horizontalAdvance(self._badge_text)
        pill_h = 22.0
        pill_w = tw + 18.0
        pill_rect = QRectF(inner.x() + 10.0, inner.y() + 8.0, pill_w, pill_h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(16, 23, 22, 188))
        p.drawRoundedRect(pill_rect, pill_h / 2.0, pill_h / 2.0)
        p.setPen(QColor("#E6FAF8"))
        p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, self._badge_text)

        p.restore()
        p.end()


class _OutlinePillButton(QPushButton):
    """Pure-QPainter outlined pill button (100% uniform border at any Windows DPI)."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._border_color = "#BA1A1A"
        self._text_color = "#410002"
        self._hover_bg = QColor(186, 26, 26, 24)
        self._hovered = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(28)

    def set_colors(self, *, border: str, text: str) -> None:
        self._border_color = border
        self._text_color = text
        c = QColor(border)
        c.setAlpha(26)
        self._hover_bg = c
        self.update()

    def sizeHint(self) -> QSize:
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setBold(True)
        tw = QFontMetrics(font).horizontalAdvance(self.text())
        return QSize(tw + 26, 28)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        r = rect.height() / 2.0
        p.setBrush(self._hover_bg if self._hovered else Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(self._border_color), 1.3))
        p.drawRoundedRect(rect, r, r)
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(self._text_color))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())
        p.end()


class AlertStackWidget(QWidget):
    """Floating top-right notification stack (never pushes or scrolls dashboard)."""

    view_logs_clicked = Signal()
    temp_dismissed = Signal()
    error_dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = LIGHT_PALETTE
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        root.setAlignment(Qt.AlignmentFlag.AlignTop)

        # High-temp warning card
        self._temp_card = QFrame(self)
        self._temp_card.setProperty("card", "alert-warn")
        self._temp_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        tl = QHBoxLayout(self._temp_card)
        tl.setContentsMargins(14, 12, 12, 12)
        tl.setSpacing(10)
        self._temp_icon = QLabel()
        self._temp_icon.setFixedSize(20, 20)
        tl.addWidget(self._temp_icon, 0, Qt.AlignmentFlag.AlignVCenter)

        t_col = QVBoxLayout()
        t_col.setContentsMargins(0, 0, 0, 0)
        t_col.setSpacing(2)
        t_col.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self._temp_title = QLabel()
        self._temp_title.setWordWrap(True)
        self._temp_title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._temp_desc = QLabel()
        self._temp_desc.setWordWrap(True)
        self._temp_desc.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        t_col.addWidget(self._temp_title)
        t_col.addWidget(self._temp_desc)
        tl.addLayout(t_col, 1)

        self._temp_btn = _OutlinePillButton(t("home.alert.high_temp_dismiss"))
        self._temp_btn.clicked.connect(self._on_dismiss_temp)
        tl.addWidget(self._temp_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._temp_opacity = QGraphicsOpacityEffect(self._temp_card)
        self._temp_card.setGraphicsEffect(self._temp_opacity)
        self._temp_card.hide()
        root.addWidget(self._temp_card)

        # Error alert card
        self._err_card = QFrame(self)
        self._err_card.setProperty("card", "alert-error")
        self._err_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        el = QVBoxLayout(self._err_card)
        el.setContentsMargins(14, 12, 14, 12)
        el.setSpacing(6)

        e_top = QHBoxLayout()
        e_top.setContentsMargins(0, 0, 0, 0)
        e_top.setSpacing(10)
        self._err_icon = QLabel()
        self._err_icon.setFixedSize(20, 20)
        e_top.addWidget(self._err_icon, 0, Qt.AlignmentFlag.AlignVCenter)

        e_col = QVBoxLayout()
        e_col.setContentsMargins(0, 0, 0, 0)
        e_col.setSpacing(2)
        self._err_title = QLabel()
        self._err_title.setWordWrap(True)
        self._err_title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._err_desc = QLabel()
        self._err_desc.setWordWrap(True)
        self._err_desc.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        e_col.addWidget(self._err_title)
        e_col.addWidget(self._err_desc)
        e_top.addLayout(e_col, 1)
        el.addLayout(e_top)

        e_acts = QHBoxLayout()
        e_acts.setContentsMargins(0, 0, 0, 0)
        e_acts.setSpacing(8)
        e_acts.addStretch(1)
        self._err_logs_btn = _OutlinePillButton(t("home.alert.error_view_logs"))
        self._err_logs_btn.clicked.connect(self.view_logs_clicked.emit)
        self._err_close_btn = _OutlinePillButton(t("home.alert.error_dismiss"))
        self._err_close_btn.clicked.connect(self._on_dismiss_error)
        e_acts.addWidget(self._err_logs_btn)
        e_acts.addWidget(self._err_close_btn)
        el.addLayout(e_acts)
        self._err_opacity = QGraphicsOpacityEffect(self._err_card)
        self._err_card.setGraphicsEffect(self._err_opacity)
        self._err_card.hide()
        root.addWidget(self._err_card)

        self._anims: dict[str, list[QPropertyAnimation]] = {}
        self.apply_palette(LIGHT_PALETTE)
        self.hide()

    def _animate_card_in(self, key: str, card: QFrame, eff: QGraphicsOpacityEffect) -> None:
        eff.setOpacity(0.0)
        fade = QPropertyAnimation(eff, b"opacity", self)
        fade.setDuration(240)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        fade.start()

        def _slide() -> None:
            end_pos = card.pos()
            start_pos = QPoint(end_pos.x() + 26, end_pos.y())
            slide = QPropertyAnimation(card, b"pos", self)
            slide.setDuration(240)
            slide.setStartValue(start_pos)
            slide.setEndValue(end_pos)
            slide.setEasingCurve(QEasingCurve.Type.OutCubic)
            slide.start()
            self._anims[key] = [fade, slide]

        self._anims[key] = [fade]
        QTimer.singleShot(0, _slide)

    def _animate_card_out(self, key: str, card: QFrame, eff: QGraphicsOpacityEffect, on_done) -> None:
        if not card.isVisible():
            on_done()
            return
        fade = QPropertyAnimation(eff, b"opacity", self)
        fade.setDuration(170)
        fade.setStartValue(eff.opacity())
        fade.setEndValue(0.0)
        fade.setEasingCurve(QEasingCurve.Type.InCubic)
        fade.finished.connect(on_done)
        fade.start()
        self._anims[key] = [fade]

    def apply_palette(self, p: ThemePalette) -> None:
        self._palette = p
        self._temp_icon.setPixmap(draw_icon_pixmap("thermostat", p.warn, 20))
        self._temp_title.setStyleSheet(f"color: {p.warn}; font-size: 13px; font-weight: 700;")
        self._temp_desc.setStyleSheet(f"color: {p.warn}; font-size: 11.5px;")
        self._temp_btn.set_colors(border=p.warn, text=p.warn)
        self._err_icon.setPixmap(draw_icon_pixmap("error", p.error, 20))
        self._err_title.setStyleSheet(f"color: {p.on_error_container}; font-size: 13px; font-weight: 700;")
        self._err_desc.setStyleSheet(f"color: {p.on_error_container}; font-size: 11.5px;")
        self._err_logs_btn.set_colors(border=p.error, text=p.on_error_container)
        self._err_close_btn.set_colors(border=p.error, text=p.on_error_container)

    def _relayout_stack(self) -> None:
        for w in (self._temp_title, self._temp_desc, self._temp_card, self._err_title, self._err_desc, self._err_card):
            w.updateGeometry()
        if self.layout() is not None:
            self.layout().activate()
        self.adjustSize()

    def is_high_temp_visible(self) -> bool:
        return self._temp_card.isVisible()

    def update_high_temp_text(self, temp_str: str, *, bark_enabled: bool) -> None:
        self._temp_title.setText(t("home.alert.high_temp_title", temp=temp_str))
        desc_key = "home.alert.high_temp_desc_with_bark" if bark_enabled else "home.alert.high_temp_desc_no_bark"
        self._temp_desc.setText(t(desc_key))

    def show_high_temp(self, temp_str: str, *, bark_enabled: bool) -> None:
        self.update_high_temp_text(temp_str, bark_enabled=bark_enabled)
        self._temp_card.show()
        self.show()
        self._relayout_stack()
        self.raise_()
        self._animate_card_in("temp", self._temp_card, self._temp_opacity)

    def show_error(self, reason: str, *, bark_enabled: bool) -> None:
        self._err_title.setText(t("home.alert.error_title", reason=reason))
        desc_key = "home.alert.error_desc_with_bark" if bark_enabled else "home.alert.error_desc_no_bark"
        self._err_desc.setText(t(desc_key))
        self._err_card.show()
        self.show()
        self._relayout_stack()
        self.raise_()
        self._animate_card_in("err", self._err_card, self._err_opacity)

    def _on_dismiss_temp(self) -> None:
        def _finish() -> None:
            self._temp_card.hide()
            self._sync_visibility()
            self.temp_dismissed.emit()

        self._animate_card_out("temp", self._temp_card, self._temp_opacity, _finish)

    def _on_dismiss_error(self) -> None:
        def _finish() -> None:
            self._err_card.hide()
            self._sync_visibility()
            self.error_dismissed.emit()

        self._animate_card_out("err", self._err_card, self._err_opacity, _finish)

    def _sync_visibility(self) -> None:
        if not self._temp_card.isVisible() and not self._err_card.isVisible():
            self.hide()
        else:
            self.adjustSize()


class _WindowControlButton(QAbstractButton):
    """Pure-QPainter Material You circular window caption button (min / max / close)."""

    def __init__(self, kind: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._kind = kind  # "min" | "max" | "close"
        self._hovered = False
        self._pressed = False
        self.setFixedSize(30, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._pressed = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)

        if self._kind == "close":
            if self._pressed:
                bg = QColor("#B91C1C")
                fg = QColor("#FFFFFF")
            elif self._hovered:
                bg = QColor("#DC2626")
                fg = QColor("#FFFFFF")
            else:
                bg = QColor(0, 0, 0, 0)
                fg = QColor("#3F4947")
        else:
            if self._pressed:
                bg = QColor(0, 106, 101, 44)
            elif self._hovered:
                bg = QColor(0, 106, 101, 24)
            else:
                bg = QColor(0, 0, 0, 0)
            fg = QColor("#3F4947")

        if bg.alpha() > 0:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawEllipse(rect)

        pen = QPen(fg, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        cx, cy = w / 2.0, h / 2.0
        if self._kind == "min":
            p.drawLine(QPointF(cx - 5.0, cy + 0.5), QPointF(cx + 5.0, cy + 0.5))
        elif self._kind == "max":
            win = self.window()
            is_max = bool(win is not None and win.isMaximized())
            if is_max:
                p.drawRoundedRect(QRectF(cx - 4.5, cy - 2.5, 7.0, 7.0), 1.4, 1.4)
                path = QPainterPath()
                path.moveTo(cx - 2.0, cy - 2.5)
                path.lineTo(cx - 2.0, cy - 4.5)
                path.lineTo(cx + 4.5, cy - 4.5)
                path.lineTo(cx + 4.5, cy + 2.0)
                path.lineTo(cx + 2.5, cy + 2.0)
                p.drawPath(path)
            else:
                p.drawRoundedRect(QRectF(cx - 4.5, cy - 4.5, 9.0, 9.0), 1.6, 1.6)
        else:  # close
            p.drawLine(QPointF(cx - 4.4, cy - 4.4), QPointF(cx + 4.4, cy + 4.4))
            p.drawLine(QPointF(cx + 4.4, cy - 4.4), QPointF(cx - 4.4, cy + 4.4))
        p.end()


class WindowControlsWidget(QWidget):
    """Compact Material You minimize / maximize / close button group."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        self._min_btn = _WindowControlButton("min", self)
        self._max_btn = _WindowControlButton("max", self)
        self._close_btn = _WindowControlButton("close", self)

        self._min_btn.clicked.connect(self._on_minimize)
        self._max_btn.clicked.connect(self._on_toggle_max)
        self._close_btn.clicked.connect(self._on_close)

        lay.addWidget(self._min_btn)
        lay.addWidget(self._max_btn)
        lay.addWidget(self._close_btn)

    def _on_minimize(self) -> None:
        win = self.window()
        if win is not None:
            win.showMinimized()

    def _on_toggle_max(self) -> None:
        win = self.window()
        if win is None:
            return
        if win.isMaximized():
            win.showNormal()
        else:
            win.showMaximized()
        self._max_btn.update()

    def _on_close(self) -> None:
        win = self.window()
        if win is not None:
            win.close()


class DraggableTitleBar(QFrame):
    """Frameless-window title bar supporting native OS drag-move & double-click maximize."""

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            handle = win.windowHandle() if win is not None else None
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            if win is not None:
                if win.isMaximized():
                    win.showNormal()
                else:
                    win.showMaximized()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)
