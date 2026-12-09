"""Agent-style execution overlay: breathing edge aura, cursor action pill, and bottom control dock.

All overlay widgets avoid WA_TranslucentBackground and instead combine QRegion masks with
setWindowOpacity + Win32 SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE = 0x11) so they stay
100% visible to the user, never steal focus from QQNT, and remain invisible to mss captures.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
from dataclasses import dataclass
import math
import re

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPen,
    QRegion,
    QScreen,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.automation.win_input import PhysicalRect

WDA_EXCLUDEFROMCAPTURE = 0x00000011
GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TRANSPARENT = 0x00000020

try:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
    _user32.SetWindowDisplayAffinity.restype = wt.BOOL
except Exception:
    _user32 = None


@dataclass(slots=True, frozen=True)
class ModePalette:
    """Color palette for an execution mode."""

    edge_primary: str
    edge_secondary: str
    subtext: str
    progress: str
    dot: str


MODE_PALETTES: dict[str, ModePalette] = {
    "real": ModePalette(
        edge_primary="#38BDF8",
        edge_secondary="#3B82F6",
        subtext="#7DD3FC",
        progress="#3B82F6",
        dot="#3B82F6",
    ),
    "dry_run": ModePalette(
        edge_primary="#FBBF24",
        edge_secondary="#F59E0B",
        subtext="#FDE68A",
        progress="#F59E0B",
        dot="#F59E0B",
    ),
    "warmup": ModePalette(
        edge_primary="#34D399",
        edge_secondary="#10B981",
        subtext="#6EE7B7",
        progress="#10B981",
        dot="#10B981",
    ),
    "paused": ModePalette(
        edge_primary="#94A3B8",
        edge_secondary="#64748B",
        subtext="#CBD5E1",
        progress="#94A3B8",
        dot="#F59E0B",
    ),
}

_NOISE_PREFIX_RE = re.compile(r"^[^\w\u4e00-\u9fff\[\(「『【]+")


def _clean_hint_text(text: str, max_len: int = 40) -> str:
    cleaned = _NOISE_PREFIX_RE.sub("", text).strip()
    if not cleaned:
        cleaned = text.strip()
    return cleaned if len(cleaned) <= max_len else cleaned[: max_len - 3] + "..."


def exclude_window_from_capture(widget: QWidget) -> bool:
    """Apply WDA_EXCLUDEFROMCAPTURE so screen captures (mss) never see this overlay widget."""
    if _user32 is None:
        return False
    try:
        hwnd = int(widget.winId())
        if hwnd == 0:
            return False
        ok = _user32.SetWindowDisplayAffinity(wt.HWND(hwnd), wt.DWORD(WDA_EXCLUDEFROMCAPTURE))
        return bool(ok)
    except Exception:
        return False


def apply_no_activate_style(widget: QWidget, click_through: bool = False) -> None:
    """Ensure Win32 WS_EX_NOACTIVATE (and optionally WS_EX_TRANSPARENT) is set on HWND."""
    if _user32 is None:
        return
    try:
        hwnd = int(widget.winId())
        if hwnd == 0:
            return
        cur = int(_user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
        new_style = cur | WS_EX_NOACTIVATE
        if click_through:
            new_style |= WS_EX_TRANSPARENT
        if new_style != cur:
            _user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
    except Exception:
        pass


def _rounded_rect_region(w: int, h: int, r: int) -> QRegion:
    """Build a crisp rounded-rectangle QRegion without jagged polygon quantization."""
    w = max(2, int(w))
    h = max(2, int(h))
    r = max(0, min(int(r), w // 2, h // 2))
    if r <= 0:
        return QRegion(0, 0, w, h)
    d = r * 2
    reg = QRegion(r, 0, w - d, h)
    reg = reg.united(QRegion(0, r, w, h - d))
    reg = reg.united(QRegion(0, 0, d, d, QRegion.RegionType.Ellipse))
    reg = reg.united(QRegion(w - d, 0, d, d, QRegion.RegionType.Ellipse))
    reg = reg.united(QRegion(0, h - d, d, d, QRegion.RegionType.Ellipse))
    reg = reg.united(QRegion(w - d, h - d, d, d, QRegion.RegionType.Ellipse))
    return reg


def _find_target_screen(
    panel_rect: PhysicalRect | None,
    anchor_point: tuple[int, int] | None,
) -> QScreen | None:
    """Locate the QScreen corresponding to panel_rect or anchor_point physical pixels."""
    pt: tuple[int, int] | None = None
    if panel_rect is not None:
        pt = panel_rect.center
    elif anchor_point is not None:
        pt = anchor_point

    if pt is not None:
        px, py = pt
        for scr in QGuiApplication.screens():
            dpr = scr.devicePixelRatio() or 1.0
            geo = scr.geometry()
            lx = int(round(geo.x() * dpr))
            ly = int(round(geo.y() * dpr))
            lw = int(round(geo.width() * dpr))
            lh = int(round(geo.height() * dpr))
            if lx <= px < lx + lw and ly <= py < ly + lh:
                return scr

    scr = QGuiApplication.screenAt(QCursor.pos())
    return scr or QGuiApplication.primaryScreen()


def _physical_rect_to_logical(rect: PhysicalRect, screen: QScreen | None) -> QRect:
    """Convert physical device coordinates into Qt logical coordinates."""
    dpr = screen.devicePixelRatio() if screen is not None and screen.devicePixelRatio() > 0 else 1.0
    x = int(round(rect.x / dpr))
    y = int(round(rect.y / dpr))
    w = max(20, int(round(rect.width / dpr)))
    h = max(20, int(round(rect.height / dpr)))
    return QRect(x, y, w, h)


class _GlowRingWidget(QWidget):
    """Click-through hollow rectangle ring excluded from screen capture."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._c1 = QColor("#38BDF8")
        self._c2 = QColor("#3B82F6")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )

    def configure(self, rect: QRect, thickness: int, c1: str, c2: str) -> None:
        self._c1 = QColor(c1)
        self._c2 = QColor(c2)
        self.setGeometry(rect)
        w = max(4, rect.width())
        h = max(4, rect.height())
        t = max(1, min(thickness, w // 3, h // 3))
        outer = QRegion(0, 0, w, h)
        inner = QRegion(t, t, max(1, w - 2 * t), max(1, h - 2 * t))
        self.setMask(outer.subtracted(inner))
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        grad = QLinearGradient(0, 0, self.width(), self.height())
        grad.setColorAt(0.0, self._c1)
        grad.setColorAt(0.5, self._c2)
        grad.setColorAt(1.0, self._c1)
        painter.fillRect(self.rect(), grad)


class AgentGlowOverlay(QObject):
    """Manages 3 concentric screen-edge breathing neon rings + optional QQ panel bracket."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rings = [_GlowRingWidget(), _GlowRingWidget(), _GlowRingWidget()]
        self._bracket = _GlowRingWidget()
        self._has_bracket = False
        self._mode_key = "real"
        self._paused = False
        self._phase = 0.0
        self._all_excluded = False

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._on_tick)

    @property
    def all_excluded(self) -> bool:
        return self._all_excluded

    def start(
        self,
        screen: QScreen | None,
        mode_key: str,
        panel_rect: PhysicalRect | None = None,
    ) -> None:
        self._mode_key = mode_key if mode_key in MODE_PALETTES else "real"
        self._paused = False
        self._phase = 0.0

        pal = MODE_PALETTES[self._mode_key]
        geo = screen.geometry() if screen is not None else QRect(0, 0, 1920, 1080)

        specs = [
            (geo, 26, 0.19),
            (geo, 12, 0.40),
            (geo, 3, 0.88),
        ]
        excluded_ok = True
        for ring, (r, thick, op) in zip(self._rings, specs):
            ring.configure(r, thick, pal.edge_primary, pal.edge_secondary)
            ring.setWindowOpacity(op)
            ring.show()
            ring.raise_()
            ok = exclude_window_from_capture(ring)
            apply_no_activate_style(ring, click_through=True)
            if not ok:
                ring.hide()
                excluded_ok = False

        if panel_rect is not None:
            lrect = _physical_rect_to_logical(panel_rect, screen)
            brect = lrect.adjusted(-5, -5, 5, 5)
            self._bracket.configure(brect, 3, pal.edge_primary, pal.edge_secondary)
            self._bracket.setWindowOpacity(0.85)
            self._bracket.show()
            self._bracket.raise_()
            ok_b = exclude_window_from_capture(self._bracket)
            apply_no_activate_style(self._bracket, click_through=True)
            if not ok_b:
                self._bracket.hide()
                excluded_ok = False
                self._has_bracket = False
            else:
                self._has_bracket = True
        else:
            self._has_bracket = False
            self._bracket.hide()

        self._all_excluded = excluded_ok
        if excluded_ok:
            self._timer.start()

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        pal = MODE_PALETTES["paused" if paused else self._mode_key]
        for ring, thick, op in zip(self._rings, (26, 12, 3), (0.08, 0.18, 0.40)):
            if ring.isVisible():
                ring.configure(ring.geometry(), thick, pal.edge_primary, pal.edge_secondary)
                if paused:
                    ring.setWindowOpacity(op)
        if self._has_bracket and self._bracket.isVisible():
            self._bracket.configure(self._bracket.geometry(), 3, pal.edge_primary, pal.edge_secondary)
            if paused:
                self._bracket.setWindowOpacity(0.35)

    def stop(self) -> None:
        self._timer.stop()
        for ring in self._rings:
            ring.hide()
        self._bracket.hide()
        self._has_bracket = False

    def _on_tick(self) -> None:
        if self._paused:
            return
        self._phase += 0.105
        s = 0.5 + 0.5 * math.sin(self._phase)
        self._rings[0].setWindowOpacity(0.14 + 0.10 * s)
        self._rings[1].setWindowOpacity(0.32 + 0.16 * s)
        self._rings[2].setWindowOpacity(0.78 + 0.18 * s)
        if self._has_bracket and self._bracket.isVisible():
            self._bracket.setWindowOpacity(0.70 + 0.25 * s)


class CursorActionTag(QWidget):
    """Floating white action pill tracking the mouse cursor without capturing clicks."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._text = "准备接管控制..."
        self._dot_color = QColor("#3B82F6")
        self._font = QFont("Microsoft YaHei UI", 9)
        self._font.setPixelSize(12)
        self._font.setWeight(QFont.Weight.DemiBold)
        self._excluded = False
        self._screen: QScreen | None = None

        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowOpacity(0.96)

        self._follow_timer = QTimer(self)
        self._follow_timer.setInterval(25)
        self._follow_timer.timeout.connect(self._update_position)
        self._resize_to_text()

    @property
    def capture_excluded(self) -> bool:
        return self._excluded

    def _resize_to_text(self) -> None:
        fm = QFontMetrics(self._font)
        tw = fm.horizontalAdvance(self._text)
        w = max(96, min(320, 12 + 8 + 7 + tw + 12))
        h = 28
        if self.size() != QSize(w, h):
            self.setFixedSize(w, h)
            self.setMask(_rounded_rect_region(w, h, 14))
        self.update()

    def start(self, screen: QScreen | None, text: str, dot_color: str) -> None:
        self._screen = screen
        self.set_hint(text, dot_color)
        self._update_position()
        self.show()
        self.raise_()
        self._excluded = exclude_window_from_capture(self)
        apply_no_activate_style(self, click_through=True)
        if not self._excluded:
            self.hide()
            return
        self._follow_timer.start()

    def set_hint(self, text: str, dot_color: str | None = None) -> None:
        self._text = _clean_hint_text(text, max_len=30)
        if dot_color is not None:
            self._dot_color = QColor(dot_color)
        self._resize_to_text()

    def stop(self) -> None:
        self._follow_timer.stop()
        self.hide()

    def _update_position(self) -> None:
        pos = QCursor.pos()
        scr = QGuiApplication.screenAt(pos) or self._screen or QGuiApplication.primaryScreen()
        tx = pos.x() + 18
        ty = pos.y() + 18
        if scr is not None:
            geo = scr.availableGeometry()
            if tx + self.width() > geo.right() - 6:
                tx = pos.x() - self.width() - 14
            if ty + self.height() > geo.bottom() - 6:
                ty = pos.y() - self.height() - 14
            tx = max(geo.left() + 4, tx)
            ty = max(geo.top() + 4, ty)
        self.move(tx, ty)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        painter.setBrush(QColor("#FFFFFF"))
        painter.setPen(QPen(QColor("#CBD5E1"), 1.3))
        painter.drawRoundedRect(rect, 13.0, 13.0)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._dot_color)
        painter.drawEllipse(QRectF(11.0, (self.height() - 7.0) / 2.0, 7.0, 7.0))

        painter.setFont(self._font)
        painter.setPen(QColor("#0F172A"))
        text_rect = QRect(24, 0, self.width() - 34, self.height())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._text)


class _OrbitSpinner(QWidget):
    """Minimal 8-dot orbit spinner (or crisp 2-bar pause mark when paused)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(22, 22)
        self._step = 0
        self._paused = False
        self._color = QColor("#E2E8F0")
        self._timer = QTimer(self)
        self._timer.setInterval(85)
        self._timer.timeout.connect(self._advance)

    def start(self, color: str) -> None:
        self._color = QColor(color)
        self._paused = False
        self._timer.start()
        self.update()

    def set_paused(self, paused: bool, color: str) -> None:
        self._paused = paused
        self._color = QColor(color)
        if paused:
            self._timer.stop()
        else:
            self._timer.start()
        self.update()

    def stop(self) -> None:
        self._timer.stop()

    def _advance(self) -> None:
        self._step = (self._step + 1) % 8
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        if self._paused:
            painter.setBrush(QColor("#FBBF24"))
            painter.drawRoundedRect(QRectF(5.0, 5.0, 4.0, 12.0), 1.5, 1.5)
            painter.drawRoundedRect(QRectF(13.0, 5.0, 4.0, 12.0), 1.5, 1.5)
            return

        cx = self.width() / 2.0
        cy = self.height() / 2.0
        radius = 7.2
        for i in range(8):
            angle = (i * math.pi / 4.0) - math.pi / 2.0
            dist = (self._step - i) % 8
            alpha = max(55, 255 - dist * 28)
            col = QColor(self._color)
            col.setAlpha(alpha)
            painter.setBrush(col)
            dot_r = 2.0 if dist <= 1 else 1.55
            dx = cx + radius * math.cos(angle) - dot_r
            dy = cy + radius * math.sin(angle) - dot_r
            painter.drawEllipse(QRectF(dx, dy, dot_r * 2.0, dot_r * 2.0))


class AgentControlDock(QWidget):
    """Draggable bottom-center dark floating capsule with 接管/继续 & 停止任务 buttons."""

    pause_toggled = Signal(bool)
    stop_clicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._title = "QQ 表情管家"
        self._done = 0
        self._total = 0
        self._paused = False
        self._mode_key = "real"
        self._indeterminate_offset = 0.0
        self._drag_offset: QPoint | None = None
        self._excluded = False

        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setFixedSize(464, 60)
        self.setMask(_rounded_rect_region(464, 60, 16))
        self.setWindowOpacity(0.95)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(24, 8, 12, 10)
        lay.setSpacing(10)

        self.spinner = _OrbitSpinner(self)
        lay.addWidget(self.spinner)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        self.title_lbl = QLabel("QQ 表情管家")
        self.title_lbl.setStyleSheet(
            "color: #F8FAFC; font-family: 'Microsoft YaHei UI'; font-size: 12.5px; "
            "font-weight: 700; background: transparent; border: none;"
        )
        text_col.addWidget(self.title_lbl)

        self.sub_lbl = QLabel("Agent 正在控制 · 按 Esc 随时急停")
        self.sub_lbl.setStyleSheet(
            "color: #7DD3FC; font-family: 'Microsoft YaHei UI'; font-size: 11px; "
            "font-weight: 500; background: transparent; border: none;"
        )
        text_col.addWidget(self.sub_lbl)
        lay.addLayout(text_col, stretch=1)

        self.takeover_btn = QPushButton("接管")
        self.takeover_btn.setFixedHeight(32)
        self.takeover_btn.setMinimumWidth(62)
        self.takeover_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.takeover_btn.clicked.connect(self._on_takeover_clicked)
        lay.addWidget(self.takeover_btn)

        self.stop_btn = QPushButton("停止任务")
        self.stop_btn.setFixedHeight(32)
        self.stop_btn.setMinimumWidth(78)
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.setStyleSheet(
            "QPushButton { background-color: #3D1F25; color: #FCA5A5; "
            "border: 1px solid #7F1D1D; border-radius: 8px; padding: 0 11px; "
            "font-family: 'Microsoft YaHei UI'; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background-color: #7F1D1D; color: #FFFFFF; }"
        )
        self.stop_btn.clicked.connect(self.stop_clicked.emit)
        lay.addWidget(self.stop_btn)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(45)
        self._pulse_timer.timeout.connect(self._on_progress_pulse)

        self._sync_pause_visuals()

    @property
    def capture_excluded(self) -> bool:
        return self._excluded

    def _palette(self) -> ModePalette:
        if self._paused:
            return MODE_PALETTES["paused"]
        return MODE_PALETTES.get(self._mode_key, MODE_PALETTES["real"])

    def _sync_title(self) -> None:
        if self._total > 0:
            self.title_lbl.setText(f"{self._title} ({self._done}/{self._total})")
        else:
            self.title_lbl.setText(self._title)

    def _sync_pause_visuals(self) -> None:
        pal = self._palette()
        self.sub_lbl.setStyleSheet(
            f"color: {pal.subtext}; font-family: 'Microsoft YaHei UI'; font-size: 11px; "
            "font-weight: 500; background: transparent; border: none;"
        )
        if self._paused:
            self.takeover_btn.setText("继续")
            self.takeover_btn.setStyleSheet(
                "QPushButton { background-color: #2563EB; color: #FFFFFF; border: none; "
                "border-radius: 8px; padding: 0 12px; font-family: 'Microsoft YaHei UI'; "
                "font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { background-color: #3B82F6; }"
            )
            self.sub_lbl.setText("已暂停 · 您已接管鼠标（点「继续」恢复）")
            self.spinner.set_paused(True, pal.progress)
        else:
            self.takeover_btn.setText("接管")
            self.takeover_btn.setStyleSheet(
                "QPushButton { background-color: #2A3140; color: #E2E8F0; "
                "border: 1px solid #3B4457; border-radius: 8px; padding: 0 12px; "
                "font-family: 'Microsoft YaHei UI'; font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { background-color: #364054; color: #FFFFFF; }"
            )
            self.spinner.set_paused(False, pal.edge_primary)
        self.update()

    def start(self, title: str, mode_key: str, screen: QScreen | None) -> None:
        self._title = title
        self._mode_key = mode_key if mode_key in MODE_PALETTES else "real"
        self._done = 0
        self._total = 0
        self._paused = False
        self._sync_title()
        self._sync_pause_visuals()
        self.sub_lbl.setText("Agent 正在控制 · 随时可点「接管」或按 Esc")
        self.show_bottom_center(screen)
        self.spinner.start(self._palette().edge_primary)
        self._pulse_timer.start()

    def show_bottom_center(self, screen: QScreen | None) -> None:
        scr = screen or QGuiApplication.primaryScreen()
        if scr is not None:
            geo = scr.availableGeometry()
            x = geo.left() + (geo.width() - self.width()) // 2
            y = geo.bottom() - self.height() - 28
            self.move(x, y)
        self.show()
        self.raise_()
        self._excluded = exclude_window_from_capture(self)
        apply_no_activate_style(self, click_through=False)

    def set_status(self, text: str) -> None:
        if self._paused:
            return
        self.sub_lbl.setText(_clean_hint_text(text, max_len=36))

    def set_progress(self, done: int, total: int) -> None:
        self._done = max(0, done)
        self._total = max(0, total)
        self._sync_title()
        self.update()

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        self._sync_pause_visuals()

    def stop(self) -> None:
        self._pulse_timer.stop()
        self.spinner.stop()
        self.hide()

    def _on_takeover_clicked(self) -> None:
        new_paused = not self._paused
        self.set_paused(new_paused)
        self.pause_toggled.emit(new_paused)

    def _on_progress_pulse(self) -> None:
        if not self._paused and self._total <= 0:
            self._indeterminate_offset = (self._indeterminate_offset + 0.03) % 1.0
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()

        # Frosted dark capsule shell
        painter.setBrush(QColor("#1C2029"))
        painter.setPen(QPen(QColor("#334155"), 1.2))
        painter.drawRoundedRect(QRectF(0.6, 0.6, w - 1.2, h - 1.2), 15.5, 15.5)

        # Left drag grip bars "||"
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#475569"))
        painter.drawRoundedRect(QRectF(10.0, 22.0, 2.0, 16.0), 1.0, 1.0)
        painter.drawRoundedRect(QRectF(14.0, 22.0, 2.0, 16.0), 1.0, 1.0)

        # Slim 2.5px bottom progress line
        pal = self._palette()
        track_x = 18.0
        track_w = w - 36.0
        track_y = h - 4.0
        painter.setBrush(QColor("#283040"))
        painter.drawRoundedRect(QRectF(track_x, track_y, track_w, 2.2), 1.1, 1.1)

        painter.setBrush(QColor(pal.progress))
        if self._total > 0:
            ratio = max(0.04, min(1.0, self._done / float(self._total)))
            painter.drawRoundedRect(QRectF(track_x, track_y, track_w * ratio, 2.2), 1.1, 1.1)
        elif not self._paused:
            seg_w = track_w * 0.28
            seg_x = track_x + (track_w - seg_w) * (0.5 + 0.5 * math.sin(self._indeterminate_offset * math.pi * 2.0))
            painter.drawRoundedRect(QRectF(seg_x, track_y, seg_w, 2.2), 1.1, 1.1)


class AgentOverlayController(QObject):
    """Unified coordinator for glow aura, cursor pill, and bottom-center control capsule."""

    stop_requested = Signal()
    pause_toggled = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.glow = AgentGlowOverlay(self)
        self.cursor_tag = CursorActionTag()
        self.dock = AgentControlDock()
        self._active = False
        self._mode_key = "real"

        self.dock.stop_clicked.connect(self.stop_requested.emit)
        self.dock.pause_toggled.connect(self._on_dock_pause_toggled)

    def is_active(self) -> bool:
        return self._active

    def start_session(
        self,
        title: str,
        mode_key: str,
        panel_rect: PhysicalRect | None = None,
        anchor_point: tuple[int, int] | None = None,
    ) -> None:
        self._active = True
        self._mode_key = mode_key if mode_key in MODE_PALETTES else "real"
        pal = MODE_PALETTES[self._mode_key]
        screen = _find_target_screen(panel_rect, anchor_point)

        self.glow.start(screen=screen, mode_key=self._mode_key, panel_rect=panel_rect)
        self.cursor_tag.start(screen=screen, text="正在准备自动控制...", dot_color=pal.dot)
        self.dock.start(title=title, mode_key=self._mode_key, screen=screen)

    def set_status(self, text: str) -> None:
        if not self._active:
            return
        self.dock.set_status(text)

    def set_action_hint(self, text: str, _x: int = -1, _y: int = -1) -> None:
        if not self._active:
            return
        pal = MODE_PALETTES["paused" if self.dock._paused else self._mode_key]
        self.cursor_tag.set_hint(text, pal.dot)
        self.dock.set_status(text)

    def set_progress(self, done: int, total: int) -> None:
        if not self._active:
            return
        self.dock.set_progress(done, total)

    def set_paused(self, paused: bool) -> None:
        if not self._active:
            return
        self.glow.set_paused(paused)
        self.dock.set_paused(paused)
        if paused:
            self.cursor_tag.set_hint("已暂停 · 您正在接管控制", MODE_PALETTES["paused"].dot)
        else:
            self.cursor_tag.set_hint("已恢复自动控制...", MODE_PALETTES[self._mode_key].dot)

    def stop_session(self) -> None:
        self._active = False
        self.glow.stop()
        self.cursor_tag.stop()
        self.dock.stop()

    def _on_dock_pause_toggled(self, paused: bool) -> None:
        self.glow.set_paused(paused)
        if paused:
            self.cursor_tag.set_hint("已暂停 · 您正在接管控制", MODE_PALETTES["paused"].dot)
        else:
            self.cursor_tag.set_hint("已恢复自动控制...", MODE_PALETTES[self._mode_key].dot)
        self.pause_toggled.emit(paused)
