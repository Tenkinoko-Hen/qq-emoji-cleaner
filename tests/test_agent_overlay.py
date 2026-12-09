"""Tests for AgentOverlayController (WDA_EXCLUDEFROMCAPTURE, states) and worker pause/resume/hints."""

from __future__ import annotations

import threading
import time

from PySide6.QtWidgets import QApplication

from src.automation.cleaner_worker import CleanerConfig, CleanerWorker
from src.automation.win_input import PhysicalRect
from src.ui.agent_overlay import AgentOverlayController


def test_agent_overlay_lifecycle_and_capture_exclusion():
    app = QApplication.instance() or QApplication([])
    ctrl = AgentOverlayController()

    for mode_key, title in (
        ("real", "QQ 表情管家 · 精准点杀"),
        ("dry_run", "安全演习 · 精准点杀"),
        ("warmup", "QQ 表情管家 · 同步预热"),
    ):
        ctrl.start_session(
            title=title,
            mode_key=mode_key,
            panel_rect=PhysicalRect(120, 120, 440, 330),
        )
        ctrl.set_progress(4, 20)
        ctrl.set_action_hint("锁定第 2 行「删除」· 点击清理")
        app.processEvents()

        assert ctrl.is_active() is True
        assert ctrl.dock.isVisible() is True
        assert ctrl.dock.capture_excluded is True
        assert ctrl.glow.all_excluded is True
        assert ctrl.cursor_tag.capture_excluded is True

        assert not ctrl.dock.grab().isNull()
        assert not ctrl.cursor_tag.grab().isNull()

        ctrl.set_paused(True)
        app.processEvents()
        assert ctrl.dock.takeover_btn.text() == "继续"

        ctrl.set_paused(False)
        app.processEvents()
        assert ctrl.dock.takeover_btn.text() == "接管"

        ctrl.stop_session()
        app.processEvents()
        assert ctrl.is_active() is False
        assert ctrl.dock.isVisible() is False


def test_cleaner_worker_pause_resume_stop_and_action_hints():
    hints: list[str] = []
    pauses: list[bool] = []
    worker = CleanerWorker(CleanerConfig(mode="consecutive", anchor_point=(300, 300), dry_run=True))
    worker.action_hint.connect(lambda txt, _x, _y: hints.append(txt))
    worker.paused_changed.connect(lambda p: pauses.append(p))

    worker.request_pause()
    assert worker.is_paused() is True
    assert pauses[-1] is True
    assert any("暂停" in h for h in hints)

    resumed_flag = threading.Event()

    def waiter() -> None:
        ok = worker._wait_if_paused()
        if ok:
            resumed_flag.set()

    th = threading.Thread(target=waiter, daemon=True)
    th.start()
    time.sleep(0.12)
    assert not resumed_flag.is_set(), "Worker should block while paused"

    worker.request_resume()
    th.join(timeout=2.5)
    assert resumed_flag.is_set(), "Worker should unblock cleanly after resume"
    assert pauses[-1] is False

    # Stopping while paused must unblock immediately and return False
    worker.request_pause()
    stop_res: list[bool] = []
    th2 = threading.Thread(target=lambda: stop_res.append(worker._wait_if_paused()), daemon=True)
    th2.start()
    time.sleep(0.08)
    worker.request_stop()
    th2.join(timeout=1.5)
    assert stop_res == [False]


def test_gallery_click_auto_select_and_shift_range(tmp_path):
    """Verify gallery clicks auto-select into cleanup queue by default and Shift+Click selects a range."""
    from pathlib import Path
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from src.core.emoji_scanner import EmojiItem
    from src.ui.emoji_grid import EmojiGalleryPanel

    app = QApplication.instance() or QApplication([])
    selected: set[str] = set()
    panel = EmojiGalleryPanel(selected)
    panel.resize(780, 520)
    panel.show()

    items = [
        EmojiItem(
            id=f"EMOJI_{i:02d}",
            md5=f"EMOJI_{i:02d}",
            ori_path=Path(tmp_path / f"{i}.jpg"),
            thumb_path=None,
            real_format="JPG",
            size_bytes=1024 * (i + 1),
            mtime=1000.0 - i,
            width=100,
            height=100,
            is_animated=False,
            dhash=0,
        )
        for i in range(10)
    ]
    panel.set_emojis(items)
    app.processEvents()

    assert panel.quick_sel_btn.isChecked() is True
    assert panel.list_view._quick_select_mode is True

    # 1. Single normal click on card #1 auto-selects it
    rect1 = panel.list_view.visualRect(panel.model.index(1, 0))
    ev1 = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(rect1.center()),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    panel.list_view.mousePressEvent(ev1)
    assert selected == {"EMOJI_01"}

    # 2. Shift+Click on card #5 selects range #1..#5 inclusive
    rect5 = panel.list_view.visualRect(panel.model.index(5, 0))
    ev5 = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(rect5.center()),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ShiftModifier,
    )
    panel.list_view.mousePressEvent(ev5)
    assert selected == {"EMOJI_01", "EMOJI_02", "EMOJI_03", "EMOJI_04", "EMOJI_05"}

    # 3. Single normal click on already-selected card #3 unselects #3 cleanly
    rect3 = panel.list_view.visualRect(panel.model.index(3, 0))
    ev3 = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(rect3.center()),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    panel.list_view.mousePressEvent(ev3)
    assert selected == {"EMOJI_01", "EMOJI_02", "EMOJI_04", "EMOJI_05"}

    # 4. Reverse Shift+Click from anchor #3 back to #0 adds #0..#3
    rect0 = panel.list_view.visualRect(panel.model.index(0, 0))
    ev0 = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(rect0.center()),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ShiftModifier,
    )
    panel.list_view.mousePressEvent(ev0)
    assert selected == {"EMOJI_00", "EMOJI_01", "EMOJI_02", "EMOJI_03", "EMOJI_04", "EMOJI_05"}

    panel.close()
    app.processEvents()
