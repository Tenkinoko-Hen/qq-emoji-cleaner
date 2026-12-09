"""Theme-aware duplicate and visually similar emoji detection panel."""

from __future__ import annotations

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from src.core.dedup import DuplicateGroup, find_duplicate_groups
from src.core.emoji_scanner import EmojiItem
from .icons import make_icon
from .theme import DARK_TOKENS, ThemeTokens


class _DedupThread(QThread):
    completed = Signal(list)

    def __init__(self, items: list[EmojiItem], max_hamming: int, parent=None) -> None:
        super().__init__(parent)
        self.items = items
        self.max_hamming = max_hamming

    def run(self) -> None:
        groups = find_duplicate_groups(self.items, max_hamming=self.max_hamming)
        self.completed.emit(groups)


class DedupPanel(QWidget):
    """Panel showing exact & visually similar emoji clusters with live inspector sync."""

    selection_changed = Signal()
    item_focused = Signal(object)

    def __init__(self, selected_ids: set[str], parent=None) -> None:
        super().__init__(parent)
        self.selected_ids = selected_ids
        self._tokens = DARK_TOKENS
        self._items: list[EmojiItem] = []
        self._groups: list[DuplicateGroup] = []
        self._worker: _DedupThread | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        toolbar = QFrame()
        toolbar.setObjectName("TopToolbar")
        ctrl = QHBoxLayout(toolbar)
        ctrl.setContentsMargins(16, 10, 16, 10)
        ctrl.setSpacing(10)

        ctrl.addWidget(QLabel("相似容差:"))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 12)
        self.slider.setValue(6)
        self.slider.setFixedWidth(150)
        ctrl.addWidget(self.slider)

        self.slider_val_label = QLabel("6 (推荐)")
        self.slider_val_label.setMinimumWidth(68)
        self.slider.valueChanged.connect(self._on_slider_changed)
        ctrl.addWidget(self.slider_val_label)

        self.scan_btn = QPushButton("扫描重复/相似图")
        self.scan_btn.setObjectName("AccentBtn")
        self.scan_btn.clicked.connect(self.run_scan)
        ctrl.addWidget(self.scan_btn)

        ctrl.addStretch(1)

        self.auto_mark_btn = QPushButton("一键勾选全部冗余副本")
        self.auto_mark_btn.setObjectName("DangerBtn")
        self.auto_mark_btn.setEnabled(False)
        self.auto_mark_btn.clicked.connect(self._mark_all_redundant)
        ctrl.addWidget(self.auto_mark_btn)
        root.addWidget(toolbar)

        body = QWidget()
        blay = QVBoxLayout(body)
        blay.setContentsMargins(16, 12, 16, 12)
        blay.setSpacing(10)

        self.summary_label = QLabel("点击「扫描重复/相似图」分析重复与相似表情。")
        blay.addWidget(self.summary_label)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.groups_layout = QVBoxLayout(self.container)
        self.groups_layout.setSpacing(10)
        self.groups_layout.addStretch(1)
        self.scroll.setWidget(self.container)
        blay.addWidget(self.scroll, stretch=1)
        root.addWidget(body, stretch=1)

        self.apply_theme(self._tokens)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.summary_label.setStyleSheet(f"color: {tokens.text_secondary}; font-size: 12px;")
        self.scan_btn.setIcon(make_icon("search", tokens.accent_text, 14))
        self.auto_mark_btn.setIcon(make_icon("bolt", "#FFFFFF", 14))
        if self._groups:
            self._render_groups()

    def set_emojis(self, items: list[EmojiItem]) -> None:
        self._items = items
        self._groups = []
        self._clear_cards()
        self.auto_mark_btn.setEnabled(False)
        self.summary_label.setText(f"已加载 {len(items)} 个表情，点击「扫描重复/相似图」自动聚类。")

    def _on_slider_changed(self, val: int) -> None:
        tag = "精确" if val == 0 else ("推荐" if val == 6 else ("严格" if val <= 3 else "宽松"))
        self.slider_val_label.setText(f"{val} ({tag})")

    def run_scan(self) -> None:
        if not self._items:
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self.scan_btn.setEnabled(False)
        self.summary_label.setText("正在计算相似组...")
        self._worker = _DedupThread(self._items, self.slider.value(), self)
        self._worker.completed.connect(self._on_scan_done)
        self._worker.start()

    def _on_scan_done(self, groups: list[DuplicateGroup]) -> None:
        self.scan_btn.setEnabled(True)
        self._groups = groups
        self._render_groups()

    def _clear_cards(self) -> None:
        while self.groups_layout.count() > 1:
            child = self.groups_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.deleteLater()

    def _render_groups(self) -> None:
        self._clear_cards()
        if not self._groups:
            self.summary_label.setText("未发现重复或相似的表情（可适当调大相似容差再试）。")
            self.auto_mark_btn.setEnabled(False)
            return

        redundant_total = sum(len(g.items) - 1 for g in self._groups)
        exact_cnt = sum(1 for g in self._groups if g.kind == "exact")
        self.summary_label.setText(
            f"共发现 {len(self._groups)} 组（完全重复 {exact_cnt} 组），包含 {redundant_total} 个可清理冗余副本。"
        )
        self.auto_mark_btn.setEnabled(True)
        t = self._tokens

        for grp in self._groups:
            card = QFrame()
            card.setObjectName("Card")
            v = QVBoxLayout(card)
            v.setContentsMargins(14, 12, 14, 12)
            v.setSpacing(10)

            kind_text = "完全相同文件" if grp.kind == "exact" else f"视觉相似 (距离 ≤ {grp.max_distance})"
            hdr = QLabel(f"第 {grp.group_id} 组 · {kind_text} · 共 {len(grp.items)} 张（默认保留第 1 张最优版本）")
            hdr.setStyleSheet(f"font-weight: 600; color: {t.text_primary}; border: none; background: transparent;")
            v.addWidget(hdr)

            row = QHBoxLayout()
            row.setSpacing(10)
            for idx, item in enumerate(grp.items):
                row.addWidget(self._build_item_widget(item, is_recommended_keep=(idx == 0)))
            row.addStretch(1)
            v.addLayout(row)

            self.groups_layout.insertWidget(self.groups_layout.count() - 1, card)

    def _build_item_widget(self, item: EmojiItem, is_recommended_keep: bool) -> QWidget:
        t = self._tokens
        box = QFrame()
        is_marked = item.id in self.selected_ids
        border_col = t.danger if is_marked else (t.success if is_recommended_keep else t.border_subtle)
        box_bg = t.card_selected_bg if is_marked else t.input_bg
        box.setStyleSheet(
            f"QFrame {{ background-color: {box_bg}; border: 1.5px solid {border_col}; border-radius: 9px; }}"
        )
        box.setFixedWidth(138)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        img_btn = QPushButton()
        img_btn.setFixedSize(120, 92)
        img_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        img_btn.setStyleSheet(
            f"QPushButton {{ background-color: {t.thumb_slot_bg}; border: none; border-radius: 6px; padding: 2px; }}"
        )
        src = item.thumb_path if (item.thumb_path and item.thumb_path.is_file()) else item.ori_path
        pix = QPixmap(str(src))
        if not pix.isNull():
            img_btn.setIcon(
                pix.scaled(114, 86, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
            img_btn.setIconSize(img_btn.size())
        img_btn.clicked.connect(lambda _=False, it=item: self.item_focused.emit(it))
        lay.addWidget(img_btn)

        tag = "建议保留" if is_recommended_keep else "冗余副本"
        tag_col = t.success if is_recommended_keep else t.text_secondary
        info = QLabel(f"{tag} · {item.real_format}\n{item.width}×{item.height} · {item.size_kb:.0f}KB")
        info.setStyleSheet(f"font-size: 11px; color: {tag_col}; border: none; background: transparent;")
        lay.addWidget(info)

        toggle_btn = QPushButton("移出队列" if is_marked else "加入待删")
        if not is_marked:
            toggle_btn.setObjectName("DangerBtn")
        toggle_btn.clicked.connect(lambda _=False, it=item: self._toggle(it))
        lay.addWidget(toggle_btn)
        return box

    def _toggle(self, item: EmojiItem) -> None:
        self.item_focused.emit(item)
        if item.id in self.selected_ids:
            self.selected_ids.remove(item.id)
        else:
            self.selected_ids.add(item.id)
        self.selection_changed.emit()
        self._render_groups()

    def _mark_all_redundant(self) -> None:
        for grp in self._groups:
            for rid in grp.recommended_delete_ids():
                self.selected_ids.add(rid)
        self.selection_changed.emit()
        self._render_groups()
