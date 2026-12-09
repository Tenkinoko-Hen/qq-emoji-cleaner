"""Theme-aware virtualized emoji grid with zoom, segmented filters, and floating action dock."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QObject,
    QPoint,
    QRect,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QPixmapCache,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QMenu,
    QProgressBar,
    QPushButton,
    QSlider,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from src.core.emoji_scanner import EmojiItem
from .icons import make_icon
from .preview_dialog import PreviewDialog, copy_emoji_file_to_clipboard
from .theme import DARK_TOKENS, ThemeTokens, load_guide_dismissed, save_guide_dismissed
from .widgets import SegmentedBar

ROLE_ITEM = Qt.ItemDataRole.UserRole + 1
ROLE_SELECTED = Qt.ItemDataRole.UserRole + 2
ROLE_FOCUSED = Qt.ItemDataRole.UserRole + 3


class _ThumbSignal(QObject):
    loaded = Signal(str, QImage)


class _ThumbTask(QRunnable):
    """Background task decoding thumbnail into QImage safely."""

    def __init__(self, key: str, path: Path, size: int, signal: _ThumbSignal) -> None:
        super().__init__()
        self.key = key
        self.path = path
        self.size = size
        self.signal = signal

    def run(self) -> None:
        try:
            with Image.open(self.path) as img:
                rgba = img.convert("RGBA")
                rgba.thumbnail((self.size, self.size), Image.Resampling.LANCZOS)
                data = rgba.tobytes("raw", "RGBA")
                qimg = QImage(
                    data,
                    rgba.width,
                    rgba.height,
                    rgba.width * 4,
                    QImage.Format.Format_RGBA8888,
                ).copy()
                self.signal.loaded.emit(self.key, qimg)
        except Exception:
            pass


class EmojiListModel(QAbstractListModel):
    """Model backing the virtualized QListView emoji grid."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._all_items: list[EmojiItem] = []
        self._items: list[EmojiItem] = []
        self._selected_ids: set[str] = set()
        self._focused_id: str | None = None
        self._pending_keys: set[str] = set()
        self._pool = QThreadPool.globalInstance()
        self._thumb_sig = _ThumbSignal()
        self._thumb_sig.loaded.connect(self._on_thumb_loaded)
        QPixmapCache.setCacheLimit(128 * 1024)

    def set_items(self, items: list[EmojiItem]) -> None:
        self.beginResetModel()
        self._all_items = list(items)
        self._items = list(items)
        self.endResetModel()

    def set_selected_ids(self, selected_ids: set[str]) -> None:
        self._selected_ids = selected_ids
        if self._items:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._items) - 1, 0),
                [ROLE_SELECTED],
            )

    def set_focused_id(self, item_id: str | None) -> None:
        self._focused_id = item_id
        if self._items:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._items) - 1, 0),
                [ROLE_FOCUSED],
            )

    def apply_filter_sort(
        self, fmt_filter: str, sort_mode: str, search_text: str = ""
    ) -> list[EmojiItem]:
        q = search_text.strip().lower()
        filtered = []
        for item in self._all_items:
            if fmt_filter == "BIG":
                if item.size_bytes < 1024 * 1024:
                    continue
            elif fmt_filter == "MARKET":
                if item.source != "market":
                    continue
            elif fmt_filter != "ALL" and item.real_format != fmt_filter:
                continue
            if q and q not in item.md5.lower() and q not in item.real_format.lower():
                continue
            filtered.append(item)

        if sort_mode == "size_desc":
            filtered.sort(key=lambda x: x.size_bytes, reverse=True)
        elif sort_mode == "size_asc":
            filtered.sort(key=lambda x: x.size_bytes)
        elif sort_mode == "mtime_asc":
            filtered.sort(key=lambda x: x.mtime)
        elif sort_mode == "selected_first":
            filtered.sort(key=lambda x: (0 if x.id in self._selected_ids else 1, -x.mtime))
        else:
            filtered.sort(key=lambda x: x.mtime, reverse=True)

        self.beginResetModel()
        self._items = filtered
        self.endResetModel()
        return filtered

    def visible_items(self) -> list[EmojiItem]:
        return list(self._items)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        item = self._items[index.row()]
        if role == ROLE_ITEM:
            return item
        if role == ROLE_SELECTED:
            return item.id in self._selected_ids
        if role == ROLE_FOCUSED:
            return item.id == self._focused_id
        return None

    def get_thumbnail(self, item: EmojiItem) -> QPixmap | None:
        cache_key = f"emoji_{item.id}"
        pix = QPixmapCache.find(cache_key)
        if pix is not None:
            return pix

        if cache_key not in self._pending_keys:
            self._pending_keys.add(cache_key)
            src = item.thumb_path if (item.thumb_path and item.thumb_path.is_file()) else item.ori_path
            self._pool.start(_ThumbTask(cache_key, src, 148, self._thumb_sig))
        return None

    def _on_thumb_loaded(self, key: str, qimg: QImage) -> None:
        self._pending_keys.discard(key)
        pix = QPixmap.fromImage(qimg)
        QPixmapCache.insert(key, pix)
        item_id = key.removeprefix("emoji_")
        for row, item in enumerate(self._items):
            if item.id == item_id:
                idx = self.index(row, 0)
                self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DecorationRole])
                break


class EmojiCardDelegate(QStyledItemDelegate):
    """Draws each emoji card using active ThemeTokens and dynamic zoom size."""

    def __init__(self, tokens: ThemeTokens = DARK_TOKENS, card_side: int = 124, parent=None) -> None:
        super().__init__(parent)
        self.tokens = tokens
        self.card_side = card_side

    def set_tokens(self, tokens: ThemeTokens) -> None:
        self.tokens = tokens

    def set_card_side(self, side: int) -> None:
        self.card_side = max(84, min(180, side))

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(self.card_side + 12, self.card_side + 28)

    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex
    ) -> None:
        item: EmojiItem | None = index.data(ROLE_ITEM)
        if item is None:
            return
        selected = bool(index.data(ROLE_SELECTED))
        focused = bool(index.data(ROLE_FOCUSED))
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        model: EmojiListModel = index.model()  # type: ignore[assignment]
        t = self.tokens

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = option.rect.adjusted(4, 4, -4, -4)
        if selected:
            bg = QColor(t.card_selected_bg)
            border = QColor(t.danger)
            bw = 2.0
        elif focused:
            bg = QColor(t.card_hover_bg)
            border = QColor(t.accent)
            bw = 2.0
        elif hovered:
            bg = QColor(t.card_hover_bg)
            border = QColor(t.border_strong)
            bw = 1.2
        else:
            bg = QColor(t.card_bg)
            border = QColor(t.border_subtle)
            bw = 1.0

        painter.setBrush(bg)
        painter.setPen(QPen(border, bw))
        painter.drawRoundedRect(rect, 10, 10)

        thumb_h = max(48, rect.height() - 32)
        thumb_area = QRect(rect.left() + 6, rect.top() + 6, rect.width() - 12, thumb_h)
        painter.setBrush(QColor(t.thumb_slot_bg))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(thumb_area, 7, 7)

        pix = model.get_thumbnail(item)
        if pix is not None and not pix.isNull():
            scaled = pix.scaled(
                thumb_area.size() - QSize(8, 8),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            px = thumb_area.left() + (thumb_area.width() - scaled.width()) // 2
            py = thumb_area.top() + (thumb_area.height() - scaled.height()) // 2
            painter.drawPixmap(px, py, scaled)
        else:
            painter.setPen(QColor(t.text_muted))
            painter.setFont(QFont("Microsoft YaHei UI", 8))
            painter.drawText(thumb_area, Qt.AlignmentFlag.AlignCenter, "加载中")

        # Format pill (top-left)
        fmt_colors = {
            "GIF": t.badge_gif,
            "PNG": t.badge_png,
            "JPG": t.badge_jpg,
            "WEBP": t.badge_webp,
        }
        badge_color = QColor(fmt_colors.get(item.real_format, t.badge_other))
        badge_rect = QRect(thumb_area.left() + 5, thumb_area.top() + 5, 36, 17)
        painter.setBrush(badge_color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(badge_rect, 4, 4)
        painter.setPen(QColor("#FFFFFF"))
        painter.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, item.real_format)

        # Marketface source subtle tag next to format pill
        if item.source == "market":
            mf_rect = QRect(badge_rect.right() + 4, thumb_area.top() + 5, 32, 17)
            painter.setBrush(QColor(15, 23, 42, 165))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(mf_rect, 4, 4)
            painter.setPen(QColor("#E2E8F0"))
            painter.setFont(QFont("Microsoft YaHei UI", 7))
            painter.drawText(mf_rect, Qt.AlignmentFlag.AlignCenter, "商城")

        # Top-right selection checkbox circle (shown when selected or hovered)
        if selected or hovered:
            chk_rect = QRect(thumb_area.right() - 23, thumb_area.top() + 5, 19, 19)
            if selected:
                painter.setBrush(QColor(t.danger))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(chk_rect)
                painter.setPen(QPen(QColor("#FFFFFF"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(chk_rect.left() + 5, chk_rect.top() + 10, chk_rect.left() + 8, chk_rect.top() + 13)
                painter.drawLine(chk_rect.left() + 8, chk_rect.top() + 13, chk_rect.left() + 14, chk_rect.top() + 6)
            else:
                painter.setBrush(QColor(0, 0, 0, 90))
                painter.setPen(QPen(QColor("#FFFFFF"), 1.3))
                painter.drawEllipse(chk_rect)

        # Bottom compact info row
        info_rect = QRect(rect.left() + 8, thumb_area.bottom() + 2, rect.width() - 16, 22)
        painter.setPen(QColor(t.text_secondary))
        painter.setFont(QFont("Segoe UI", 8))
        size_text = (
            f"{item.size_bytes / (1024 * 1024):.1f} MB"
            if item.size_bytes >= 1024 * 1024
            else (f"{item.size_kb:.0f} KB" if item.size_kb >= 1 else f"{item.size_bytes} B")
        )
        painter.drawText(info_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, size_text)

        if item.width > 0 and rect.width() >= 110:
            painter.setPen(QColor(t.text_muted))
            painter.drawText(
                info_rect,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                f"{item.width}×{item.height}",
            )

        painter.restore()


class _EmojiListView(QListView):
    """QListView supporting click-to-select, Shift+Click range select, Ctrl+Click, Space, and Ctrl+Wheel zoom."""

    card_clicked = Signal(QModelIndex, bool, bool)  # (index, toggle_queue, shift_held)
    space_pressed = Signal(QModelIndex)
    zoom_delta = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._quick_select_mode = True

    def set_quick_select_mode(self, enabled: bool) -> None:
        self._quick_select_mode = enabled

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            idx = self.indexAt(pos)
            if idx.isValid():
                item_rect = self.visualRect(idx)
                # Top-right 34x34 corner acts as direct queue-toggle checkbox hit target
                chk_zone = QRect(item_rect.right() - 34, item_rect.top(), 34, 34)
                mods = event.modifiers()
                shift_held = bool(mods & Qt.KeyboardModifier.ShiftModifier)
                ctrl_held = bool(mods & Qt.KeyboardModifier.ControlModifier)
                toggle = self._quick_select_mode or ctrl_held or shift_held or chk_zone.contains(pos)
                self.card_clicked.emit(idx, toggle, shift_held)
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space:
            idx = self.currentIndex()
            if idx.isValid():
                self.space_pressed.emit(idx)
                return
        super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            dy = event.angleDelta().y()
            if dy != 0:
                self.zoom_delta.emit(10 if dy > 0 else -10)
                event.accept()
                return
        super().wheelEvent(event)


class EmojiGalleryPanel(QWidget):
    """Center gallery workspace with segmented filters, zoom, and floating selection dock."""

    selection_changed = Signal()
    item_focused = Signal(object)  # emits EmojiItem
    export_requested = Signal(list)
    hide_to_backup_requested = Signal(list)
    toast_requested = Signal(str, str)

    def __init__(self, selected_ids: set[str], parent=None) -> None:
        super().__init__(parent)
        self.selected_ids = selected_ids
        self._tokens = DARK_TOKENS
        self._last_anchor_row: int | None = None
        self.model = EmojiListModel(self)
        self.model.set_selected_ids(self.selected_ids)
        self.delegate = EmojiCardDelegate(self._tokens, card_side=124, parent=self)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Compact Top Toolbar
        toolbar = QFrame()
        toolbar.setObjectName("TopToolbar")
        tlay = QHBoxLayout(toolbar)
        tlay.setContentsMargins(14, 10, 14, 10)
        tlay.setSpacing(6)

        self.seg_filter = SegmentedBar(
            [
                ("全部", "ALL"),
                ("GIF", "GIF"),
                ("PNG", "PNG"),
                ("JPG", "JPG"),
                (">1MB", "BIG"),
            ]
        )
        self.seg_filter.value_changed.connect(lambda _v: self._refresh_filter())
        tlay.addWidget(self.seg_filter)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索 MD5 / 格式...")
        self.search_input.setMinimumWidth(96)
        self.search_input.setMaximumWidth(140)
        self.search_input.textChanged.connect(self._refresh_filter)
        tlay.addWidget(self.search_input)

        self.sort_combo = QComboBox()
        self.sort_combo.addItem("最新缓存落盘", "mtime_desc")
        self.sort_combo.addItem("最早缓存落盘", "mtime_asc")
        self.sort_combo.addItem("体积从大到小", "size_desc")
        self.sort_combo.addItem("体积从小到大", "size_asc")
        self.sort_combo.addItem("已勾选优先", "selected_first")
        self.sort_combo.currentIndexChanged.connect(self._refresh_filter)
        tlay.addWidget(self.sort_combo)

        tlay.addStretch(1)

        self.quick_sel_btn = QPushButton("批量点选")
        self.quick_sel_btn.setObjectName("PillToggle")
        self.quick_sel_btn.setCheckable(True)
        self.quick_sel_btn.setToolTip(
            "默认开启：单击卡片自动选中/取消清理，按住 Shift 单击可连续多选；关闭后仅点右上角圆圈勾选"
        )
        self.quick_sel_btn.toggled.connect(self._on_quick_select_toggled)
        tlay.addWidget(self.quick_sel_btn)

        self.zoom_icon_lbl = QLabel()
        tlay.addWidget(self.zoom_icon_lbl)
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(88, 168)
        self.zoom_slider.setValue(124)
        self.zoom_slider.setFixedWidth(84)
        self.zoom_slider.setToolTip("调整缩略图尺寸 (或 Ctrl + 滚轮)")
        self.zoom_slider.valueChanged.connect(self._on_zoom_changed)
        tlay.addWidget(self.zoom_slider)

        self.count_label = QLabel("0 项")
        self.count_label.setMinimumWidth(52)
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        tlay.addWidget(self.count_label)

        root.addWidget(toolbar)

        # Prominent top scan progress strip across the gallery canvas
        self.scan_bar = QProgressBar()
        self.scan_bar.setTextVisible(False)
        self.scan_bar.setFixedHeight(4)
        self.scan_bar.setVisible(False)
        root.addWidget(self.scan_bar)

        # Onboarding / mental-model guidance strip (dismissible)
        self.guide_bar = QFrame()
        self.guide_bar.setObjectName("SubPanel")
        glay = QHBoxLayout(self.guide_bar)
        glay.setContentsMargins(12, 7, 10, 7)
        glay.setSpacing(8)
        self.guide_icon = QLabel()
        glay.addWidget(self.guide_icon)
        self.guide_lbl = QLabel(
            "引导：同步清理 QQ 删除的表情会自动从图库隐藏并暂存至「备份站」（可在备份站恢复或二次彻底删除）；"
            "若列表里仍有以前在 QQ 手动删过的旧缓存，可勾选后点「移入备份站」隐藏。"
        )
        self.guide_lbl.setWordWrap(True)
        glay.addWidget(self.guide_lbl, stretch=1)
        self.guide_close_btn = QPushButton("知道了")
        self.guide_close_btn.setObjectName("GhostBtn")
        self.guide_close_btn.clicked.connect(self._dismiss_guide)
        glay.addWidget(self.guide_close_btn)
        self.guide_bar.setVisible(not load_guide_dismissed())
        root.addWidget(self.guide_bar)

        # Gallery Grid Viewport + Floating Selection Dock
        self.viewport_host = QWidget()
        vlay = QVBoxLayout(self.viewport_host)
        vlay.setContentsMargins(14, 10, 14, 12)
        vlay.setSpacing(0)

        self.list_view = _EmojiListView()
        self.list_view.setViewMode(QListView.ViewMode.IconMode)
        self.list_view.setResizeMode(QListView.ResizeMode.Adjust)
        self.list_view.setUniformItemSizes(True)
        self.list_view.setSpacing(8)
        self.list_view.setMouseTracking(True)
        self.list_view.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.list_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_view.setModel(self.model)
        self.list_view.setItemDelegate(self.delegate)
        self.list_view.card_clicked.connect(self._on_card_clicked)
        self.list_view.space_pressed.connect(self._on_space_pressed)
        self.list_view.doubleClicked.connect(self._on_item_double_clicked)
        self.list_view.customContextMenuRequested.connect(self._on_context_menu)
        self.list_view.zoom_delta.connect(self._nudge_zoom)
        vlay.addWidget(self.list_view, stretch=1)

        root.addWidget(self.viewport_host, stretch=1)

        # Floating Bottom Selection Bar (child of viewport_host so it floats cleanly)
        self.float_bar = QFrame(self.viewport_host)
        self.float_bar.setObjectName("FloatingDock")
        self.float_bar.setVisible(False)
        flay = QHBoxLayout(self.float_bar)
        flay.setContentsMargins(16, 8, 12, 8)
        flay.setSpacing(8)

        self.float_info = QLabel("已选 0 项")
        self.float_info.setStyleSheet("font-weight: 600; background: transparent; border: none;")
        flay.addWidget(self.float_info)

        self.float_sel_all = QPushButton("全选当前")
        self.float_sel_all.setObjectName("GhostBtn")
        self.float_sel_all.clicked.connect(self._select_visible)
        flay.addWidget(self.float_sel_all)

        self.float_export = QPushButton("无损备份")
        self.float_export.clicked.connect(self._export_selected)
        flay.addWidget(self.float_export)

        self.float_hide = QPushButton("移入备份站(隐藏)")
        self.float_hide.setToolTip("从图库隐藏并移入「备份站」，可在备份站还原或二次彻底删除")
        self.float_hide.clicked.connect(self._hide_selected)
        flay.addWidget(self.float_hide)

        self.float_clear = QPushButton("清空")
        self.float_clear.setObjectName("GhostBtn")
        self.float_clear.clicked.connect(self._clear_selection)
        flay.addWidget(self.float_clear)

        self.viewport_host.installEventFilter(self)
        self.quick_sel_btn.setChecked(True)
        self.apply_theme(self._tokens)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.viewport_host and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
            QEvent.Type.LayoutRequest,
        ):
            self._reposition_float_bar()
        return super().eventFilter(watched, event)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.delegate.set_tokens(tokens)
        self.count_label.setStyleSheet(f"color: {tokens.text_muted}; font-size: 12px;")
        self.zoom_icon_lbl.setPixmap(make_icon("zoom", tokens.text_muted, 15).pixmap(15, 15))
        self.quick_sel_btn.setIcon(make_icon("check", tokens.text_secondary, 14))
        self.float_export.setIcon(make_icon("download", tokens.text_primary, 14))
        self.float_hide.setIcon(make_icon("archive", tokens.text_primary, 14))
        self.guide_icon.setPixmap(make_icon("info", tokens.accent, 15).pixmap(15, 15))
        self.guide_lbl.setStyleSheet(f"color: {tokens.text_secondary}; font-size: 11px; border: none;")
        self.list_view.viewport().update()

    def _dismiss_guide(self) -> None:
        self.guide_bar.setVisible(False)
        save_guide_dismissed(True)

    def set_scan_progress(self, cur: int, tot: int) -> None:
        if tot <= 0 or cur >= tot:
            self.scan_bar.setVisible(False)
        else:
            self.scan_bar.setRange(0, tot)
            self.scan_bar.setValue(cur)
            self.scan_bar.setVisible(True)

    def set_emojis(self, items: list[EmojiItem]) -> None:
        self.model.set_items(items)
        self._refresh_filter()
        if items:
            self._focus_item(items[0])

    def set_filter_preset(self, fmt_value: str) -> None:
        self.seg_filter.set_value(fmt_value, emit=False)
        self._refresh_filter()

    def notify_selection_updated(self) -> None:
        self.model.set_selected_ids(self.selected_ids)
        self._update_float_bar()

    def _refresh_filter(self) -> None:
        self._last_anchor_row = None
        fmt = self.seg_filter.value() or "ALL"
        sort_mode = self.sort_combo.currentData() or "mtime_desc"
        visible = self.model.apply_filter_sort(fmt, sort_mode, self.search_input.text())
        self.count_label.setText(f"{len(visible)} 项")

    def _on_quick_select_toggled(self, checked: bool) -> None:
        self.list_view.set_quick_select_mode(checked)
        self.quick_sel_btn.setProperty("checked_pill", "true" if checked else "false")
        self.quick_sel_btn.style().unpolish(self.quick_sel_btn)
        self.quick_sel_btn.style().polish(self.quick_sel_btn)

    def _on_zoom_changed(self, value: int) -> None:
        self.delegate.set_card_side(value)
        self.list_view.doItemsLayout()

    def _nudge_zoom(self, delta: int) -> None:
        self.zoom_slider.setValue(self.zoom_slider.value() + delta)

    def _focus_item(self, item: EmojiItem) -> None:
        self.model.set_focused_id(item.id)
        self.item_focused.emit(item)

    def _toggle_id(self, item_id: str) -> None:
        if item_id in self.selected_ids:
            self.selected_ids.remove(item_id)
        else:
            self.selected_ids.add(item_id)
        self.model.set_selected_ids(self.selected_ids)
        self._update_float_bar()
        self.selection_changed.emit()

    def _on_card_clicked(self, index: QModelIndex, toggle_queue: bool, shift_held: bool = False) -> None:
        item: EmojiItem | None = index.data(ROLE_ITEM)
        if item is None:
            return
        row = index.row()
        self.list_view.setCurrentIndex(index)
        self._focus_item(item)

        if shift_held and self._last_anchor_row is not None:
            visible = self.model.visible_items()
            lo = max(0, min(self._last_anchor_row, row))
            hi = min(len(visible) - 1, max(self._last_anchor_row, row))
            for r in range(lo, hi + 1):
                self.selected_ids.add(visible[r].id)
            self._last_anchor_row = row
            self.model.set_selected_ids(self.selected_ids)
            self._update_float_bar()
            self.selection_changed.emit()
            return

        if toggle_queue:
            self._toggle_id(item.id)
        self._last_anchor_row = row

    def _on_space_pressed(self, index: QModelIndex) -> None:
        item: EmojiItem | None = index.data(ROLE_ITEM)
        if item is not None:
            self._focus_item(item)
            self._toggle_id(item.id)
            self._last_anchor_row = index.row()

    def _on_item_double_clicked(self, index: QModelIndex) -> None:
        item: EmojiItem | None = index.data(ROLE_ITEM)
        if item is None:
            return
        dlg = PreviewDialog(
            item=item,
            is_selected=(item.id in self.selected_ids),
            on_toggle_select=self._toggle_id,
            parent=self,
        )
        dlg.exec()

    def _on_context_menu(self, pos: QPoint) -> None:
        index = self.list_view.indexAt(pos)
        if not index.isValid():
            return
        item: EmojiItem | None = index.data(ROLE_ITEM)
        if item is None:
            return

        menu = QMenu(self)
        act_preview = menu.addAction("大图预览")
        act_copy = menu.addAction("复制表情到剪贴板 (可粘贴到 QQ)")
        act_toggle = menu.addAction(
            "移出待清理队列" if item.id in self.selected_ids else "加入待清理队列"
        )
        act_export = menu.addAction("导出此表情")
        act_hide = menu.addAction("移入备份站 (从图库隐藏)")
        act_reveal = menu.addAction("打开所在缓存目录")

        chosen = menu.exec(self.list_view.viewport().mapToGlobal(pos))
        if chosen == act_preview:
            dlg = PreviewDialog(
                item=item,
                is_selected=(item.id in self.selected_ids),
                on_toggle_select=self._toggle_id,
                parent=self,
            )
            dlg.exec()
        elif chosen == act_copy:
            copy_emoji_file_to_clipboard(item.ori_path, item.md5, item.display_ext)
            self.toast_requested.emit("已复制到剪贴板，可切到 QQ Ctrl+V 发送", "success")
        elif chosen == act_toggle:
            self._toggle_id(item.id)
        elif chosen == act_export:
            self.export_requested.emit([item])
        elif chosen == act_hide:
            self.hide_to_backup_requested.emit([item])
        elif chosen == act_reveal:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl.fromLocalFile(str(item.ori_path.parent)))

    def _update_float_bar(self) -> None:
        queued = [it for it in self.model._all_items if it.id in self.selected_ids]
        if not queued:
            self.float_bar.setVisible(False)
            return
        mb = sum(it.size_bytes for it in queued) / (1024 * 1024)
        self.float_info.setText(f"已选 {len(queued)} 项 · {mb:.1f} MB")
        self.float_bar.adjustSize()
        self.float_bar.setVisible(True)
        self.float_bar.raise_()
        self._reposition_float_bar()

    def _reposition_float_bar(self) -> None:
        if not self.float_bar.isVisible():
            return
        hw = self.viewport_host.width()
        hh = self.viewport_host.height()
        if hw < 100 or hh < 100:
            return
        self.float_bar.adjustSize()
        bw = self.float_bar.width()
        bh = self.float_bar.height()
        x = max(12, (hw - bw) // 2)
        y = max(12, hh - bh - 16)
        self.float_bar.move(x, y)

    def _select_visible(self) -> None:
        for item in self.model.visible_items():
            self.selected_ids.add(item.id)
        self.model.set_selected_ids(self.selected_ids)
        self._update_float_bar()
        self.selection_changed.emit()

    def _clear_selection(self) -> None:
        self._last_anchor_row = None
        self.selected_ids.clear()
        self.model.set_selected_ids(self.selected_ids)
        self._update_float_bar()
        self.selection_changed.emit()

    def _get_selected_items(self) -> list[EmojiItem]:
        return [item for item in self.model._all_items if item.id in self.selected_ids]

    def _export_selected(self) -> None:
        items = self._get_selected_items()
        if items:
            self.export_requested.emit(items)

    def _hide_selected(self) -> None:
        items = self._get_selected_items()
        if items:
            self.hide_to_backup_requested.emit(items)
