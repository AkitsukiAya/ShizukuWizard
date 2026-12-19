"""Official Google Material Symbols Rounded SVG renderer (offline, zero webviews)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

ICONS_DIR = Path(__file__).resolve().parent / "assets" / "icons"
_RENDERER_CACHE: dict[str, QSvgRenderer] = {}


def _get_renderer(name: str) -> QSvgRenderer | None:
    if name in _RENDERER_CACHE:
        return _RENDERER_CACHE[name]
    svg_path = ICONS_DIR / f"{name}.svg"
    if not svg_path.is_file():
        return None
    renderer = QSvgRenderer(str(svg_path))
    if not renderer.isValid():
        return None
    _RENDERER_CACHE[name] = renderer
    return renderer


def draw_icon_pixmap(name: str, color: str, size: int = 20) -> QPixmap:
    """Render an official Google Material Symbols Rounded SVG tinted to ``color`` at 2x HiDPI."""
    scale = 2
    px = QPixmap(size * scale, size * scale)
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(scale)

    renderer = _get_renderer(name)
    if renderer is None:
        return px

    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(p, QRectF(0, 0, size, size))
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(0, 0, size, size, QColor(color))
    p.end()
    return px


def make_icon(name: str, color: str, size: int = 18) -> QIcon:
    return QIcon(draw_icon_pixmap(name, color, size))
