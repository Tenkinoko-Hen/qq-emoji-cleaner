"""Pure QPainter crisp vector line icons (24x24 logical grid rendered at 2x DPR)."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


@lru_cache(maxsize=256)
def make_pixmap(name: str, color: str, size: int = 18) -> QPixmap:
    """Render a crisp 2x-DPR monochrome vector icon into a QPixmap."""
    dpr = 2
    px = size * dpr
    pm = QPixmap(px, px)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    # Map 24x24 design grid to logical `size`
    scale = size / 24.0
    painter.scale(scale, scale)

    col = QColor(color)
    pen = QPen(col, 1.85, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if name == "logo":
        # Rounded cube/card with sparkle
        painter.drawRoundedRect(QRectF(3.5, 3.5, 17, 17), 4.5, 4.5)
        painter.drawEllipse(QPointF(9.5, 10.5), 1.0, 1.0)
        painter.drawEllipse(QPointF(14.5, 10.5), 1.0, 1.0)
        p = QPainterPath()
        p.moveTo(8.5, 14.5)
        p.quadTo(12.0, 17.5, 15.5, 14.5)
        painter.drawPath(p)
    elif name == "grid":
        painter.drawRoundedRect(QRectF(3.5, 3.5, 7.2, 7.2), 1.8, 1.8)
        painter.drawRoundedRect(QRectF(13.3, 3.5, 7.2, 7.2), 1.8, 1.8)
        painter.drawRoundedRect(QRectF(3.5, 13.3, 7.2, 7.2), 1.8, 1.8)
        painter.drawRoundedRect(QRectF(13.3, 13.3, 7.2, 7.2), 1.8, 1.8)
    elif name == "dedup":
        painter.drawRoundedRect(QRectF(3.5, 6.5, 11, 13.5), 2.2, 2.2)
        p = QPainterPath()
        p.moveTo(8.5, 6.5)
        p.lineTo(8.5, 4.5)
        p.quadTo(8.5, 3.5, 9.5, 3.5)
        p.lineTo(18.5, 3.5)
        p.quadTo(19.5, 3.5, 19.5, 4.5)
        p.lineTo(19.5, 15.5)
        p.quadTo(19.5, 16.5, 18.5, 16.5)
        p.lineTo(14.5, 16.5)
        painter.drawPath(p)
    elif name == "vault":
        p = QPainterPath()
        p.moveTo(3.5, 6.5)
        p.lineTo(3.5, 18.0)
        p.quadTo(3.5, 19.5, 5.0, 19.5)
        p.lineTo(19.0, 19.5)
        p.quadTo(20.5, 19.5, 20.5, 18.0)
        p.lineTo(20.5, 9.0)
        p.quadTo(20.5, 7.5, 19.0, 7.5)
        p.lineTo(11.5, 7.5)
        p.lineTo(9.5, 5.0)
        p.lineTo(5.0, 5.0)
        p.quadTo(3.5, 5.0, 3.5, 6.5)
        painter.drawPath(p)
    elif name == "folder":
        p = QPainterPath()
        p.moveTo(3.5, 6.5)
        p.lineTo(3.5, 18.0)
        p.quadTo(3.5, 19.2, 4.8, 19.2)
        p.lineTo(19.2, 19.2)
        p.quadTo(20.5, 19.2, 20.5, 18.0)
        p.lineTo(20.5, 9.2)
        p.quadTo(20.5, 8.0, 19.2, 8.0)
        p.lineTo(11.5, 8.0)
        p.lineTo(9.5, 5.2)
        p.lineTo(4.8, 5.2)
        p.quadTo(3.5, 5.2, 3.5, 6.5)
        painter.drawPath(p)
    elif name == "search":
        painter.drawEllipse(QPointF(10.5, 10.5), 6.0, 6.0)
        painter.drawLine(QPointF(15.0, 15.0), QPointF(20.0, 20.0))
    elif name == "refresh":
        p = QPainterPath()
        p.arcMoveTo(4.5, 4.5, 15.0, 15.0, 35)
        p.arcTo(4.5, 4.5, 15.0, 15.0, 35, 275)
        painter.drawPath(p)
        painter.drawLine(QPointF(18.5, 4.5), QPointF(18.5, 8.8))
        painter.drawLine(QPointF(14.5, 8.8), QPointF(18.5, 8.8))
    elif name == "download":
        painter.drawLine(QPointF(12.0, 4.0), QPointF(12.0, 15.5))
        painter.drawLine(QPointF(7.8, 11.5), QPointF(12.0, 15.8))
        painter.drawLine(QPointF(16.2, 11.5), QPointF(12.0, 15.8))
        p = QPainterPath()
        p.moveTo(4.5, 16.5)
        p.lineTo(4.5, 19.0)
        p.quadTo(4.5, 20.0, 5.5, 20.0)
        p.lineTo(18.5, 20.0)
        p.quadTo(19.5, 20.0, 19.5, 19.0)
        p.lineTo(19.5, 16.5)
        painter.drawPath(p)
    elif name == "clipboard":
        painter.drawRoundedRect(QRectF(5.5, 5.5, 13.0, 15.5), 2.2, 2.2)
        painter.drawRoundedRect(QRectF(9.0, 3.2, 6.0, 3.5), 1.2, 1.2)
    elif name == "trash":
        painter.drawLine(QPointF(4.5, 6.8), QPointF(19.5, 6.8))
        painter.drawLine(QPointF(9.5, 4.0), QPointF(14.5, 4.0))
        painter.drawRoundedRect(QRectF(6.2, 6.8, 11.6, 13.5), 2.0, 2.0)
        painter.drawLine(QPointF(10.0, 10.5), QPointF(10.0, 16.8))
        painter.drawLine(QPointF(14.0, 10.5), QPointF(14.0, 16.8))
    elif name == "check":
        painter.drawLine(QPointF(5.0, 12.5), QPointF(10.0, 17.2))
        painter.drawLine(QPointF(10.0, 17.2), QPointF(19.0, 7.2))
    elif name == "close":
        painter.drawLine(QPointF(6.0, 6.0), QPointF(18.0, 18.0))
        painter.drawLine(QPointF(18.0, 6.0), QPointF(6.0, 18.0))
    elif name == "play":
        p = QPainterPath()
        p.moveTo(7.5, 5.5)
        p.lineTo(18.5, 12.0)
        p.lineTo(7.5, 18.5)
        p.closeSubpath()
        painter.setBrush(col)
        painter.drawPath(p)
    elif name == "stop":
        painter.setBrush(col)
        painter.drawRoundedRect(QRectF(6.0, 6.0, 12.0, 12.0), 2.2, 2.2)
    elif name == "crosshair":
        painter.drawEllipse(QPointF(12.0, 12.0), 6.8, 6.8)
        painter.drawLine(QPointF(12.0, 2.8), QPointF(12.0, 6.5))
        painter.drawLine(QPointF(12.0, 17.5), QPointF(12.0, 21.2))
        painter.drawLine(QPointF(2.8, 12.0), QPointF(6.5, 12.0))
        painter.drawLine(QPointF(17.5, 12.0), QPointF(21.2, 12.0))
        painter.drawEllipse(QPointF(12.0, 12.0), 1.6, 1.6)
    elif name == "sun":
        painter.drawEllipse(QPointF(12.0, 12.0), 4.2, 4.2)
        for dx, dy in ((0, -8), (0, 8), (-8, 0), (8, 0), (-5.6, -5.6), (5.6, -5.6), (-5.6, 5.6), (5.6, 5.6)):
            painter.drawLine(QPointF(12 + dx * 0.78, 12 + dy * 0.78), QPointF(12 + dx, 12 + dy))
    elif name == "moon":
        p = QPainterPath()
        p.moveTo(15.5, 4.5)
        p.cubicTo(10.0, 5.2, 6.5, 9.8, 7.2, 14.8)
        p.cubicTo(7.8, 18.8, 11.8, 20.8, 16.5, 19.6)
        p.cubicTo(12.2, 19.0, 10.5, 14.5, 11.8, 10.2)
        p.cubicTo(12.5, 7.8, 13.8, 5.8, 15.5, 4.5)
        painter.drawPath(p)
    elif name == "sliders":
        painter.drawLine(QPointF(4.0, 7.0), QPointF(20.0, 7.0))
        painter.drawLine(QPointF(4.0, 12.0), QPointF(20.0, 12.0))
        painter.drawLine(QPointF(4.0, 17.0), QPointF(20.0, 17.0))
        painter.setBrush(col)
        painter.drawEllipse(QPointF(9.0, 7.0), 2.0, 2.0)
        painter.drawEllipse(QPointF(15.5, 12.0), 2.0, 2.0)
        painter.drawEllipse(QPointF(10.5, 17.0), 2.0, 2.0)
    elif name == "plus":
        painter.drawLine(QPointF(12.0, 5.0), QPointF(12.0, 19.0))
        painter.drawLine(QPointF(5.0, 12.0), QPointF(19.0, 12.0))
    elif name == "zoom":
        painter.drawEllipse(QPointF(10.5, 10.5), 5.8, 5.8)
        painter.drawLine(QPointF(14.8, 14.8), QPointF(19.8, 19.8))
        painter.drawLine(QPointF(8.2, 10.5), QPointF(12.8, 10.5))
        painter.drawLine(QPointF(10.5, 8.2), QPointF(10.5, 12.8))
    elif name == "bolt":
        p = QPainterPath()
        p.moveTo(13.2, 3.5)
        p.lineTo(6.2, 13.0)
        p.lineTo(11.5, 13.0)
        p.lineTo(10.5, 20.5)
        p.lineTo(17.8, 11.0)
        p.lineTo(12.5, 11.0)
        p.closeSubpath()
        painter.drawPath(p)
    elif name == "chevron_right":
        painter.drawLine(QPointF(9.0, 6.0), QPointF(15.5, 12.0))
        painter.drawLine(QPointF(15.5, 12.0), QPointF(9.0, 18.0))
    elif name == "archive":
        painter.drawRoundedRect(QRectF(3.5, 4.5, 17.0, 4.2), 1.4, 1.4)
        painter.drawRoundedRect(QRectF(4.8, 8.7, 14.4, 11.3), 1.8, 1.8)
        painter.drawLine(QPointF(9.8, 13.0), QPointF(14.2, 13.0))
    elif name == "restore":
        p = QPainterPath()
        p.arcMoveTo(4.5, 5.0, 14.5, 14.5, 145)
        p.arcTo(4.5, 5.0, 14.5, 14.5, 145, -260)
        painter.drawPath(p)
        painter.drawLine(QPointF(5.0, 4.8), QPointF(5.0, 9.2))
        painter.drawLine(QPointF(5.0, 9.2), QPointF(9.4, 9.2))
    elif name == "info":
        painter.drawEllipse(QPointF(12.0, 12.0), 8.2, 8.2)
        painter.drawLine(QPointF(12.0, 11.0), QPointF(12.0, 16.0))
        painter.drawEllipse(QPointF(12.0, 8.0), 0.7, 0.7)
    else:
        painter.drawEllipse(QPointF(12.0, 12.0), 6.0, 6.0)

    painter.end()
    return pm


def make_icon(name: str, color: str, size: int = 18) -> QIcon:
    """Return a QIcon wrapping a crisp 2x-DPR vector pixmap."""
    return QIcon(make_pixmap(name, color, size))
