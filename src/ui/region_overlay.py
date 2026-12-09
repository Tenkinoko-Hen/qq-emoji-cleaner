"""Fullscreen translucent overlay to select QQNT emoji panel rect or anchor point."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Literal

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from src.automation.win_input import PhysicalRect, ensure_dpi_aware


def _get_cursor_physical_pos() -> tuple[int, int]:
    """Read exact Windows physical cursor coordinates matching mss & SetCursorPos."""
    ensure_dpi_aware()
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


class RegionOverlay(QWidget):
    """Translucent desktop overlay for dragging a screen rectangle or picking a point."""

    rect_selected = Signal(object)  # emits PhysicalRect
    point_selected = Signal(int, int)  # emits physical (x, y)
    cancelled = Signal()

    def __init__(self, mode: Literal["rect", "point"] = "rect", parent=None) -> None:
        super().__init__(parent)
        self.mode = mode
        self._dragging = False
        self._qt_start = QPoint()
        self._qt_end = QPoint()
        self._phys_start = (0, 0)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        # Span across all screens in logical desktop coordinates
        virtual_rect = QRect()
        for scr in QGuiApplication.screens():
            virtual_rect = virtual_rect.united(scr.geometry())
        if virtual_rect.isValid():
            self.setGeometry(virtual_rect)
        self.setMouseTracking(True)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(12, 14, 20, 115))

        banner = (
            "请按住左键框选【QQ 收藏表情面板内部 6 列图标区域】（右键或按 Esc 取消）"
            if self.mode == "rect"
            else "请左键点击【第 1 张要开始连续清理的表情】作为起点（右键或按 Esc 取消）"
        )
        painter.setPen(QColor("#FFFFFF"))
        font = painter.font()
        font.setPointSize(13)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRect(0, 28, self.width(), 40), Qt.AlignmentFlag.AlignCenter, banner)

        if self.mode == "rect" and self._dragging:
            sel = QRect(self._qt_start, self._qt_end).normalized()
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(sel, Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.setPen(QPen(QColor("#3B82F6"), 2.5))
            painter.drawRect(sel)

            dim = f"{sel.width()} × {sel.height()}"
            painter.setPen(QColor("#93C5FD"))
            painter.drawText(sel.left() + 6, max(20, sel.top() - 8), dim)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
            self.close()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return

        phys_x, phys_y = _get_cursor_physical_pos()
        if self.mode == "point":
            self.point_selected.emit(phys_x, phys_y)
            self.close()
            return

        self._dragging = True
        self._qt_start = event.position().toPoint()
        self._qt_end = self._qt_start
        self._phys_start = (phys_x, phys_y)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._qt_end = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self.mode == "rect" and self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            phys_end = _get_cursor_physical_pos()
            x1 = min(self._phys_start[0], phys_end[0])
            y1 = min(self._phys_start[1], phys_end[1])
            x2 = max(self._phys_start[0], phys_end[0])
            y2 = max(self._phys_start[1], phys_end[1])
            w = x2 - x1
            h = y2 - y1
            if w >= 60 and h >= 60:
                self.rect_selected.emit(PhysicalRect(x=x1, y=y1, width=w, height=h))
            else:
                self.cancelled.emit()
            self.close()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            self.close()
            return
        super().keyPressEvent(event)
