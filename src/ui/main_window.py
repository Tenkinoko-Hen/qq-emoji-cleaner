"""Main window combining Sidebar, Gallery/Dedup, and Right Inspector+Cleaner Console."""

from __future__ import annotations

from pathlib import Path
import sys

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from src.core.backup_bin import list_backup_entries, move_to_backup_bin
from src.core.deleted_store import (
    clear_deleted_map,
    load_deleted_map,
    scan_cache_path,
)
from src.core.emoji_scanner import EmojiItem, scan_account_emojis
from src.core.exporter import export_emojis
from src.core.qq_locator import (
    QQAccount,
    build_custom_account,
    discover_accounts,
    locate_tencent_files_root,
)
from .agent_overlay import AgentOverlayController
from .backup_panel import BackupBinPanel
from .dedup_panel import DedupPanel
from .emoji_grid import EmojiGalleryPanel
from .icons import make_icon, make_pixmap
from .inspector_panel import InspectorCleanPanel
from .theme import (
    ThemeTokens,
    build_stylesheet,
    get_tokens,
    load_theme_name,
    save_theme_name,
)
from .widgets import ToastBanner


class _ScanThread(QThread):
    progress = Signal(int, int)
    completed = Signal(list)

    def __init__(
        self,
        uin: str,
        ori_dir: Path,
        thumb_dir: Path,
        marketface_dir: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.uin = uin
        self.ori_dir = ori_dir
        self.thumb_dir = thumb_dir
        self.marketface_dir = marketface_dir

    def run(self) -> None:
        items = scan_account_emojis(
            self.ori_dir,
            self.thumb_dir,
            self.marketface_dir,
            include_marketface=False,
            progress_cb=lambda cur, tot: self.progress.emit(cur, tot),
            compute_sha256=False,
            cache_path=scan_cache_path(self.uin),
            hidden_deleted=load_deleted_map(self.uin),
        )
        self.completed.emit(items)


class MainWindow(QMainWindow):
    """Primary 3-column closed-loop desktop window for QQ Emoji Cleaner."""

    def __init__(
        self,
        auto_scan: bool = True,
        theme_name: str | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("QQ 表情管家 · QQNT 收藏整理与同步清理")
        self.resize(1340, 840)
        self.setMinimumSize(1080, 680)

        self._theme_name = theme_name or load_theme_name()
        self._tokens: ThemeTokens = get_tokens(self._theme_name)

        self.accounts: list[QQAccount] = []
        self.emojis: list[EmojiItem] = []
        self.selected_ids: set[str] = set()
        self._scan_thread: _ScanThread | None = None
        self._active_worker = None

        central = QWidget()
        self.setCentralWidget(central)
        root_lay = QHBoxLayout(central)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # === COLUMN 1: COMPACT LEFT SIDEBAR ===
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(216)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(12, 16, 12, 14)
        sb_lay.setSpacing(10)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(8)
        self.brand_icon_lbl = QLabel()
        brand_row.addWidget(self.brand_icon_lbl)
        brand_txt = QLabel("QQ 表情管家")
        brand_txt.setStyleSheet("font-size: 15px; font-weight: 700;")
        brand_row.addWidget(brand_txt, stretch=1)
        sb_lay.addLayout(brand_row)

        acc_box = QFrame()
        acc_box.setObjectName("SubPanel")
        acc_lay = QVBoxLayout(acc_box)
        acc_lay.setContentsMargins(8, 8, 8, 8)
        acc_lay.setSpacing(6)

        self.account_combo = QComboBox()
        self.account_combo.currentIndexChanged.connect(self._on_account_changed)
        acc_lay.addWidget(self.account_combo)

        acc_btns = QHBoxLayout()
        acc_btns.setSpacing(6)
        self.pick_dir_btn = QPushButton("目录")
        self.pick_dir_btn.setToolTip("手动选择 personal_emoji 目录")
        self.pick_dir_btn.clicked.connect(self._pick_custom_dir)
        acc_btns.addWidget(self.pick_dir_btn, stretch=1)

        self.rescan_btn = QPushButton("刷新")
        self.rescan_btn.setToolTip("刷新本地收藏列表")
        self.rescan_btn.clicked.connect(self.scan_current_account)
        acc_btns.addWidget(self.rescan_btn, stretch=1)
        acc_lay.addLayout(acc_btns)
        sb_lay.addWidget(acc_box)

        self.nav_buttons: list[QPushButton] = []
        self._nav_specs = [
            ("收藏图库", "grid", 0),
            ("智能去重", "dedup", 1),
            ("备份站", "archive", 2),
        ]
        for label, _icon, idx in self._nav_specs:
            btn = QPushButton(label)
            btn.setObjectName("NavBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=idx: self.switch_page(i))
            sb_lay.addWidget(btn)
            self.nav_buttons.append(btn)

        sb_lay.addStretch(1)

        # Upgraded Storage Overview & Scan Progress Card
        self.health_card = QFrame()
        self.health_card.setObjectName("Card")
        h_lay = QVBoxLayout(self.health_card)
        h_lay.setContentsMargins(12, 12, 12, 12)
        h_lay.setSpacing(6)

        self.health_title = QLabel("存储概览")
        h_lay.addWidget(self.health_title)

        self.health_headline = QLabel("准备扫描...")
        self.health_headline.setWordWrap(True)
        h_lay.addWidget(self.health_headline)

        self.health_stats = QLabel("等待加载数据")
        self.health_stats.setWordWrap(True)
        h_lay.addWidget(self.health_stats)

        self.bar_caption_lbl = QLabel("")
        h_lay.addWidget(self.bar_caption_lbl)

        self.gif_ratio_bar = QProgressBar()
        self.gif_ratio_bar.setTextVisible(False)
        self.gif_ratio_bar.setFixedHeight(8)
        self.gif_ratio_bar.setRange(0, 100)
        self.gif_ratio_bar.setValue(0)
        h_lay.addWidget(self.gif_ratio_bar)
        sb_lay.addWidget(self.health_card)

        util_row = QHBoxLayout()
        util_row.setSpacing(6)
        self.theme_btn = QPushButton("浅色")
        self.theme_btn.setToolTip("一键切换 深色 Obsidian / 浅色 Win11 云母主题")
        self.theme_btn.clicked.connect(self.toggle_theme)
        util_row.addWidget(self.theme_btn)

        self.backup_all_btn = QPushButton("全量备份")
        self.backup_all_btn.setToolTip("一键无损备份全部收藏表情（自动修复真实格式后缀）")
        self.backup_all_btn.clicked.connect(lambda: self._export_items(self.emojis))
        util_row.addWidget(self.backup_all_btn, stretch=1)
        sb_lay.addLayout(util_row)

        root_lay.addWidget(sidebar)

        # === COLUMN 2: CENTER WORKSPACE ===
        self.stack = QStackedWidget()
        self.gallery_panel = EmojiGalleryPanel(self.selected_ids)
        self.dedup_panel = DedupPanel(self.selected_ids)
        self.backup_panel = BackupBinPanel()

        self.stack.addWidget(self.gallery_panel)
        self.stack.addWidget(self.dedup_panel)
        self.stack.addWidget(self.backup_panel)
        root_lay.addWidget(self.stack, stretch=1)

        # === COLUMN 3: RIGHT INSPECTOR + SYNC-CLEAN CONSOLE ===
        self.inspector_panel = InspectorCleanPanel(self.selected_ids)
        root_lay.addWidget(self.inspector_panel)

        self.toast = ToastBanner(self)
        self.agent_overlay = AgentOverlayController(self)
        self.agent_overlay.stop_requested.connect(self._stop_active_worker)
        self.agent_overlay.pause_toggled.connect(self._on_toggle_pause_worker)

        self.gallery_panel.selection_changed.connect(self._on_selection_changed)
        self.dedup_panel.selection_changed.connect(self._on_selection_changed)
        self.gallery_panel.item_focused.connect(self.inspector_panel.set_focused_item)
        self.dedup_panel.item_focused.connect(self.inspector_panel.set_focused_item)
        self.backup_panel.item_focused.connect(self.inspector_panel.set_focused_item)
        self.gallery_panel.export_requested.connect(self._export_items)
        self.gallery_panel.hide_to_backup_requested.connect(self._hide_items_to_backup)
        self.backup_panel.restored_to_gallery.connect(self.scan_current_account)
        self.backup_panel.count_changed.connect(self._on_backup_count_changed)

        self.inspector_panel.toggle_select_requested.connect(self._toggle_id)
        self.inspector_panel.clear_queue_requested.connect(self._clear_queue)
        self.inspector_panel.export_single_requested.connect(self._export_items)
        self.inspector_panel.item_deleted.connect(self._on_cloud_item_deleted)
        self.inspector_panel.cleanup_started.connect(self._on_cleanup_started)
        self.inspector_panel.cleanup_finished.connect(self._on_cleanup_finished)
        self.inspector_panel.warmup_finished.connect(self._on_warmup_finished)
        self.inspector_panel.reset_deleted_requested.connect(self._on_reset_deleted_history)

        self.gallery_panel.toast_requested.connect(self.show_toast)
        self.inspector_panel.toast_requested.connect(self.show_toast)
        self.backup_panel.toast_requested.connect(self.show_toast)

        self.apply_theme(self._theme_name, persist=False)
        self.switch_page(0)

        if auto_scan:
            QTimer.singleShot(50, self.discover_and_load)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "toast"):
            self.toast.reposition()

    def closeEvent(self, event) -> None:
        if hasattr(self, "agent_overlay"):
            self.agent_overlay.stop_session()
        super().closeEvent(event)

    def show_toast(self, message: str, kind: str = "info", duration_ms: int = 2400) -> None:
        self.toast.show_toast(message, kind=kind, duration_ms=duration_ms)

    def toggle_theme(self) -> None:
        next_theme = "light" if self._theme_name == "dark" else "dark"
        self.apply_theme(next_theme, persist=True)
        self.show_toast(
            "已切换为 Win11 浅色云母主题" if next_theme == "light" else "已切换为极客暗夜主题",
            "info",
        )

    def apply_theme(self, theme_name: str, persist: bool = True) -> None:
        self._theme_name = "light" if theme_name == "light" else "dark"
        if persist:
            save_theme_name(self._theme_name)
        t = get_tokens(self._theme_name)
        self._tokens = t

        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_stylesheet(t))

        # Use crisp flagship app_icon.ico in sidebar brand badge if available
        brand_pix = None
        base_res = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
        ico_candidate = base_res / "assets" / "app_icon.ico"
        if ico_candidate.is_file():
            brand_pix = QIcon(str(ico_candidate)).pixmap(26, 26)
        if brand_pix is not None and not brand_pix.isNull():
            self.brand_icon_lbl.setPixmap(brand_pix)
        else:
            self.brand_icon_lbl.setPixmap(make_pixmap("logo", t.accent, 22))
        self.pick_dir_btn.setIcon(make_icon("folder", t.text_secondary, 14))
        self.rescan_btn.setIcon(make_icon("refresh", t.text_secondary, 14))
        self.backup_all_btn.setIcon(make_icon("download", t.text_primary, 14))

        if t.is_dark:
            self.theme_btn.setText("浅色")
            self.theme_btn.setIcon(make_icon("sun", t.accent, 14))
        else:
            self.theme_btn.setText("深色")
            self.theme_btn.setIcon(make_icon("moon", t.accent, 14))

        self.health_title.setStyleSheet(
            f"color: {t.text_muted}; font-size: 11px; font-weight: 600; border: none; background: transparent;"
        )
        self.health_headline.setStyleSheet(
            f"color: {t.text_primary}; font-size: 14px; font-weight: 700; border: none; background: transparent;"
        )
        self.health_stats.setStyleSheet(
            f"color: {t.text_secondary}; font-size: 12px; border: none; background: transparent;"
        )
        self.bar_caption_lbl.setStyleSheet(
            f"color: {t.accent}; font-size: 11px; font-weight: 600; border: none; background: transparent;"
        )

        for (label, icon_name, idx), btn in zip(self._nav_specs, self.nav_buttons):
            active = self.stack.currentIndex() == idx
            col = t.accent if active else t.text_secondary
            btn.setIcon(make_icon(icon_name, col, 16))
            if not btn.text():
                btn.setText(label)

        self.gallery_panel.apply_theme(t)
        self.dedup_panel.apply_theme(t)
        self.backup_panel.apply_theme(t)
        self.inspector_panel.apply_theme(t)
        self.toast.set_tokens(t)

    def switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        t = self._tokens
        for (_label, icon_name, idx), btn in zip(self._nav_specs, self.nav_buttons):
            active = idx == index
            btn.setProperty("active", "true" if active else "false")
            btn.setIcon(make_icon(icon_name, t.accent if active else t.text_secondary, 16))
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.inspector_panel.setVisible(True)
        if index == 2:
            self.backup_panel.refresh()

    def discover_and_load(self) -> None:
        root = locate_tencent_files_root()
        if root is not None:
            self.accounts = discover_accounts(root)
        self._populate_accounts()
        if self.accounts:
            self.scan_current_account()
        else:
            self.health_headline.setText("未检测到账号")
            self.health_stats.setText("请点击上方「目录」手动选择")

    def _populate_accounts(self) -> None:
        self.account_combo.blockSignals(True)
        self.account_combo.clear()
        for acc in self.accounts:
            self.account_combo.addItem(f"{acc.uin} ({acc.item_count})", acc)
        self.account_combo.blockSignals(False)

    def _current_uin(self) -> str:
        acc: QQAccount | None = self.account_combo.currentData()
        return acc.uin if acc is not None else "default"

    def _on_account_changed(self, _idx: int) -> None:
        self.scan_current_account()

    def _pick_custom_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择 QQNT personal_emoji 或 Ori 目录")
        if not chosen:
            return
        acc = build_custom_account(Path(chosen))
        if acc is None:
            QMessageBox.warning(self, "目录无效", "所选目录下未找到 personal_emoji/Ori 文件夹。")
            return
        self.accounts.insert(0, acc)
        self._populate_accounts()
        self.account_combo.setCurrentIndex(0)
        self.scan_current_account()

    def scan_current_account(self) -> None:
        acc: QQAccount | None = self.account_combo.currentData()
        if acc is None:
            return
        if self._scan_thread is not None and self._scan_thread.isRunning():
            return
        self.rescan_btn.setEnabled(False)
        self.health_headline.setText(f"正在扫描 {acc.uin}...")
        self.health_stats.setText("读取缓存中...")
        self.bar_caption_lbl.setText("扫描进度 0%")
        self.gif_ratio_bar.setRange(0, 100)
        self.gif_ratio_bar.setValue(0)
        self.gallery_panel.set_scan_progress(1, 100)

        self._scan_thread = _ScanThread(
            acc.uin, acc.ori_dir, acc.thumb_dir, acc.marketface_dir, self
        )
        self._scan_thread.progress.connect(self._on_scan_progress)
        self._scan_thread.completed.connect(self._on_scan_completed)
        self._scan_thread.start()

    def _on_scan_progress(self, cur: int, tot: int) -> None:
        safe_tot = max(1, tot)
        pct = int(round(cur * 100 / safe_tot))
        self.health_headline.setText(f"{cur} / {tot}")
        self.bar_caption_lbl.setText(f"正在扫描 {pct}%")
        self.gif_ratio_bar.setRange(0, safe_tot)
        self.gif_ratio_bar.setValue(cur)
        self.gallery_panel.set_scan_progress(cur, safe_tot)

    def load_items_directly(self, items: list[EmojiItem]) -> None:
        """Load pre-scanned EmojiItem list (used by tests and synchronous loading)."""
        self._on_scan_completed(items)

    def _on_scan_completed(self, items: list[EmojiItem]) -> None:
        self.rescan_btn.setEnabled(True)
        self.gallery_panel.set_scan_progress(0, 0)
        self.emojis = items
        self.selected_ids.clear()
        self._sync_panels_with_emojis()
        self.backup_panel.set_account(self._current_uin())

    def _sync_panels_with_emojis(self) -> None:
        self.gallery_panel.set_emojis(self.emojis)
        self.gallery_panel.notify_selection_updated()
        self.dedup_panel.set_emojis(self.emojis)
        acc: QQAccount | None = self.account_combo.currentData()
        if acc is not None:
            acc.item_count = len(self.emojis)
            idx = self.account_combo.currentIndex()
            if idx >= 0:
                self.account_combo.setItemText(idx, f"{acc.uin} ({acc.item_count})")
        ori_dir = acc.ori_dir if acc is not None else None
        self.inspector_panel.set_emojis(self.emojis, ori_dir=ori_dir)
        self._update_health_summary()

    def _toggle_id(self, item_id: str) -> None:
        if item_id in self.selected_ids:
            self.selected_ids.remove(item_id)
        else:
            self.selected_ids.add(item_id)
        self._on_selection_changed()

    def _clear_queue(self) -> None:
        self.selected_ids.clear()
        self._on_selection_changed()

    def _on_selection_changed(self) -> None:
        self.gallery_panel.notify_selection_updated()
        self.inspector_panel.refresh_queue_ui()
        self._update_health_summary()

    def _on_cloud_item_deleted(self, item_id: str) -> None:
        deleted_item = next((it for it in self.emojis if it.id == item_id), None)
        if deleted_item is not None:
            move_to_backup_bin(self._current_uin(), deleted_item, reason="qq_deleted")
            self.emojis = [it for it in self.emojis if it.id != item_id]
        self.selected_ids.discard(item_id)
        self._sync_panels_with_emojis()
        self.backup_panel.refresh()
        if self.inspector_panel._focused_item is not None and self.inspector_panel._focused_item.id == item_id:
            self.inspector_panel.set_focused_item(self.emojis[0] if self.emojis else None)

    def _hide_items_to_backup(self, items: list[EmojiItem]) -> None:
        if not items:
            return
        uin = self._current_uin()
        moved_ids: set[str] = set()
        for it in items:
            if move_to_backup_bin(uin, it, reason="hidden_old") is not None:
                moved_ids.add(it.id)
        if not moved_ids:
            return
        self.emojis = [it for it in self.emojis if it.id not in moved_ids]
        self.selected_ids.difference_update(moved_ids)
        self._sync_panels_with_emojis()
        self.backup_panel.refresh()
        self.show_toast(
            f"已隐藏 {len(moved_ids)} 个并移入「备份站」，可在备份站恢复或二次彻底删除",
            "success",
            duration_ms=4200,
        )

    def _on_backup_count_changed(self, count: int) -> None:
        if len(self.nav_buttons) >= 3:
            self.nav_buttons[2].setText(f"备份站  ({count})")

    def _update_health_summary(self) -> None:
        total = len(self.emojis)
        total_mb = sum(it.size_bytes for it in self.emojis) / (1024 * 1024)
        gif_cnt = sum(1 for it in self.emojis if it.real_format == "GIF")
        static_cnt = max(0, total - gif_cnt)
        sel_cnt = len(self.selected_ids)

        self.nav_buttons[0].setText(f"收藏图库  ({total})")
        self.health_headline.setText(f"{total} 张 · {total_mb:.1f} MB")
        self.health_stats.setText(f"GIF {gif_cnt} · 静图 {static_cnt} · 待删 {sel_cnt}")
        ratio = int(round((gif_cnt / float(total)) * 100)) if total > 0 else 0
        self.bar_caption_lbl.setText(f"动图占比 {ratio}%")
        self.gif_ratio_bar.setRange(0, 100)
        self.gif_ratio_bar.setValue(ratio)

    def _on_cleanup_started(self, worker) -> None:
        self._active_worker = worker
        if hasattr(worker, "config"):
            cfg = worker.config
            mode_key = "dry_run" if cfg.dry_run else "real"
            mode_names = {
                "targeted": "精准点杀",
                "consecutive": "连续批删",
                "spinner": "转圈清理",
            }
            mode_cn = mode_names.get(cfg.mode, "同步清理")
            title = f"安全演习 · {mode_cn}" if cfg.dry_run else f"QQ 表情管家 · {mode_cn}"
            panel_rect = cfg.panel_rect
            anchor_point = cfg.anchor_point
        else:
            mode_key = "warmup"
            title = "QQ 表情管家 · 同步预热"
            panel_rect = getattr(worker, "panel_rect", None)
            anchor_point = None

        worker.log_message.connect(self.agent_overlay.set_status)
        if hasattr(worker, "action_hint"):
            worker.action_hint.connect(self.agent_overlay.set_action_hint)
        worker.progress_changed.connect(self.agent_overlay.set_progress)
        if hasattr(worker, "paused_changed"):
            worker.paused_changed.connect(self.agent_overlay.set_paused)

        self.showMinimized()
        self.agent_overlay.start_session(
            title=title,
            mode_key=mode_key,
            panel_rect=panel_rect,
            anchor_point=anchor_point,
        )

    def _on_toggle_pause_worker(self, paused: bool) -> None:
        if self._active_worker is None or not self._active_worker.isRunning():
            return
        if paused:
            if hasattr(self._active_worker, "request_pause"):
                self._active_worker.request_pause()
        else:
            if hasattr(self._active_worker, "request_resume"):
                self._active_worker.request_resume()

    def _stop_active_worker(self) -> None:
        if self._active_worker is not None and self._active_worker.isRunning():
            self.agent_overlay.set_status("正在中止任务...")
            self._active_worker.request_stop()

    def _on_cleanup_finished(self, summary: str, was_real_cleanup: bool) -> None:
        self._active_worker = None
        self.agent_overlay.stop_session()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if was_real_cleanup:
            self._sync_panels_with_emojis()
            self.backup_panel.refresh()
            rem = len(self.selected_ids)
            if rem > 0:
                self.show_toast(
                    f"{summary} 已删表情已隐藏并备份至「备份站」，剩余 {rem} 个留在待删队列",
                    "info",
                    duration_ms=5200,
                )
            else:
                self.show_toast(
                    f"{summary} 已删表情已隐藏并暂存「备份站」，可前往二次彻底清空",
                    "success",
                    duration_ms=5200,
                )
        else:
            self.show_toast(summary, "success", duration_ms=4500)

    def _on_warmup_finished(self, summary: str, _new_count: int) -> None:
        self._active_worker = None
        self.agent_overlay.stop_session()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.show_toast(summary, "success", duration_ms=4500)
        self.scan_current_account()

    def _on_reset_deleted_history(self) -> None:
        clear_deleted_map(self._current_uin())
        self.show_toast("已清除已删过滤记录，正在重新扫描...", "info")
        self.scan_current_account()

    def _export_items(self, items: list[EmojiItem]) -> None:
        if not items:
            self.show_toast("当前没有可导出的表情", "warning")
            return
        dest = QFileDialog.getExistingDirectory(self, "选择无损备份导出目录")
        if not dest:
            return
        res = export_emojis(items, Path(dest))
        self.show_toast(
            f"备份完成：导出 {res.exported_count} 个，跳过 {res.skipped_count} 个",
            "success",
            duration_ms=3500,
        )
