"""Reusable modern UI widgets: ToggleSwitch, SegmentedBar, ToastBanner, MiniCleanerHUD."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .icons import make_icon
from .theme import DARK_TOKENS, ThemeTokens


class ToggleSwitch(QAbstractButton):
    """Crisp pill toggle switch replacing bulky checkboxes for modern settings."""

    def __init__(self, tokens: ThemeTokens = DARK_TOKENS, parent=None) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(40, 22)

    def set_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(40, 22)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        checked = self.isChecked()

        track_color = QColor(self._tokens.accent if checked else self._tokens.border_strong)
        painter.setBrush(track_color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 11, 11)

        knob_d = 16
        kx = self.width() - knob_d - 3 if checked else 3
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(QRectF(kx, 3, knob_d, knob_d))


class SegmentedBar(QFrame):
    """Horizontal pill segmented filter control."""

    value_changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("SegmentedBar")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._buttons: dict[str, QPushButton] = {}
        self._current: str = options[0][1] if options else ""

        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)

        for label, value in options:
            btn = QPushButton(label)
            btn.setObjectName("SegmentedBtn")
            btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, v=value: self.set_value(v))
            lay.addWidget(btn)
            self._buttons[value] = btn

        self._sync_styles()

    def value(self) -> str:
        return self._current

    def set_value(self, value: str, emit: bool = True) -> None:
        if value not in self._buttons:
            return
        changed = value != self._current
        self._current = value
        self._sync_styles()
        if emit and changed:
            self.value_changed.emit(value)

    def _sync_styles(self) -> None:
        for val, btn in self._buttons.items():
            btn.setProperty("active", "true" if val == self._current else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)


class ToastBanner(QFrame):
    """Non-blocking bottom-right toast notification inside MainWindow."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._tokens = DARK_TOKENS
        self.setVisible(False)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 9, 14, 9)
        lay.setSpacing(8)

        self.icon_lbl = QLabel()
        lay.addWidget(self.icon_lbl)

        self.text_lbl = QLabel()
        self.text_lbl.setStyleSheet("font-weight: 500; border: none; background: transparent;")
        lay.addWidget(self.text_lbl)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def set_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens

    def show_toast(self, message: str, kind: str = "info", duration_ms: int = 2400) -> None:
        t = self._tokens
        if kind == "success":
            border = t.success
            icon_name = "check"
            icon_col = t.success
        elif kind == "warning":
            border = t.danger
            icon_name = "bolt"
            icon_col = t.danger
        else:
            border = t.accent
            icon_name = "clipboard"
            icon_col = t.accent

        self.setStyleSheet(
            f"QFrame {{ background-color: {t.panel_bg}; border: 1px solid {border}; border-radius: 10px; }}"
        )
        self.icon_lbl.setPixmap(make_icon(icon_name, icon_col, 16).pixmap(16, 16))
        self.text_lbl.setStyleSheet(f"color: {t.text_primary}; border: none; background: transparent;")
        self.text_lbl.setText(message)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(duration_ms)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        x = max(16, parent.width() - self.width() - 24)
        y = max(16, parent.height() - self.height() - 24)
        self.move(QPoint(x, y))


class MiniCleanerHUD(QFrame):
    """Compact always-on-top corner floating bar displayed while cleanup runs."""

    stop_clicked = Signal()

    def __init__(self, tokens: ThemeTokens = DARK_TOKENS, parent=None) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setFixedSize(368, 86)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.status_lbl = QLabel("准备执行清理...")
        self.status_lbl.setWordWrap(False)
        top.addWidget(self.status_lbl, stretch=1)

        self.stop_btn = QPushButton("停止 (Esc)")
        self.stop_btn.setObjectName("DangerBtn")
        self.stop_btn.setFixedHeight(28)
        self.stop_btn.clicked.connect(self.stop_clicked.emit)
        top.addWidget(self.stop_btn)
        root.addLayout(top)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        root.addWidget(self.progress)

        self.apply_theme(tokens)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.setStyleSheet(
            f"MiniCleanerHUD {{ background-color: {tokens.panel_bg}; border: 1.5px solid {tokens.accent}; border-radius: 12px; }}"
        )
        self.status_lbl.setStyleSheet(
            f"color: {tokens.text_primary}; font-weight: 600; font-size: 12px; background: transparent; border: none;"
        )
        self.stop_btn.setStyleSheet(
            f"QPushButton {{ background-color: {tokens.danger}; color: #FFFFFF; border: none; border-radius: 6px; padding: 4px 10px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: {tokens.danger_hover}; }}"
        )
        self.stop_btn.setIcon(make_icon("stop", "#FFFFFF", 13))

    def set_status(self, text: str) -> None:
        short = text if len(text) <= 44 else text[:41] + "..."
        self.status_lbl.setText(short)

    def set_progress(self, done: int, total: int) -> None:
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
        else:
            self.progress.setRange(0, 0)

    def show_top_right(self) -> None:
        from PySide6.QtGui import QGuiApplication

        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            geo = scr.availableGeometry()
            self.move(geo.right() - self.width() - 20, geo.top() + 20)
        self.show()
        self.raise_()
