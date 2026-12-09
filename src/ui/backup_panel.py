"""Two-stage Backup Bin panel: inspect, export, restore, or permanently wipe deleted emojis."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.core.backup_bin import (
    BackupEntry,
    empty_backup_bin,
    export_backup_entries,
    list_backup_entries,
    permanent_delete_from_backup,
    restore_from_backup_bin,
)
from src.core.emoji_scanner import EmojiItem
from .icons import make_icon
from .theme import DARK_TOKENS, ThemeTokens


def _entry_to_preview_item(entry: BackupEntry) -> EmojiItem:
    return EmojiItem(
        id=entry.id,
        md5=entry.md5,
        ori_path=entry.backup_file,
        thumb_path=entry.thumb_backup_file or entry.backup_file,
        real_format=entry.real_format,
        size_bytes=entry.size_bytes,
        mtime=entry.deleted_at,
        width=entry.width,
        height=entry.height,
        is_animated=entry.is_animated,
        dhash=0,
    )


class BackupBinPanel(QWidget):
    """Backup Bin (Quarantine) where deleted/hidden emojis wait before permanent deletion."""

    restored_to_gallery = Signal()
    count_changed = Signal(int)
    item_focused = Signal(object)
    toast_requested = Signal(str, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._tokens = DARK_TOKENS
        self._uin = "default"
        self._entries: list[BackupEntry] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Toolbar
        toolbar = QFrame()
        toolbar.setObjectName("TopToolbar")
        tlay = QHBoxLayout(toolbar)
        tlay.setContentsMargins(16, 10, 16, 10)
        tlay.setSpacing(8)

        self.summary_lbl = QLabel("备份站共 0 个 · 0.0 MB")
        self.summary_lbl.setStyleSheet("font-weight: 600;")
        tlay.addWidget(self.summary_lbl)
        tlay.addStretch(1)

        self.sel_all_btn = QPushButton("全选")
        self.sel_all_btn.clicked.connect(self._select_all)
        tlay.addWidget(self.sel_all_btn)

        self.export_btn = QPushButton("导出找回")
        self.export_btn.clicked.connect(self._export_selected)
        tlay.addWidget(self.export_btn)

        self.restore_btn = QPushButton("还原到图库")
        self.restore_btn.clicked.connect(self._restore_selected)
        tlay.addWidget(self.restore_btn)

        self.perm_del_btn = QPushButton("二次彻底删除")
        self.perm_del_btn.setObjectName("DangerBtn")
        self.perm_del_btn.clicked.connect(self._perm_delete_selected)
        tlay.addWidget(self.perm_del_btn)

        self.empty_btn = QPushButton("清空备份站")
        self.empty_btn.setObjectName("DangerBtn")
        self.empty_btn.clicked.connect(self._empty_all)
        tlay.addWidget(self.empty_btn)

        root.addWidget(toolbar)

        # Body
        body = QWidget()
        blay = QVBoxLayout(body)
        blay.setContentsMargins(16, 12, 16, 12)
        blay.setSpacing(10)

        self.guide_card = QFrame()
        self.guide_card.setObjectName("SubPanel")
        glay = QHBoxLayout(self.guide_card)
        glay.setContentsMargins(12, 9, 12, 9)
        glay.setSpacing(8)
        self.guide_icon = QLabel()
        glay.addWidget(self.guide_icon)
        self.guide_text = QLabel(
            "这里暂存已从「收藏图库」删除或隐藏的表情（已自动修复为真实 GIF/PNG/JPG 后缀）。"
            "它们不会再出现在图库列表中；如需彻底抹除硬盘备份与本地 QQ 残留缓存，请选中后点「二次彻底删除」或「清空备份站」。"
        )
        self.guide_text.setWordWrap(True)
        self.guide_text.setStyleSheet("font-size: 12px; border: none; background: transparent;")
        glay.addWidget(self.guide_text, stretch=1)
        blay.addWidget(self.guide_card)

        self.empty_card = QFrame()
        self.empty_card.setObjectName("Card")
        elay = QVBoxLayout(self.empty_card)
        elay.setContentsMargins(24, 48, 24, 48)
        elay.setSpacing(8)
        elay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        elay.addWidget(self.empty_icon)
        self.empty_title = QLabel("备份站空空如也")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title.setStyleSheet("font-size: 15px; font-weight: 700; border: none;")
        elay.addWidget(self.empty_title)
        self.empty_desc = QLabel(
            "在「收藏图库」清理 QQ 表情或点击「移入备份站(隐藏)」后，表情会先安全存放在这里。\n"
            "你可以在这里找回导出、还原显示，或二次彻底删除释放全部空间。"
        )
        self.empty_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_desc.setWordWrap(True)
        self.empty_desc.setStyleSheet("font-size: 12px; border: none;")
        elay.addWidget(self.empty_desc)
        blay.addWidget(self.empty_card, stretch=1)

        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.grid.setIconSize(QSize(104, 104))
        self.grid.setGridSize(QSize(134, 152))
        self.grid.setSpacing(6)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.itemClicked.connect(self._on_item_clicked)
        blay.addWidget(self.grid, stretch=1)

        root.addWidget(body, stretch=1)
        self.apply_theme(self._tokens)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.guide_icon.setPixmap(make_icon("info", tokens.accent, 16).pixmap(16, 16))
        self.guide_text.setStyleSheet(f"color: {tokens.text_secondary}; font-size: 12px; border: none;")
        self.empty_icon.setPixmap(make_icon("archive", tokens.text_muted, 38).pixmap(38, 38))
        self.empty_title.setStyleSheet(f"color: {tokens.text_primary}; font-size: 15px; font-weight: 700; border: none;")
        self.empty_desc.setStyleSheet(f"color: {tokens.text_muted}; font-size: 12px; border: none;")
        self.export_btn.setIcon(make_icon("download", tokens.text_primary, 14))
        self.restore_btn.setIcon(make_icon("restore", tokens.text_primary, 14))
        self.perm_del_btn.setIcon(make_icon("trash", "#FFFFFF", 14))
        self.empty_btn.setIcon(make_icon("close", "#FFFFFF", 14))

    def set_account(self, uin: str) -> None:
        self._uin = uin or "default"
        self.refresh()

    def refresh(self) -> None:
        self._entries = list_backup_entries(self._uin)
        total_mb = sum(e.size_bytes for e in self._entries) / (1024 * 1024)
        self.summary_lbl.setText(f"备份站共 {len(self._entries)} 个 · {total_mb:.2f} MB")
        self.count_changed.emit(len(self._entries))

        has_items = len(self._entries) > 0
        self.empty_card.setVisible(not has_items)
        self.grid.setVisible(has_items)
        self.sel_all_btn.setEnabled(has_items)
        self.export_btn.setEnabled(has_items)
        self.restore_btn.setEnabled(has_items)
        self.perm_del_btn.setEnabled(has_items)
        self.empty_btn.setEnabled(has_items)

        self.grid.clear()
        for entry in self._entries:
            thumb = entry.thumb_backup_file or entry.backup_file
            pix = QPixmap(str(thumb))
            icon = (
                QIcon(
                    pix.scaled(
                        104,
                        104,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                if not pix.isNull()
                else QIcon()
            )
            kb = entry.size_bytes / 1024.0
            size_txt = f"{entry.size_bytes / (1024 * 1024):.1f}MB" if kb >= 1024 else f"{kb:.0f}KB"
            label = f"{entry.real_format} · {size_txt}\n{entry.reason_label}"
            it = QListWidgetItem(icon, label)
            dt_str = datetime.fromtimestamp(entry.deleted_at).strftime("%Y-%m-%d %H:%M")
            it.setToolTip(f"{entry.backup_file.name}\n移入时间: {dt_str}\n原因: {entry.reason_label}")
            it.setData(Qt.ItemDataRole.UserRole, entry)
            self.grid.addItem(it)

    def _selected_entries(self) -> list[BackupEntry]:
        return [it.data(Qt.ItemDataRole.UserRole) for it in self.grid.selectedItems()]

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        entry: BackupEntry | None = item.data(Qt.ItemDataRole.UserRole)
        if entry is not None:
            self.item_focused.emit(_entry_to_preview_item(entry))

    def _select_all(self) -> None:
        self.grid.selectAll()

    def _export_selected(self) -> None:
        entries = self._selected_entries() or self._entries
        if not entries:
            return
        dest = QFileDialog.getExistingDirectory(self, "选择导出找回目录")
        if not dest:
            return
        cnt = export_backup_entries(entries, Path(dest))
        self.toast_requested.emit(f"已导出找回 {cnt} 个表情到指定目录", "success")

    def _restore_selected(self) -> None:
        entries = self._selected_entries()
        if not entries:
            self.toast_requested.emit("请先点击选择要还原的表情", "warning")
            return
        restored = restore_from_backup_bin(self._uin, [e.id for e in entries])
        self.refresh()
        self.restored_to_gallery.emit()
        self.toast_requested.emit(f"已将 {restored} 个表情还原显示到「收藏图库」", "success")

    def _confirm_permanent(self, count: int, total_bytes: int, is_all: bool) -> bool:
        mb = total_bytes / (1024 * 1024)
        title = "确认清空备份站" if is_all else "确认二次彻底删除"
        msg = (
            f"即将永久彻底删除 {count} 个表情（共 {mb:.2f} MB）：\n\n"
            "• 备份站里的恢复副本将被永久抹除（无法恢复）\n"
            "• 对应的本地 QQ 残余缓存文件也会一并清理\n\n"
            "确认继续吗？"
        )
        ans = QMessageBox.question(
            self,
            title,
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return ans == QMessageBox.StandardButton.Yes

    def _perm_delete_selected(self) -> None:
        entries = self._selected_entries()
        if not entries:
            self.toast_requested.emit("请先点击选择要彻底删除的表情", "warning")
            return
        total_b = sum(e.size_bytes for e in entries)
        if not self._confirm_permanent(len(entries), total_b, is_all=False):
            return
        cnt, freed = permanent_delete_from_backup(self._uin, [e.id for e in entries])
        self.refresh()
        self.toast_requested.emit(
            f"已二次彻底删除 {cnt} 个，释放 {freed / (1024 * 1024):.2f} MB（备份已抹除）",
            "success",
        )

    def _empty_all(self) -> None:
        if not self._entries:
            return
        total_b = sum(e.size_bytes for e in self._entries)
        if not self._confirm_permanent(len(self._entries), total_b, is_all=True):
            return
        cnt, freed = empty_backup_bin(self._uin)
        self.refresh()
        self.toast_requested.emit(
            f"已清空备份站（彻底清除 {cnt} 个，释放 {freed / (1024 * 1024):.2f} MB）",
            "success",
        )
