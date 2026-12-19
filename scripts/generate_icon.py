"""Generate the multi-resolution Windows .ico brand icon for ShizukuWizard.

Renders the rounded teal Material You badge (#39C5BB -> #006A65) with the
official Google Material Symbols Rounded ``water_drop.svg`` centered inside,
producing crisp anti-aliased frames at 16, 24, 32, 48, 64, 128, and 256 px.
"""

from __future__ import annotations

import os
from io import BytesIO
from pathlib import Path

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SVG_PATH = PROJECT_ROOT / "src" / "shizuku_wizard" / "gui" / "assets" / "icons" / "water_drop.svg"
OUT_ICO = PROJECT_ROOT / "src" / "shizuku_wizard" / "gui" / "assets" / "shizuku_wizard.ico"
ICON_SIZES = [16, 24, 32, 48, 64, 128, 256]


def render_badge_rgba(size: int) -> Image.Image:
    """Render one crisp RGBA frame at ``size x size`` using Qt vector painting."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])

    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    pad = size * 0.04
    box = QRectF(pad, pad, size - 2 * pad, size - 2 * pad)
    radius = box.width() * 0.28

    path = QPainterPath()
    path.addRoundedRect(box, radius, radius)

    grad = QLinearGradient(QPointF(box.left(), box.top()), QPointF(box.right(), box.bottom()))
    grad.setColorAt(0.0, QColor("#39C5BB"))
    grad.setColorAt(1.0, QColor("#006A65"))
    p.fillPath(path, grad)

    # Render official white water_drop SVG centered at ~58% of badge size
    drop_size = int(round(box.width() * 0.60))
    drop_img = QImage(drop_size, drop_size, QImage.Format.Format_ARGB32_Premultiplied)
    drop_img.fill(Qt.GlobalColor.transparent)
    dp = QPainter(drop_img)
    dp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    dp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer = QSvgRenderer(str(SVG_PATH))
    renderer.render(dp, QRectF(0, 0, drop_size, drop_size))
    dp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    dp.fillRect(0, 0, drop_size, drop_size, QColor("#FFFFFF"))
    dp.end()

    ox = (size - drop_size) / 2.0
    oy = (size - drop_size) / 2.0
    p.drawImage(QPointF(ox, oy), drop_img)
    p.end()

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return Image.open(BytesIO(bytes(buf.data()))).convert("RGBA")


def build_ico(output: Path = OUT_ICO) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    # Render from 512px master + native small frames for crispness at every DPI
    master = render_badge_rgba(256)
    frames = [render_badge_rgba(s) for s in ICON_SIZES[:-1]]
    master.save(
        output,
        format="ICO",
        sizes=[(s, s) for s in ICON_SIZES],
        append_images=frames,
    )
    return output


if __name__ == "__main__":
    out = build_ico()
    print(f"Generated {out} ({out.stat().st_size} bytes)")
