"""Lightbox preview dialog supporting animated GIFs disguised with .jpg suffix."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import shutil
import tempfile

from PySide6.QtCore import QByteArray, QMimeData, QSize, Qt, QUrl
from PySide6.QtGui import QGuiApplication, QMovie, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from src.core.emoji_scanner import EmojiItem
from src.core.exporter import export_emojis

_FORMAT_TO_QMOVIE: dict[str, bytes] = {
    "GIF": b"gif",
    "WEBP": b"webp",
    "PNG": b"png",
    "JPG": b"jpeg",
}


def copy_emoji_file_to_clipboard(ori_path: Path, md5: str, ext: str) -> Path:
    """Copy emoji to a temp path with real extension and put file URL on clipboard.

    Using QMimeData.setUrls (CF_HDROP) ensures QQNT receives animated GIFs intact.
    """
    cache_dir = Path(tempfile.gettempdir()) / "qq_emoji_cleaner_clip"
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f"{md5}{ext}"
    if not target.exists() or target.stat().st_size != ori_path.stat().st_size:
        shutil.copy2(ori_path, target)

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(target))])
    QGuiApplication.clipboard().setMimeData(mime)
    return target


class PreviewDialog(QDialog):
    """Modal preview dialog with animated GIF playback and quick emoji actions."""

    def __init__(
        self,
        item: EmojiItem,
        is_selected: bool,
        on_toggle_select=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.item = item
        self.is_selected = is_selected
        self.on_toggle_select = on_toggle_select
        self._movie: QMovie | None = None

        self.setWindowTitle(f"表情预览 - {item.md5}{item.display_ext}")
        self.resize(520, 560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setMinimumSize(360, 340)
        self.image_label.setStyleSheet(
            "background-color: #121419; border: 1px solid #2D3241; border-radius: 10px;"
        )
        layout.addWidget(self.image_label, stretch=1)

        mtime_str = datetime.fromtimestamp(item.mtime).strftime("%Y-%m-%d %H:%M:%S")
        meta = (
            f"真实格式: {item.real_format}（QQ原后缀 .jpg）   |   "
            f"分辨率: {item.width} × {item.height}   |   "
            f"大小: {item.size_kb:.1f} KB\n"
            f"MD5: {item.md5}   |   修改时间: {mtime_str}"
        )
        self.meta_label = QLabel(meta)
        self.meta_label.setStyleSheet("color: #9CA6BC; font-size: 12px;")
        self.meta_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.meta_label)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.toggle_btn = QPushButton(
            "移出待清理队列" if self.is_selected else "加入待清理队列"
        )
        self.toggle_btn.setObjectName("DangerBtn" if not self.is_selected else "")
        self.toggle_btn.clicked.connect(self._handle_toggle)
        btn_row.addWidget(self.toggle_btn)

        copy_btn = QPushButton("复制表情 (可粘贴到QQ)")
        copy_btn.setObjectName("AccentBtn")
        copy_btn.clicked.connect(self._handle_copy)
        btn_row.addWidget(copy_btn)

        export_btn = QPushButton("导出原图")
        export_btn.clicked.connect(self._handle_export)
        btn_row.addWidget(export_btn)

        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)

        layout.addLayout(btn_row)
        self._load_media()

    def _load_media(self) -> None:
        fmt_bytes = _FORMAT_TO_QMOVIE.get(self.item.real_format)
        if self.item.real_format == "GIF" and fmt_bytes is not None:
            # Explicit b"gif" format is mandatory because QQNT saves GIFs with .jpg filename.
            movie = QMovie(str(self.item.ori_path), QByteArray(fmt_bytes), self)
            if movie.isValid():
                self._movie = movie
                # Scale while keeping aspect ratio inside 440x360
                w = max(1, self.item.width or 240)
                h = max(1, self.item.height or 240)
                scale = min(440 / w, 360 / h, 2.0)
                movie.setScaledSize(QSize(max(24, int(w * scale)), max(24, int(h * scale))))
                self.image_label.setMovie(movie)
                movie.start()
                return

        pix = QPixmap(str(self.item.ori_path))
        if pix.isNull() and self.item.thumb_path and self.item.thumb_path.is_file():
            pix = QPixmap(str(self.item.thumb_path))
        if not pix.isNull():
            scaled = pix.scaled(
                440,
                360,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.image_label.setPixmap(scaled)
        else:
            self.image_label.setText("无法加载图片内容")

    def _handle_toggle(self) -> None:
        if self.on_toggle_select:
            self.on_toggle_select(self.item.id)
        self.is_selected = not self.is_selected
        self.toggle_btn.setText("移出待清理队列" if self.is_selected else "加入待清理队列")

    def _handle_copy(self) -> None:
        target = copy_emoji_file_to_clipboard(
            self.item.ori_path, self.item.md5, self.item.display_ext
        )
        QMessageBox.information(
            self, "已复制", f"已复制文件到剪贴板：\n{target}\n可直接切到 QQ 聊天框 Ctrl+V 发送。"
        )

    def _handle_export(self) -> None:
        dest = QFileDialog.getExistingDirectory(self, "选择导出目录")
        if not dest:
            return
        res = export_emojis([self.item], Path(dest))
        QMessageBox.information(
            self,
            "导出完成",
            f"成功导出 {res.exported_count} 个，跳过 {res.skipped_count} 个到：\n{res.dest_dir}",
        )

    def closeEvent(self, event) -> None:
        if self._movie is not None:
            self._movie.stop()
        super().closeEvent(event)
