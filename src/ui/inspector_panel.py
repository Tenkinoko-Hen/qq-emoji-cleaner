"""Unified right dock: Live GIF Inspector + Sync-Clean Queue Console (Option 2 layout)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QMovie, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from src.automation.win_input import PhysicalRect
from src.core.emoji_scanner import EmojiItem
from .icons import make_icon
from .preview_dialog import copy_emoji_file_to_clipboard
from .region_overlay import RegionOverlay
from .theme import DARK_TOKENS, ThemeTokens
from .widgets import ToggleSwitch

if TYPE_CHECKING:
    from src.automation.cleaner_worker import CleanerMode, CleanerWorker

_FORMAT_TO_QMOVIE: dict[str, bytes] = {
    "GIF": b"gif",
    "WEBP": b"webp",
    "PNG": b"png",
    "JPG": b"jpeg",
}


class CleanerSettingsDialog(QDialog):
    """Compact advanced settings & execution log modal."""

    def __init__(
        self,
        interval: float,
        threshold: float,
        consecutive_count: int,
        logs: list[str],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("清理参数与执行日志")
        self.resize(520, 420)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(QLabel("操作间隔(秒):"))
        self.interval_spin = QDoubleSpinBox()
        self.interval_spin.setRange(0.20, 3.00)
        self.interval_spin.setSingleStep(0.05)
        self.interval_spin.setValue(interval)
        row.addWidget(self.interval_spin)

        row.addWidget(QLabel("匹配阈值:"))
        self.thresh_spin = QDoubleSpinBox()
        self.thresh_spin.setRange(0.70, 0.98)
        self.thresh_spin.setSingleStep(0.02)
        self.thresh_spin.setValue(threshold)
        row.addWidget(self.thresh_spin)

        row.addWidget(QLabel("连续批删数量:"))
        self.consec_spin = QSpinBox()
        self.consec_spin.setRange(1, 500)
        self.consec_spin.setValue(consecutive_count)
        row.addWidget(self.consec_spin)
        lay.addLayout(row)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlainText("\n".join(logs) if logs else "暂无执行日志。")
        lay.addWidget(self.log_view, stretch=1)

        btn_row = QHBoxLayout()
        self.reset_del_btn = QPushButton("重置已删过滤记录")
        self.reset_del_btn.setToolTip("恢复显示此前已确认删除、但本地缓存尚未消失的记录并重新扫描")
        self.reset_del_btn.clicked.connect(self._on_reset_deleted)
        btn_row.addWidget(self.reset_del_btn)
        btn_row.addStretch(1)
        ok_btn = QPushButton("保存并关闭")
        ok_btn.setObjectName("AccentBtn")
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(ok_btn)
        lay.addLayout(btn_row)
        self.reset_requested = False

    def _on_reset_deleted(self) -> None:
        self.reset_requested = True
        self.accept()


class InspectorCleanPanel(QFrame):
    """Right-hand closed-loop panel combining live GIF preview and QQ sync-clean launch."""

    toggle_select_requested = Signal(str)
    clear_queue_requested = Signal()
    export_single_requested = Signal(list)
    toast_requested = Signal(str, str)
    cleanup_started = Signal(object)  # CleanerWorker or WarmupWorker
    cleanup_finished = Signal(str, bool)  # (summary, was_real_cleanup)
    warmup_finished = Signal(str, int)
    item_deleted = Signal(str)
    reset_deleted_requested = Signal()

    def __init__(self, selected_ids: set[str], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("InspectorDock")
        self.setFixedWidth(316)

        self.selected_ids = selected_ids
        self._tokens = DARK_TOKENS
        self._all_items: list[EmojiItem] = []
        self._focused_item: EmojiItem | None = None
        self._movie: QMovie | None = None

        self._panel_rect: PhysicalRect | None = None
        self._anchor_point: tuple[int, int] | None = None
        self._ori_dir: Path | None = None
        self._overlay: RegionOverlay | None = None
        self._worker: CleanerWorker | None = None
        self._warmup_worker = None

        self._interval = 0.55
        self._threshold = 0.83
        self._consecutive_count = 20
        self._last_run_was_real = False
        self._logs: list[str] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        # === TOP HALF: LIVE ANIMATED PREVIEW INSPECTOR ===
        self.preview_box = QLabel("点击左侧任意表情\n在此即时预览动图")
        self.preview_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_box.setFixedHeight(194)
        self.preview_box.setObjectName("SubPanel")
        root.addWidget(self.preview_box)

        self.meta_pill_lbl = QLabel("未选择预览项")
        self.meta_pill_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.meta_pill_lbl.setStyleSheet("font-weight: 600; font-size: 12px;")
        root.addWidget(self.meta_pill_lbl)

        self.meta_sub_lbl = QLabel("")
        self.meta_sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.meta_sub_lbl.setStyleSheet("font-size: 11px;")
        root.addWidget(self.meta_sub_lbl)

        # Quick action buttons for focused emoji
        act_row1 = QHBoxLayout()
        act_row1.setSpacing(8)
        self.copy_btn = QPushButton("复制发 QQ")
        self.copy_btn.clicked.connect(self._copy_focused)
        act_row1.addWidget(self.copy_btn, stretch=1)

        self.export_btn = QPushButton("备份导出")
        self.export_btn.clicked.connect(self._export_focused)
        act_row1.addWidget(self.export_btn, stretch=1)
        root.addLayout(act_row1)

        self.queue_toggle_btn = QPushButton("加入待清理队列")
        self.queue_toggle_btn.clicked.connect(self._toggle_focused_queue)
        root.addWidget(self.queue_toggle_btn)

        # Divider
        div = QFrame()
        div.setFrameShape(QFrame.Shape.HLine)
        div.setFixedHeight(1)
        self.divider_line = div
        root.addWidget(div)

        # === BOTTOM HALF: EMBEDDED SYNC-CLEAN CONSOLE ===
        q_hdr = QHBoxLayout()
        self.queue_title = QLabel("待同步清理队列 (0)")
        self.queue_title.setStyleSheet("font-weight: 600; font-size: 13px;")
        q_hdr.addWidget(self.queue_title, stretch=1)

        self.clear_q_btn = QPushButton("清空")
        self.clear_q_btn.setObjectName("GhostBtn")
        self.clear_q_btn.clicked.connect(self.clear_queue_requested.emit)
        q_hdr.addWidget(self.clear_q_btn)
        root.addLayout(q_hdr)

        # Mini preview strip of queued emojis
        self.strip_frame = QFrame()
        self.strip_frame.setObjectName("SubPanel")
        self.strip_frame.setFixedHeight(52)
        self.strip_lay = QHBoxLayout(self.strip_frame)
        self.strip_lay.setContentsMargins(8, 6, 8, 6)
        self.strip_lay.setSpacing(6)
        self.strip_placeholder = QLabel("请在图库或去重页勾选要清理的表情")
        self.strip_placeholder.setStyleSheet("font-size: 11px; border: none; background: transparent;")
        self.strip_lay.addWidget(self.strip_placeholder)
        root.addWidget(self.strip_frame)

        # Mode selector
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("精准点杀已勾选表情", "targeted")
        self.mode_combo.addItem("连续批删旧表情 (从起点连删)", "consecutive")
        self.mode_combo.addItem("转圈失效图自动清理", "spinner")
        self.mode_combo.currentIndexChanged.connect(self._sync_mode_ui)
        root.addWidget(self.mode_combo)

        # Locator row (Pick QQ panel rect or anchor point)
        loc_row = QHBoxLayout()
        loc_row.setSpacing(6)
        self.pick_btn = QPushButton("框选 QQ 面板区域")
        self.pick_btn.clicked.connect(self._start_pick)
        loc_row.addWidget(self.pick_btn, stretch=1)

        self.settings_btn = QPushButton()
        self.settings_btn.setFixedWidth(34)
        self.settings_btn.setToolTip("高级参数与执行日志")
        self.settings_btn.clicked.connect(self._open_settings)
        loc_row.addWidget(self.settings_btn)
        root.addLayout(loc_row)

        self.loc_status_lbl = QLabel("未定位 QQ 窗口，点上方按钮框选 QQ 收藏区域")
        self.loc_status_lbl.setWordWrap(True)
        self.loc_status_lbl.setStyleSheet("font-size: 11px;")
        root.addWidget(self.loc_status_lbl)

        self.warmup_btn = QPushButton("同步拉取漏抓表情 (自动滚动 QQ)")
        self.warmup_btn.setToolTip(
            "QQNT 采用懒加载：部分云端表情没滑到过就不会下载到本地。"
            "点击后自动从头到尾慢速滚动你框选的 QQ 面板，触发全部下载落盘并刷新图库（零注入，Esc 随时停）。"
        )
        self.warmup_btn.clicked.connect(self.start_warmup)
        root.addWidget(self.warmup_btn)

        # Safe dry-run switch row
        dry_row = QHBoxLayout()
        self.dry_lbl = QLabel("安全演习模式 (仅定位不真删)")
        self.dry_lbl.setStyleSheet("font-size: 12px;")
        dry_row.addWidget(self.dry_lbl, stretch=1)
        self.dry_switch = ToggleSwitch(self._tokens)
        self.dry_switch.setChecked(True)
        self.dry_switch.toggled.connect(self._sync_cta_style)
        dry_row.addWidget(self.dry_switch)
        root.addLayout(dry_row)

        root.addStretch(1)

        # Primary Start CTA
        self.start_btn = QPushButton("开始演习验证")
        self.start_btn.setFixedHeight(38)
        self.start_btn.clicked.connect(self.start_cleanup)
        root.addWidget(self.start_btn)

        self.hint_lbl = QLabel("启动后自动收起为角落悬浮条 · Esc 随时急停")
        self.hint_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_lbl.setStyleSheet("font-size: 11px;")
        root.addWidget(self.hint_lbl)

        self._sync_mode_ui()
        self.apply_theme(self._tokens)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.dry_switch.set_tokens(tokens)
        self.meta_sub_lbl.setStyleSheet(f"color: {tokens.text_muted}; font-size: 11px;")
        self.loc_status_lbl.setStyleSheet(f"color: {tokens.text_muted}; font-size: 11px;")
        self.hint_lbl.setStyleSheet(f"color: {tokens.text_muted}; font-size: 11px;")
        self.strip_placeholder.setStyleSheet(f"color: {tokens.text_muted}; font-size: 11px; border: none;")
        self.divider_line.setStyleSheet(f"background-color: {tokens.border_subtle};")

        self.copy_btn.setIcon(make_icon("clipboard", tokens.text_primary, 14))
        self.export_btn.setIcon(make_icon("download", tokens.text_primary, 14))
        self.pick_btn.setIcon(make_icon("crosshair", tokens.accent, 15))
        self.warmup_btn.setIcon(make_icon("refresh", tokens.text_primary, 14))
        self.settings_btn.setIcon(make_icon("sliders", tokens.text_secondary, 15))
        self._sync_cta_style()
        self._sync_queue_toggle_btn()

    def set_emojis(self, items: list[EmojiItem], ori_dir: Path | None = None) -> None:
        self._all_items = items
        if ori_dir is not None:
            self._ori_dir = ori_dir
        self.refresh_queue_ui()

    def set_focused_item(self, item: EmojiItem | None) -> None:
        self._focused_item = item
        if self._movie is not None:
            self._movie.stop()
            self._movie.deleteLater()
            self._movie = None
        self.preview_box.clear()

        if item is None:
            self.preview_box.setText("点击左侧任意表情\n在此即时预览动图")
            self.meta_pill_lbl.setText("未选择预览项")
            self.meta_sub_lbl.setText("")
            self._sync_queue_toggle_btn()
            return

        size_str = (
            f"{item.size_bytes / (1024 * 1024):.2f} MB"
            if item.size_bytes >= 1024 * 1024
            else f"{item.size_kb:.1f} KB"
        )
        self.meta_pill_lbl.setText(f"{item.real_format}  ·  {item.width}×{item.height}  ·  {size_str}")
        mtime_str = datetime.fromtimestamp(item.mtime).strftime("%Y-%m-%d %H:%M")
        self.meta_sub_lbl.setText(f"{item.md5[:12]}...  |  {mtime_str}")

        fmt_bytes = _FORMAT_TO_QMOVIE.get(item.real_format)
        loaded = False
        if item.real_format == "GIF" and fmt_bytes is not None:
            movie = QMovie(str(item.ori_path), QByteArray(fmt_bytes), self)
            if movie.isValid():
                self._movie = movie
                w = max(1, item.width or 180)
                h = max(1, item.height or 180)
                scale = min(252 / w, 174 / h, 2.0)
                movie.setScaledSize(QSize(max(24, int(w * scale)), max(24, int(h * scale))))
                self.preview_box.setMovie(movie)
                movie.start()
                loaded = True

        if not loaded:
            pix = QPixmap(str(item.ori_path))
            if pix.isNull() and item.thumb_path and item.thumb_path.is_file():
                pix = QPixmap(str(item.thumb_path))
            if not pix.isNull():
                self.preview_box.setPixmap(
                    pix.scaled(252, 174, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                )
            else:
                self.preview_box.setText("无法加载图片")

        self._sync_queue_toggle_btn()

    def refresh_queue_ui(self) -> None:
        queued = [it for it in self._all_items if it.id in self.selected_ids]
        mb = sum(it.size_bytes for it in queued) / (1024 * 1024)
        self.queue_title.setText(f"待同步清理队列 ({len(queued)} 项 · {mb:.1f}MB)")
        self._sync_queue_toggle_btn()

        # Rebuild mini thumbnail strip
        while self.strip_lay.count() > 0:
            child = self.strip_lay.takeAt(0)
            w = child.widget()
            if w is not None:
                w.setParent(None)
                if w is not self.strip_placeholder:
                    w.deleteLater()

        if not queued:
            self.strip_placeholder.setVisible(True)
            self.strip_lay.addWidget(self.strip_placeholder)
            return

        self.strip_placeholder.setVisible(False)
        for it in queued[:5]:
            lbl = QLabel()
            lbl.setFixedSize(38, 38)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet(
                f"background-color: {self._tokens.card_bg}; border: 1px solid {self._tokens.border_subtle}; border-radius: 6px;"
            )
            src = it.thumb_path if (it.thumb_path and it.thumb_path.is_file()) else it.ori_path
            pix = QPixmap(str(src))
            if not pix.isNull():
                lbl.setPixmap(
                    pix.scaled(34, 34, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                )
            self.strip_lay.addWidget(lbl)

        if len(queued) > 5:
            more = QLabel(f"+{len(queued) - 5}")
            more.setStyleSheet(f"color: {self._tokens.text_secondary}; font-weight: 600; border: none;")
            self.strip_lay.addWidget(more)
        self.strip_lay.addStretch(1)

    def _sync_queue_toggle_btn(self) -> None:
        item = self._focused_item
        if item is None:
            self.queue_toggle_btn.setEnabled(False)
            self.queue_toggle_btn.setText("加入待清理队列")
            return
        self.queue_toggle_btn.setEnabled(True)
        if item.id in self.selected_ids:
            self.queue_toggle_btn.setText("移出待清理队列")
            self.queue_toggle_btn.setIcon(make_icon("close", self._tokens.danger, 14))
        else:
            self.queue_toggle_btn.setText("加入待清理队列")
            self.queue_toggle_btn.setIcon(make_icon("trash", self._tokens.danger, 14))

    def _sync_mode_ui(self) -> None:
        mode = self.mode_combo.currentData()
        if mode == "consecutive":
            self.pick_btn.setText("拾取起始清理坐标")
            if self._anchor_point:
                self.loc_status_lbl.setText(f"已锁定起点坐标：({self._anchor_point[0]}, {self._anchor_point[1]})")
            else:
                self.loc_status_lbl.setText("未拾取起点，请点上方按钮点击第 1 张旧表情")
        else:
            self.pick_btn.setText("框选 QQ 面板区域")
            if self._panel_rect:
                r = self._panel_rect
                self.loc_status_lbl.setText(f"已锁定面板：({r.x}, {r.y}) {r.width}×{r.height}px")
            else:
                self.loc_status_lbl.setText("未定位 QQ 窗口，点上方按钮框选 QQ 收藏区域")

    def _sync_cta_style(self) -> None:
        if self.dry_switch.isChecked():
            self.start_btn.setObjectName("AccentBtn")
            self.start_btn.setText("开始演习验证 (安全)")
            self.start_btn.setIcon(make_icon("play", self._tokens.accent_text, 15))
        else:
            self.start_btn.setObjectName("DangerBtn")
            self.start_btn.setText("开始同步清理 QQ")
            self.start_btn.setIcon(make_icon("trash", "#FFFFFF", 15))
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)

    def _copy_focused(self) -> None:
        if self._focused_item is None:
            return
        it = self._focused_item
        copy_emoji_file_to_clipboard(it.ori_path, it.md5, it.display_ext)
        self.toast_requested.emit("已复制到剪贴板，切到 QQ Ctrl+V 即可发送", "success")

    def _export_focused(self) -> None:
        if self._focused_item is not None:
            self.export_single_requested.emit([self._focused_item])

    def _toggle_focused_queue(self) -> None:
        if self._focused_item is not None:
            self.toggle_select_requested.emit(self._focused_item.id)

    def _start_pick(self) -> None:
        mode = "point" if self.mode_combo.currentData() == "consecutive" else "rect"
        win = self.window()
        if win:
            win.showMinimized()
        QTimer.singleShot(260, lambda: self._launch_overlay(mode))

    def _launch_overlay(self, mode: str) -> None:
        ov = RegionOverlay(mode=mode)  # type: ignore[arg-type]
        self._overlay = ov
        ov.rect_selected.connect(self._on_rect_picked)
        ov.point_selected.connect(self._on_point_picked)
        ov.cancelled.connect(self._restore_window)
        ov.show()
        ov.raise_()
        ov.activateWindow()

    def _restore_window(self) -> None:
        win = self.window()
        if win:
            win.showNormal()
            win.raise_()
            win.activateWindow()

    def _on_rect_picked(self, rect: PhysicalRect) -> None:
        self._panel_rect = rect
        self._sync_mode_ui()
        self._restore_window()
        self.toast_requested.emit(f"已锁定 QQ 面板区域 ({rect.width}×{rect.height})", "success")

    def _on_point_picked(self, px: int, py: int) -> None:
        self._anchor_point = (px, py)
        self._sync_mode_ui()
        self._restore_window()
        self.toast_requested.emit(f"已锁定起始坐标 ({px}, {py})", "success")

    def _open_settings(self) -> None:
        dlg = CleanerSettingsDialog(
            self._interval, self._threshold, self._consecutive_count, self._logs, parent=self
        )
        if dlg.exec():
            self._interval = dlg.interval_spin.value()
            self._threshold = dlg.thresh_spin.value()
            self._consecutive_count = dlg.consec_spin.value()
            if dlg.reset_requested:
                self.reset_deleted_requested.emit()

    def start_cleanup(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return

        mode: CleanerMode = self.mode_combo.currentData() or "targeted"
        queued = [it for it in self._all_items if it.id in self.selected_ids]
        if mode == "targeted":
            if not queued:
                self.toast_requested.emit("请先勾选要清理的表情", "warning")
                return
            if self._panel_rect is None:
                self.toast_requested.emit("请先点击「框选 QQ 面板区域」", "warning")
                return
        elif mode == "consecutive":
            if self._anchor_point is None:
                self.toast_requested.emit("请先点击「拾取起始清理坐标」", "warning")
                return
        elif mode == "spinner":
            if self._panel_rect is None:
                self.toast_requested.emit("请先点击「框选 QQ 面板区域」", "warning")
                return

        dry_run = self.dry_switch.isChecked()
        if not dry_run:
            ans = QMessageBox.question(
                self,
                "确认同步清理 QQ",
                "已关闭「安全演习模式」，将在 3 秒倒计时后模拟原生右键删除云端收藏（不可撤销）。\n建议先确认重要表情已备份，是否继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return

        from src.automation.cleaner_worker import CleanerConfig, CleanerWorker

        cfg = CleanerConfig(
            mode=mode,
            panel_rect=self._panel_rect,
            anchor_point=self._anchor_point,
            targets=queued,
            consecutive_count=self._consecutive_count,
            dry_run=dry_run,
            action_interval=self._interval,
            match_threshold=self._threshold,
        )
        self._logs.clear()
        self._last_run_was_real = not dry_run
        self.start_btn.setEnabled(False)

        worker = CleanerWorker(cfg, self)
        self._worker = worker
        worker.log_message.connect(self._append_log)
        worker.item_deleted.connect(self.item_deleted.emit)
        worker.finished_summary.connect(self._on_worker_finished)
        self.cleanup_started.emit(worker)
        worker.start()

    def _append_log(self, line: str) -> None:
        self._logs.append(line)

    def _on_worker_finished(self, summary: str) -> None:
        self.start_btn.setEnabled(True)
        self.warmup_btn.setEnabled(True)
        self._logs.append(summary)
        self.cleanup_finished.emit(summary, self._last_run_was_real)

    def start_warmup(self) -> None:
        if (self._worker is not None and self._worker.isRunning()) or (
            self._warmup_worker is not None and self._warmup_worker.isRunning()
        ):
            return
        if self._panel_rect is None:
            self.toast_requested.emit("请先点击「框选 QQ 面板区域」锁定 QQ 表情框", "warning")
            return
        if self._ori_dir is None:
            self.toast_requested.emit("未定位到账号 personal_emoji/Ori 目录", "warning")
            return

        from src.automation.cleaner_worker import WarmupWorker

        self.start_btn.setEnabled(False)
        self.warmup_btn.setEnabled(False)
        worker = WarmupWorker(self._panel_rect, self._ori_dir, parent=self)
        self._warmup_worker = worker
        worker.log_message.connect(self._append_log)
        worker.finished_summary.connect(self._on_warmup_finished)
        self.cleanup_started.emit(worker)
        worker.start()

    def _on_warmup_finished(self, summary: str, new_count: int) -> None:
        self.start_btn.setEnabled(True)
        self.warmup_btn.setEnabled(True)
        self._logs.append(summary)
        self.warmup_finished.emit(summary, new_count)
