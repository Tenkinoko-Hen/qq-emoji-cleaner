"""Background QThread worker for safe zero-injection QQNT emoji batch cleanup."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import random
import threading
import time
from typing import Literal

import numpy as np
from PySide6.QtCore import QThread, Signal
from pynput import keyboard

from src.core.emoji_scanner import EmojiItem
from .matcher import (
    FastBatchMatcher,
    detect_center_toast,
    detect_scrollable_viewport,
    detect_spinner_tiles,
    estimate_vertical_scroll_px,
    frames_similar,
    prepare_template,
    sample_panel_background,
)
from .menu_detector import detect_delete_menu_target
from .win_input import (
    PhysicalRect,
    capture_region_bgr,
    clamp_rect_to_screen,
    ensure_dpi_aware,
    get_virtual_screen_bounds,
    left_click,
    move_cursor,
    right_click,
    right_click_here,
    scroll_wheel,
)

CleanerMode = Literal["targeted", "consecutive", "spinner"]


@dataclass(slots=True)
class CleanerConfig:
    """Configuration for CleanerWorker execution."""

    mode: CleanerMode
    panel_rect: PhysicalRect | None = None
    anchor_point: tuple[int, int] | None = None
    targets: list[EmojiItem] | None = None
    consecutive_count: int = 10
    dry_run: bool = True
    action_interval: float = 0.55
    match_threshold: float = 0.83
    cols: int = 6
    scroll_notches: int = -4
    countdown_seconds: int = 3


def _wait_scroll_settled(
    rect: PhysicalRect,
    min_wait: float,
    max_wait: float,
    stop_event: threading.Event,
    sleep_fn,
) -> np.ndarray | None:
    """Wait until QQNT smooth scroll animation settles and adjacent frames match."""
    if min_wait > 0 and not sleep_fn(min_wait):
        return None
    f1 = capture_region_bgr(rect)
    deadline = time.monotonic() + max(0.05, max_wait - min_wait)
    while not stop_event.is_set():
        if not sleep_fn(0.08):
            return None
        f2 = capture_region_bgr(rect)
        if frames_similar(f1, f2, threshold=0.992):
            return f2
        f1 = f2
        if time.monotonic() >= deadline:
            return f1
    return None


def _adaptive_scroll_step_impl(
    rect: PhysicalRect,
    prev_img: np.ndarray,
    cur_notches: int,
    settle_s: float,
    cols: int,
    stop_event: threading.Event,
    sleep_fn,
    log_fn,
    hint_fn,
    direction: int = -1,
) -> tuple[np.ndarray | None, int, int]:
    """Scroll adaptively (direction < 0 down, > 0 up) aiming for 38%~76% panel height per step."""
    cx, cy = rect.center
    step_dir = -1 if direction < 0 else 1
    mag = max(2, abs(cur_notches))
    notches = step_dir * mag
    if not scroll_wheel(cx, cy, notches=notches, stop_event=stop_event):
        return None, notches, -1
    move_cursor(rect.x + 2, rect.y + 2)
    next_img = _wait_scroll_settled(
        rect,
        min_wait=max(0.18, settle_s - 0.08),
        max_wait=max(settle_s + 0.30, 0.55),
        stop_event=stop_event,
        sleep_fn=sleep_fn,
    )
    if next_img is None:
        return None, notches, -1

    dy = estimate_vertical_scroll_px(prev_img, next_img, direction=step_dir)
    ph = max(60, rect.height)

    # Case 1: Overshoot (> ~76% height jumped) -> pull back slightly so no row is skipped
    if dy is None:
        pull_back = -step_dir * max(1, mag // 3)
        if not scroll_wheel(cx, cy, notches=pull_back, stop_event=stop_event):
            return None, notches, -1
        move_cursor(rect.x + 2, rect.y + 2)
        next_img = _wait_scroll_settled(
            rect,
            min_wait=0.22,
            max_wait=0.45,
            stop_event=stop_event,
            sleep_fn=sleep_fn,
        )
        if next_img is None:
            return None, notches, -1
        new_notches = step_dir * max(2, mag - 1)
        log_fn(f"↩️ 滚动幅度偏大，已微调回拉防漏，步长调整为 {abs(new_notches)} 格")
        dy_re = estimate_vertical_scroll_px(prev_img, next_img, direction=step_dir)
        return next_img, new_notches, (dy_re if dy_re is not None else int(ph * 0.68))

    # Case 2: No movement (dy == 0) -> wait if lazy-loading spinners, else try firmer scroll nudge
    if dy == 0:
        if detect_spinner_tiles(next_img, cols=cols):
            hint_fn("检测到表情懒加载中，稍候片刻...", cx, cy)
            if not sleep_fn(0.85):
                return None, notches, -1
            next_img = capture_region_bgr(rect)
            dy_lazy = estimate_vertical_scroll_px(prev_img, next_img, direction=step_dir)
            if dy_lazy is not None and dy_lazy > 0:
                return next_img, notches, dy_lazy

        firmer = step_dir * min(10, mag + 2)
        if not scroll_wheel(cx, cy, notches=firmer, stop_event=stop_event):
            return None, notches, -1
        move_cursor(rect.x + 2, rect.y + 2)
        next_img = _wait_scroll_settled(
            rect,
            min_wait=0.30,
            max_wait=0.58,
            stop_event=stop_event,
            sleep_fn=sleep_fn,
        )
        if next_img is None:
            return None, notches, -1
        dy_firm = estimate_vertical_scroll_px(prev_img, next_img, direction=step_dir)
        if dy_firm is None or dy_firm > 0:
            log_fn(f"⚡ 检测到翻页未触发加载，已加大滚动触发至 {abs(firmer)} 格")
            return next_img, firmer, (dy_firm if dy_firm is not None else int(ph * 0.55))
        return next_img, notches, 0

    # Case 3: Undershoot (0 < dy < 38% panel height) -> top up proportionally & calibrate notches
    if dy < ph * 0.38:
        px_per_notch = max(14.0, dy / float(max(1, mag)))
        extra = max(1, min(4, int(round((ph * 0.58 - dy) / px_per_notch))))
        if not scroll_wheel(cx, cy, notches=step_dir * extra, stop_event=stop_event):
            return None, notches, -1
        move_cursor(rect.x + 2, rect.y + 2)
        next_img = _wait_scroll_settled(
            rect,
            min_wait=0.24,
            max_wait=0.48,
            stop_event=stop_event,
            sleep_fn=sleep_fn,
        )
        if next_img is None:
            return None, notches, -1
        new_notches = step_dir * min(10, mag + max(1, (extra + 1) // 2))
        log_fn(f"⚡ 滚动幅度偏小 ({dy}px)，已补滚并自动校准步长为 {abs(new_notches)} 格")
        dy_re = estimate_vertical_scroll_px(prev_img, next_img, direction=step_dir)
        return next_img, new_notches, (dy_re if dy_re is not None else int(ph * 0.58))

    # Case 4: Sweet spot (38%..76% panel height)
    return next_img, notches, dy


def _adaptive_scroll_down_impl(
    rect: PhysicalRect,
    prev_img: np.ndarray,
    cur_notches: int,
    settle_s: float,
    cols: int,
    stop_event: threading.Event,
    sleep_fn,
    log_fn,
    hint_fn,
) -> tuple[np.ndarray | None, int, int]:
    """Scroll down adaptively aiming for 38%~76% panel height per step."""
    return _adaptive_scroll_step_impl(
        rect=rect,
        prev_img=prev_img,
        cur_notches=cur_notches,
        settle_s=settle_s,
        cols=cols,
        stop_event=stop_event,
        sleep_fn=sleep_fn,
        log_fn=log_fn,
        hint_fn=hint_fn,
        direction=-1,
    )


class CleanerWorker(QThread):
    """Executes visual batch cleanup with Esc emergency stop and Dry-Run support."""

    log_message = Signal(str)
    progress_changed = Signal(int, int)
    action_hint = Signal(str, int, int)
    paused_changed = Signal(bool)
    item_deleted = Signal(str)  # emits EmojiItem.id when deleted in targeted mode
    finished_summary = Signal(str)

    def __init__(self, config: CleanerConfig, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._resumed_recently = False
        self._esc_listener: keyboard.Listener | None = None

    def request_stop(self) -> None:
        """Signal the worker to abort immediately."""
        self._stop_event.set()
        self._pause_event.clear()

    def request_pause(self) -> None:
        """Pause automated control so the user can take over the mouse."""
        if not self._pause_event.is_set():
            self._pause_event.set()
            self.paused_changed.emit(True)
            self.action_hint.emit("已暂停 · 您正在手动接管", -1, -1)
            self.log_message.emit("⏸️ 已暂停自动控制，您现在可以手动接管鼠标（点击「继续」恢复，Esc 终止）。")

    def request_resume(self) -> None:
        """Resume automated control after user takeover."""
        if self._pause_event.is_set():
            self._resumed_recently = True
            self._pause_event.clear()
            self.paused_changed.emit(False)
            self.action_hint.emit("即将恢复自动控制...", -1, -1)
            self.log_message.emit("▶️ 已恢复自动控制...")

    def toggle_pause(self) -> bool:
        """Toggle pause state and return True if now paused."""
        if self._pause_event.is_set():
            self.request_resume()
            return False
        self.request_pause()
        return True

    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    def _wait_if_paused(self) -> bool:
        """Block cleanly while paused; return False if stopped."""
        if not self._pause_event.is_set():
            return not self._stop_event.is_set()
        while self._pause_event.is_set() and not self._stop_event.is_set():
            time.sleep(0.05)
        if self._stop_event.is_set():
            return False
        return self._sleep(0.65)

    def _start_esc_listener(self) -> None:
        """Start global Esc key listener for emergency stop."""
        def on_press(key):
            if key == keyboard.Key.esc:
                self.log_message.emit("🛑 检测到全局 Esc 急停按键，正在立即中止！")
                self._stop_event.set()
                self._pause_event.clear()
                return False
            return True

        self._esc_listener = keyboard.Listener(on_press=on_press)
        self._esc_listener.daemon = True
        self._esc_listener.start()

    def _stop_esc_listener(self) -> None:
        if self._esc_listener is not None:
            try:
                self._esc_listener.stop()
            except Exception:
                pass
            self._esc_listener = None

    def _sleep(self, seconds: float) -> bool:
        """Interruptible sleep."""
        deadline = time.monotonic() + max(0.0, seconds)
        while not self._stop_event.is_set():
            rem = deadline - time.monotonic()
            if rem <= 0:
                return True
            time.sleep(min(0.03, rem))
        return False

    def _wait_for_toast_clear(
        self,
        rect: PhysicalRect,
        bg_bgr: tuple[int, int, int] | None,
        min_wait: float = 0.25,
        max_wait: float = 3.5,
        appear_wait: float = 0.0,
    ) -> bool:
        """Wait for QQNT's cloud-RTT '✓ 删除成功' toast to appear (if appear_wait>0) and clear."""
        if min_wait > 0 and not self._sleep(min_wait):
            return False
        start_t = time.monotonic()
        appear_deadline = start_t + max(0.0, appear_wait)
        deadline = start_t + max(0.2, max_wait - min_wait)
        saw_toast = False
        while not self._stop_event.is_set():
            cur = capture_region_bgr(rect)
            if detect_center_toast(cur, bg_bgr):
                if not saw_toast:
                    saw_toast = True
                    self.action_hint.emit("等待「删除成功」弹窗消失...", -1, -1)
            else:
                if saw_toast:
                    if not self._sleep(0.16):
                        return False
                    if appear_wait > 0 and detect_center_toast(capture_region_bgr(rect), bg_bgr):
                        saw_toast = True
                    else:
                        return True
                elif appear_wait <= 0.0 or time.monotonic() >= appear_deadline:
                    return True
            if time.monotonic() >= deadline:
                return not self._stop_event.is_set()
            if not self._sleep(0.10):
                return False
        return False

    def _adaptive_scroll_down(
        self,
        rect: PhysicalRect,
        prev_img: np.ndarray,
        cur_notches: int,
        settle_s: float = 0.32,
        direction: int = -1,
    ) -> tuple[np.ndarray | None, int, int]:
        return _adaptive_scroll_step_impl(
            rect=rect,
            prev_img=prev_img,
            cur_notches=cur_notches,
            settle_s=settle_s,
            cols=self.config.cols,
            stop_event=self._stop_event,
            sleep_fn=self._sleep,
            log_fn=self.log_message.emit,
            hint_fn=self.action_hint.emit,
            direction=direction,
        )

    def _perform_right_click_delete(self, abs_x: int, abs_y: int) -> bool:
        """Hover tile, capture baseline, right-click in-place, locate Row 2 ('删除'), and click or dry-run hover."""
        jx = abs_x + random.randint(-2, 2)
        jy = abs_y + random.randint(-2, 2)
        local_rect = clamp_rect_to_screen(
            PhysicalRect(x=jx - 220, y=jy - 260, width=440, height=520)
        )

        # Hover onto the tile BEFORE capturing before_img so QQNT's hover highlight is already settled
        self.action_hint.emit("命中目标 · 悬停准备右键", jx, jy)
        move_cursor(jx, jy)
        if not self._sleep(0.14):
            return False

        self.action_hint.emit("打开右键菜单 · 识别 3 行选项", jx, jy)
        before_img = capture_region_bgr(local_rect)
        if not right_click_here(self._stop_event):
            return False
        if not self._sleep(0.28):
            return False
        after_img = capture_region_bgr(local_rect)

        menu = detect_delete_menu_target(
            before_img,
            after_img,
            offset_x=local_rect.x,
            offset_y=local_rect.y,
            click_x=jx,
            click_y=jy,
        )
        # In dry-run, a previous open menu may consume the first right click to dismiss itself
        if menu is None and self.config.dry_run:
            if not self._sleep(0.12):
                return False
            before_img = capture_region_bgr(local_rect)
            if not right_click_here(self._stop_event):
                return False
            if not self._sleep(0.28):
                return False
            after_img = capture_region_bgr(local_rect)
            menu = detect_delete_menu_target(
                before_img,
                after_img,
                offset_x=local_rect.x,
                offset_y=local_rect.y,
                click_x=jx,
                click_y=jy,
            )

        if menu is None:
            self.log_message.emit(
                f"⚠️ 在 ({jx}, {jy}) 未识别出有效的 3 行右键菜单，已安全跳过（防误点）。"
            )
            return False

        if self.config.dry_run:
            self.action_hint.emit("演习定位「删除」· 请核对高亮", menu.delete_x, menu.delete_y)
            move_cursor(menu.delete_x, menu.delete_y)
            self.log_message.emit(
                f"🧪 [演习模式] 命中 ({jx}, {jy}) -> 菜单({menu.menu_x},{menu.menu_y} {menu.menu_w}×{menu.menu_h}) "
                f"3行Y={menu.row_centers} -> 光标已悬停「删除」({menu.delete_x}, {menu.delete_y})（请肉眼核对高亮，未点击）"
            )
            self._sleep(0.55)
            return True

        self.action_hint.emit("锁定第 2 行「删除」· 点击清理", menu.delete_x, menu.delete_y)
        if not left_click(menu.delete_x, menu.delete_y, self._stop_event, jitter=1):
            return False
        self.log_message.emit(
            f"🗑️ 已执行删除: ({jx}, {jy}) -> 菜单({menu.menu_x},{menu.menu_y} {menu.menu_w}×{menu.menu_h}) "
            f"3行Y={menu.row_centers} -> 点击「删除」({menu.delete_x}, {menu.delete_y})"
        )
        return True

    def _run_countdown(self) -> bool:
        secs = max(0, self.config.countdown_seconds)
        for s in range(secs, 0, -1):
            if not self._wait_if_paused():
                return False
            self.action_hint.emit(f"{s} 秒后开始控制 · 按 Esc 急停", -1, -1)
            self.log_message.emit(f"⏳ {s} 秒后开始执行，请将 QQ 收藏表情面板保持在前台可见（随时按 Esc 急停）...")
            if not self._sleep(1.0):
                return False
        return self._wait_if_paused()

    def _scroll_to_top(self, rect: PhysicalRect) -> PhysicalRect:
        """Scroll up to top of QQNT emoji list and auto-detect pure scrollable grid bounds."""
        cx, cy = rect.center
        self.action_hint.emit("回到 QQ 收藏面板顶部...", cx, cy)
        self.log_message.emit("🔝 正在回到 QQ 收藏面板顶部，确保从第 1 行开始全量扫描...")
        best_span: tuple[int, int] | None = None
        for _ in range(15):
            if not self._wait_if_paused():
                break
            prev_img = capture_region_bgr(rect)
            if not scroll_wheel(cx, cy, notches=6, stop_event=self._stop_event):
                break
            if not self._sleep(0.28):
                break
            next_img = capture_region_bgr(rect)
            if frames_similar(prev_img, next_img, threshold=0.995):
                break
            span = detect_scrollable_viewport(prev_img, next_img)
            if span is not None:
                if best_span is None:
                    best_span = span
                else:
                    best_span = (min(best_span[0], span[0]), max(best_span[1], span[1]))

        if best_span is not None:
            y0, y1 = best_span
            active = PhysicalRect(rect.x, rect.y + y0, rect.width, y1 - y0)
            self.log_message.emit(
                f"📐 已自动剥离静态底栏/边距，锁定纯滚动表情区: {active.width}×{active.height}px"
            )
            return active
        return rect

    def _run_targeted(self) -> str:
        rect = self.config.panel_rect
        targets = list(self.config.targets or [])
        if rect is None or not targets:
            return "未指定面板区域或待清理队列为空。"

        active_rect = rect
        if not self.config.dry_run:
            active_rect = self._scroll_to_top(rect)
            if self._stop_event.is_set():
                return "已由用户中止。"
        viewport_locked = active_rect != rect

        panel_img = capture_region_bgr(active_rect)
        bg_bgr = sample_panel_background(panel_img)
        cell_w = active_rect.width / float(max(1, self.config.cols))

        prepared: list[tuple[EmojiItem, np.ndarray]] = []
        for item in targets:
            src_path = (
                item.thumb_path
                if (item.thumb_path is not None and item.thumb_path.is_file())
                else item.ori_path
            )
            if src_path is None or not src_path.is_file():
                self.log_message.emit(f"⚠️ 跳过无可用图片缓存条目: {item.md5}")
                continue
            tpl = prepare_template(src_path, bg_bgr)
            if tpl is not None:
                prepared.append((item, tpl))

        if not prepared:
            return "没有可用的缩略图模板可供匹配。"

        batch_matcher = FastBatchMatcher(
            panel_img.shape,
            cell_w,
            [tpl for _, tpl in prepared],
            cols=self.config.cols,
        )
        active_indices: list[int] = list(range(len(prepared)))

        total = len(prepared)
        done = 0
        consecutive_same_scrolls = 0
        retry_counts: dict[str, int] = {}
        self.progress_changed.emit(0, total)

        # Track dry-run matched IDs so dry-run doesn't loop forever on the same page
        dry_seen_ids: set[str] = set()
        cached_panel_img: np.ndarray | None = None
        cur_notches = self.config.scroll_notches
        pass_num = 1
        direction = -1
        pass_threshold = self.config.match_threshold

        while active_indices and self._wait_if_paused():
            if self._resumed_recently:
                self._resumed_recently = False
                batch_matcher.reset_scale_lock()
                cached_panel_img = None

            query_indices = [
                idx
                for idx in active_indices
                if not (self.config.dry_run and prepared[idx][0].id in dry_seen_ids)
            ]
            if not query_indices:
                break

            if cached_panel_img is not None:
                panel_img = cached_panel_img
                cached_panel_img = None
            else:
                # Park cursor at neutral corner before capture so hover doesn't distort tile appearance
                self.action_hint.emit("扫描当前页目标表情...", active_rect.x + 2, active_rect.y + 2)
                move_cursor(active_rect.x + 2, active_rect.y + 2)
                if not self._sleep(0.08):
                    break
                panel_img = capture_region_bgr(active_rect)

            # Pre-scan toast guard: never scan or right-click while '✓ 删除成功' occludes center tiles
            if not self.config.dry_run and detect_center_toast(panel_img, bg_bgr):
                if not self._wait_for_toast_clear(
                    active_rect, bg_bgr, min_wait=0.0, max_wait=3.5, appear_wait=0.0
                ):
                    break
                move_cursor(active_rect.x + 2, active_rect.y + 2)
                if not self._sleep(0.06):
                    break
                panel_img = capture_region_bgr(active_rect)

            hit = batch_matcher.find_first(
                panel_img,
                query_indices,
                threshold=pass_threshold,
            )

            if hit is not None:
                matched_idx, matched_res = hit
                if not self._wait_if_paused():
                    break
                consecutive_same_scrolls = 0
                item, _ = prepared[matched_idx]
                abs_x = active_rect.x + matched_res.cx
                abs_y = active_rect.y + matched_res.cy
                self.log_message.emit(
                    f"🎯 匹配成功 [{item.md5[:8]}...] 相似度={matched_res.score:.3f} 位置=({abs_x}, {abs_y})"
                )
                ok = self._perform_right_click_delete(abs_x, abs_y)
                cached_panel_img = None
                if self.config.dry_run:
                    dry_seen_ids.add(item.id)
                    if ok:
                        done += 1
                        self.progress_changed.emit(done, total)
                else:
                    if ok:
                        active_indices.remove(matched_idx)
                        done += 1
                        self.item_deleted.emit(item.id)
                        self.progress_changed.emit(done, total)
                        # Wait past cloud RTT for QQNT '✓ 删除成功' toast to appear & vanish cleanly
                        if not self._wait_for_toast_clear(
                            active_rect,
                            bg_bgr,
                            min_wait=0.22,
                            max_wait=3.5,
                            appear_wait=0.65,
                        ):
                            break
                        continue
                    else:
                        if not self._wait_for_toast_clear(active_rect, bg_bgr, min_wait=0.20, max_wait=3.5):
                            break
                        if not self._sleep(0.28):
                            break
                        cnt = retry_counts.get(item.id, 0) + 1
                        retry_counts[item.id] = cnt
                        if cnt >= 3:
                            active_indices.remove(matched_idx)

                delay = self.config.action_interval + random.uniform(0.05, 0.20)
                if not self._sleep(delay):
                    break
                continue

            # No visible match on current page -> adaptive scroll with overlap guarantee
            if not self._wait_if_paused():
                break
            prev_img = panel_img
            cx, cy = active_rect.center
            scroll_verb = "向下" if direction < 0 else "向上补漏"
            self.action_hint.emit(f"{scroll_verb}滚动面板查找下一批...", cx, cy)
            self.log_message.emit(
                f"📜 当前页无匹配目标，{scroll_verb}自适应滚动（步长 {abs(cur_notches)} 格）..."
            )
            next_img, cur_notches, dy = self._adaptive_scroll_down(
                active_rect, prev_img, cur_notches, settle_s=0.32, direction=direction
            )
            if next_img is None or dy < 0:
                break

            if not viewport_locked and not frames_similar(prev_img, next_img, threshold=0.995):
                span = detect_scrollable_viewport(prev_img, next_img)
                if span is not None:
                    y0, y1 = span
                    active_rect = PhysicalRect(
                        active_rect.x, active_rect.y + y0, active_rect.width, y1 - y0
                    )
                    viewport_locked = True
                    cached_panel_img = next_img[y0:y1, :].copy()
                    prev_lock = batch_matcher.locked_ratio
                    batch_matcher = FastBatchMatcher(
                        cached_panel_img.shape,
                        cell_w,
                        [tpl for _, tpl in prepared],
                        cols=self.config.cols,
                    )
                    batch_matcher.locked_ratio = prev_lock
                    consecutive_same_scrolls = 0
                    self.log_message.emit(
                        f"📐 已自动剥离静态底栏/边距，锁定纯滚动表情区: {active_rect.width}×{active_rect.height}px"
                    )
                    continue

            if dy == 0 and frames_similar(prev_img, next_img, threshold=0.995):
                consecutive_same_scrolls += 1
                if consecutive_same_scrolls >= 2:
                    if pass_num == 1:
                        if not self.config.dry_run and active_indices:
                            pass_num = 2
                            direction = 1
                            consecutive_same_scrolls = 0
                            cached_panel_img = None
                            retry_counts.clear()
                            cur_notches = abs(cur_notches)
                            batch_matcher.reset_scale_lock()
                            pass_threshold = max(0.76, self.config.match_threshold - 0.04)
                            self.log_message.emit(
                                f"🔄 首轮已到底部，仍有 {len(active_indices)} 个未命中，自动启动从底向顶快速补漏复扫..."
                            )
                            self.action_hint.emit("从底向顶补漏复扫...", cx, cy)
                            continue
                        self.log_message.emit("🏁 连续 2 次滚动画面无变化，已到达面板底部。")
                        break
                    else:
                        self.log_message.emit("🏁 补漏复扫已回到顶部，全部扫描完成。")
                        break
            else:
                consecutive_same_scrolls = 0
                cached_panel_img = next_img

        remaining = len(active_indices) - (len(dry_seen_ids) if self.config.dry_run else 0)
        return f"精准点杀结束：处理 {done}/{total} 个，未命中/剩余 {max(0, remaining)} 个。"

    def _run_consecutive(self) -> str:
        anchor = self.config.anchor_point
        count = max(1, self.config.consecutive_count)
        if anchor is None:
            return "未拾取起始清理坐标。"

        ax, ay = anchor
        probe = clamp_rect_to_screen(PhysicalRect(ax - 220, ay - 180, 440, 360))
        bg_bgr = sample_panel_background(capture_region_bgr(probe))
        done = 0
        miss_streak = 0
        self.progress_changed.emit(0, count)

        for i in range(count):
            if not self._wait_if_paused():
                break
            ok = self._perform_right_click_delete(ax, ay)
            if not ok:
                if self.config.dry_run:
                    self.log_message.emit("⏹️ 演习未能识别出删除菜单，已停止。")
                    break
                if not self._wait_for_toast_clear(probe, bg_bgr, min_wait=0.35):
                    break
                if not self._sleep(0.45):
                    break
                ok = self._perform_right_click_delete(ax, ay)
                if not ok:
                    miss_streak += 1
                    if miss_streak >= 2:
                        self.log_message.emit(f"⏹️ 第 {i + 1} 次连续未能识别出删除菜单（可能已删到末尾或面板关闭），已停止。")
                        break
                    continue

            miss_streak = 0
            done += 1
            self.progress_changed.emit(done, count)
            if self.config.dry_run:
                self.log_message.emit("🧪 [演习模式] 连续批删演习仅验证第 1 次右键菜单定位即可，停止后续重复。")
                break
            if not self._wait_for_toast_clear(
                probe, bg_bgr, min_wait=0.22, max_wait=3.5, appear_wait=0.65
            ):
                break

        return f"连续批删结束：共执行 {done}/{count} 次。"

    def _run_spinner(self) -> str:
        rect = self.config.panel_rect
        if rect is None:
            return "未指定面板区域。"

        active_rect = rect
        viewport_locked = False
        bg_bgr = sample_panel_background(capture_region_bgr(active_rect))
        done = 0
        consecutive_same_scrolls = 0
        max_ops = 200
        cur_notches = self.config.scroll_notches
        cached_panel_img: np.ndarray | None = None
        self.progress_changed.emit(0, 0)

        while done < max_ops and self._wait_if_paused():
            self.action_hint.emit("扫描当前页转圈加载格...", active_rect.x + 2, active_rect.y + 2)
            if cached_panel_img is not None:
                panel_img = cached_panel_img
                cached_panel_img = None
            else:
                panel_img = capture_region_bgr(active_rect)

            if not self.config.dry_run and detect_center_toast(panel_img, bg_bgr):
                if not self._wait_for_toast_clear(
                    active_rect, bg_bgr, min_wait=0.0, max_wait=3.5, appear_wait=0.0
                ):
                    break
                panel_img = capture_region_bgr(active_rect)

            spinners = detect_spinner_tiles(panel_img, cols=self.config.cols)
            if spinners:
                consecutive_same_scrolls = 0
                target = spinners[0]
                abs_x = active_rect.x + target.cx
                abs_y = active_rect.y + target.cy
                self.log_message.emit(
                    f"🌀 检测到转圈加载格 (row={target.row}, col={target.col}) 坐标=({abs_x}, {abs_y})"
                )
                ok = self._perform_right_click_delete(abs_x, abs_y)
                if ok:
                    done += 1
                if self.config.dry_run:
                    self.log_message.emit(
                        f"🧪 [演习模式] 本页共发现 {len(spinners)} 个转圈格，演习验证完成。"
                    )
                    break
                if ok:
                    if not self._wait_for_toast_clear(
                        active_rect,
                        bg_bgr,
                        min_wait=0.22,
                        max_wait=3.5,
                        appear_wait=0.65,
                    ):
                        break
                else:
                    if not self._wait_for_toast_clear(active_rect, bg_bgr, min_wait=0.20, max_wait=3.5):
                        break
                    if not self._sleep(0.28):
                        break
                continue

            prev_img = panel_img
            cx, cy = active_rect.center
            self.action_hint.emit("向下滚动查找转圈失效图...", cx, cy)
            self.log_message.emit(f"📜 当前页未发现转圈失效图，向下自适应滚动（步长 {abs(cur_notches)} 格）...")
            next_img, cur_notches, dy = self._adaptive_scroll_down(
                active_rect, prev_img, cur_notches, settle_s=0.35
            )
            if next_img is None or dy < 0:
                break
            if not viewport_locked and not frames_similar(prev_img, next_img, threshold=0.995):
                span = detect_scrollable_viewport(prev_img, next_img)
                if span is not None:
                    y0, y1 = span
                    active_rect = PhysicalRect(
                        active_rect.x, active_rect.y + y0, active_rect.width, y1 - y0
                    )
                    viewport_locked = True
                    cached_panel_img = next_img[y0:y1, :].copy()
                    consecutive_same_scrolls = 0
                    self.log_message.emit(
                        f"📐 已自动剥离静态底栏/边距，锁定纯滚动表情区: {active_rect.width}×{active_rect.height}px"
                    )
                    continue
            if dy == 0 and frames_similar(prev_img, next_img, threshold=0.995):
                consecutive_same_scrolls += 1
                if consecutive_same_scrolls >= 3:
                    self.log_message.emit("🏁 已滚至面板底部。")
                    break
            else:
                consecutive_same_scrolls = 0
                cached_panel_img = next_img

        return f"转圈失效图清理结束：共处理 {done} 个。"

    def run(self) -> None:
        ensure_dpi_aware()
        self._stop_event.clear()
        self._pause_event.clear()
        self._start_esc_listener()
        try:
            if not self._run_countdown():
                self.finished_summary.emit("已由用户取消或触发 Esc 急停。")
                return
            if self.config.mode == "targeted":
                summary = self._run_targeted()
            elif self.config.mode == "consecutive":
                summary = self._run_consecutive()
            elif self.config.mode == "spinner":
                summary = self._run_spinner()
            else:
                summary = f"未知模式: {self.config.mode}"
            if self._stop_event.is_set():
                summary = f"[已急停] {summary}"
            self.finished_summary.emit(summary)
        except Exception as exc:
            self.log_message.emit(f"❌ 执行异常: {exc}")
            self.finished_summary.emit(f"执行出错: {exc}")
        finally:
            self._stop_esc_listener()


class WarmupWorker(QThread):
    """Auto-scroll QQNT's favorite emoji panel to trigger lazy-loading of uncached cloud emojis."""

    log_message = Signal(str)
    progress_changed = Signal(int, int)
    action_hint = Signal(str, int, int)
    paused_changed = Signal(bool)
    finished_summary = Signal(str, int)  # (summary_text, newly_cached_count)

    def __init__(
        self,
        panel_rect: PhysicalRect,
        ori_dir: Path,
        scroll_notches: int = -5,
        settle_seconds: float = 0.85,
        countdown_seconds: int = 3,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.panel_rect = panel_rect
        self.ori_dir = ori_dir
        self.scroll_notches = scroll_notches
        self.settle_seconds = settle_seconds
        self.countdown_seconds = countdown_seconds
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._resumed_recently = False
        self._esc_listener: keyboard.Listener | None = None

    def request_stop(self) -> None:
        self._stop_event.set()
        self._pause_event.clear()

    def request_pause(self) -> None:
        if not self._pause_event.is_set():
            self._pause_event.set()
            self.paused_changed.emit(True)
            self.action_hint.emit("已暂停 · 您正在手动接管", -1, -1)
            self.log_message.emit("⏸️ 已暂停滚动抓取，点击「继续」恢复。")

    def request_resume(self) -> None:
        if self._pause_event.is_set():
            self._resumed_recently = True
            self._pause_event.clear()
            self.paused_changed.emit(False)
            self.action_hint.emit("即将恢复滚动抓取...", -1, -1)
            self.log_message.emit("▶️ 已恢复滚动抓取...")

    def toggle_pause(self) -> bool:
        if self._pause_event.is_set():
            self.request_resume()
            return False
        self.request_pause()
        return True

    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    def _wait_if_paused(self) -> bool:
        if not self._pause_event.is_set():
            return not self._stop_event.is_set()
        while self._pause_event.is_set() and not self._stop_event.is_set():
            time.sleep(0.05)
        if self._stop_event.is_set():
            return False
        return self._sleep(0.65)

    def _start_esc_listener(self) -> None:
        def on_press(key):
            if key == keyboard.Key.esc:
                self.log_message.emit("🛑 Esc 急停，正在结束滚动抓取...")
                self._stop_event.set()
                self._pause_event.clear()
                return False
            return True

        self._esc_listener = keyboard.Listener(on_press=on_press)
        self._esc_listener.daemon = True
        self._esc_listener.start()

    def _stop_esc_listener(self) -> None:
        if self._esc_listener is not None:
            try:
                self._esc_listener.stop()
            except Exception:
                pass
            self._esc_listener = None

    def _sleep(self, seconds: float) -> bool:
        deadline = time.monotonic() + max(0.0, seconds)
        while not self._stop_event.is_set():
            rem = deadline - time.monotonic()
            if rem <= 0:
                return True
            time.sleep(min(0.03, rem))
        return False

    def _count_ori(self) -> int:
        if not self.ori_dir.is_dir():
            return 0
        try:
            return sum(1 for e in os.scandir(self.ori_dir) if e.is_file())
        except OSError:
            return 0

    def run(self) -> None:
        ensure_dpi_aware()
        self._stop_event.clear()
        self._pause_event.clear()
        self._start_esc_listener()
        initial_cnt = self._count_ori()
        try:
            for s in range(max(0, self.countdown_seconds), 0, -1):
                if not self._wait_if_paused():
                    self.finished_summary.emit("已取消滚动抓取。", 0)
                    return
                self.action_hint.emit(f"{s} 秒后开始滚动预热 · Esc 急停", -1, -1)
                self.log_message.emit(f"⏳ {s} 秒后开始慢速滚动 QQ 面板预热缓存（Esc 急停）...")
                if not self._sleep(1.0):
                    self.finished_summary.emit("已取消滚动抓取。", 0)
                    return

            self.progress_changed.emit(0, 0)
            cx, cy = self.panel_rect.center
            consecutive_same = 0
            step_idx = 0
            max_scrolls = 140
            cur_notches = self.scroll_notches
            prev_img = capture_region_bgr(self.panel_rect)

            while step_idx < max_scrolls and self._wait_if_paused():
                next_img, cur_notches, dy = _adaptive_scroll_down_impl(
                    rect=self.panel_rect,
                    prev_img=prev_img,
                    cur_notches=cur_notches,
                    settle_s=self.settle_seconds,
                    cols=6,
                    stop_event=self._stop_event,
                    sleep_fn=self._sleep,
                    log_fn=self.log_message.emit,
                    hint_fn=self.action_hint.emit,
                )
                if next_img is None or dy < 0:
                    break
                step_idx += 1
                curr_cnt = self._count_ori()
                delta = max(0, curr_cnt - initial_cnt)
                self.action_hint.emit(f"滚动预热云端表情 · 新落盘 +{delta} 张", cx, cy)
                self.log_message.emit(f"滚动第 {step_idx} 屏 · 本次新落盘 +{delta} 张表情")

                if dy == 0 and frames_similar(prev_img, next_img, threshold=0.995):
                    consecutive_same += 1
                    if consecutive_same >= 3:
                        self.log_message.emit("已滚动到底部，等待 QQ 完成最后落盘...")
                        self._sleep(1.0)
                        break
                else:
                    consecutive_same = 0
                    prev_img = next_img

            final_delta = max(0, self._count_ori() - initial_cnt)
            prefix = "[已急停] " if self._stop_event.is_set() else ""
            self.finished_summary.emit(
                f"{prefix}同步预热完成：新增本地缓存 {final_delta} 张表情，正在刷新图库。",
                final_delta,
            )
        except Exception as exc:
            final_delta = max(0, self._count_ori() - initial_cnt)
            self.finished_summary.emit(f"滚动预热出错: {exc}", final_delta)
        finally:
            self._stop_esc_listener()
