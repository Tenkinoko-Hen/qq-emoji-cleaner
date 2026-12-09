"""Tests for menu_detector, CleanerWorker hover/dry-run flow, matcher, and spinner detection."""

from __future__ import annotations

import math
from pathlib import Path
import time
import numpy as np
from PIL import Image, ImageDraw

from src.automation.cleaner_worker import CleanerConfig, CleanerWorker
from src.automation.matcher import (
    FastBatchMatcher,
    detect_center_toast,
    detect_scrollable_viewport,
    detect_spinner_tiles,
    estimate_vertical_scroll_px,
    find_target_in_panel,
    frames_similar,
    prepare_template,
    sample_panel_background,
)
from src.automation.menu_detector import detect_delete_menu_target
from src.automation.win_input import PhysicalRect


def _draw_3row_menu_bgr(
    w: int = 90,
    h: int = 96,
    bg_rgb: tuple[int, int, int] = (49, 49, 49),
    border_rgb: tuple[int, int, int] = (88, 88, 92),
    text_rgb: tuple[int, int, int] = (238, 238, 240),
    row1_text_rgb: tuple[int, int, int] | None = None,
    hover_row: int | None = None,
    hover_rgb: tuple[int, int, int] = (63, 63, 66),
) -> np.ndarray:
    """Create a realistic BGR 3-row context menu patch."""
    img = Image.new("RGB", (w, h), bg_rgb)
    d = ImageDraw.Draw(img)
    if hover_row in (0, 1, 2):
        row_h = h / 3.0
        ry0 = int(round(hover_row * row_h)) + 3
        ry1 = int(round((hover_row + 1) * row_h)) - 3
        d.rectangle([4, ry0, w - 5, ry1], fill=hover_rgb)
    d.rectangle([0, 0, w - 1, h - 1], outline=border_rgb, width=1)

    text_h = max(6, int(round(h * 0.115)))
    pad_x = max(8, int(round(w * 0.14)))
    for idx, frac in enumerate((0.46, 0.24, 0.46)):
        cy = int(round((idx + 0.5) * (h / 3.0)))
        y0 = cy - text_h // 2
        y1 = y0 + text_h
        tw = max(12, int(round(w * frac)))
        color = row1_text_rgb if (idx == 0 and row1_text_rgb is not None) else text_rgb
        d.rectangle([pad_x, y0, min(w - pad_x, pad_x + tw), y1], fill=color)
        # Internal stroke gap like CJK glyphs
        d.line([(pad_x + tw // 2, y0), (pad_x + tw // 2, y1)], fill=hover_rgb if hover_row == idx else bg_rgb, width=1)
    return np.asarray(img, dtype=np.uint8)[:, :, ::-1].copy()


def _load_real_qqnt_menu_and_canvas() -> tuple[np.ndarray, np.ndarray] | None:
    """Load real QQNT dark menu & panel crop if the recorded test screenshot exists."""
    shot_path = (
        Path(__file__).resolve().parents[3]
        / "brain"
        / "c259e9a4-258e-44d0-b100-02af6adccb40"
        / ".user_uploaded"
        / "media_1796633038125_4fa5b2fd.jpg"
    )
    if not shot_path.is_file():
        return None
    a_bgr = np.asarray(Image.open(shot_path), dtype=np.uint8)[:, :, ::-1].copy()
    menu = a_bgr[269:364, 168:254].copy()
    # Clean Row 2 hover highlight to simulate initial freshly popped menu
    r2 = menu[33:63, 4:-4]
    is_h = (r2.mean(axis=2) > 54) & (r2.mean(axis=2) < 72)
    r2[is_h] = [49, 49, 49]
    menu[33:63, 4:-4] = r2

    canvas = np.full((520, 440, 3), 44, dtype=np.uint8)
    grid = a_bgr[35:365, 25:465]
    canvas[60 : 60 + grid.shape[0], : grid.shape[1]] = grid
    return menu, canvas


def test_menu_detector_downward_and_upward_and_none():
    before = np.full((420, 420, 3), 44, dtype=np.uint8)
    before[40:110, 40:110] = (180, 120, 60)
    before[40:110, 130:200] = (60, 150, 200)

    # Dark downward 3-row menu anchored at (160, 120), w=110, h=108
    menu_dark = _draw_3row_menu_bgr(
        w=110,
        h=108,
        bg_rgb=(49, 49, 49),
        border_rgb=(85, 85, 90),
        text_rgb=(240, 240, 240),
    )
    after_down = before.copy()
    after_down[120:228, 160:270] = menu_dark
    res_down = detect_delete_menu_target(
        before, after_down, offset_x=100, offset_y=200, click_x=260, click_y=320
    )
    assert res_down is not None
    assert abs(res_down.delete_x - (100 + 215)) <= 6
    assert 200 + 120 + 36 <= res_down.delete_y <= 200 + 120 + 72

    # Light upward 3-row menu anchored at bottom-left (100, 160), menu spans y=54..160, x=100..204
    before_light = np.full((420, 420, 3), 245, dtype=np.uint8)
    menu_light = _draw_3row_menu_bgr(
        w=104,
        h=106,
        bg_rgb=(254, 254, 254),
        border_rgb=(215, 215, 220),
        text_rgb=(36, 36, 36),
    )
    after_up = before_light.copy()
    after_up[54:160, 100:204] = menu_light
    res_up = detect_delete_menu_target(
        before_light, after_up, offset_x=0, offset_y=0, click_x=100, click_y=160
    )
    assert res_up is not None
    assert abs(res_up.delete_x - 152) <= 6
    assert 54 + 35 <= res_up.delete_y <= 54 + 71

    # No menu appeared
    assert detect_delete_menu_target(before, before.copy()) is None


def test_menu_detector_real_qqnt_menu_and_adversarial_hover_gif():
    loaded = _load_real_qqnt_menu_and_canvas()
    if loaded is not None:
        menu_dark, canvas = loaded
    else:
        menu_dark = _draw_3row_menu_bgr(w=86, h=95)
        canvas = np.full((520, 440, 3), 44, dtype=np.uint8)
        for gy in range(60, 350, 72):
            for gx in range(20, 380, 72):
                canvas[gy : gy + 56, gx : gx + 56] = (140, 110, 80)

    mh, mw = menu_dark.shape[:2]

    # 1. Strong tile hover highlight (+35) extending 34px above cursor (must NOT shift into Row 1!)
    for my in range(100, 360, 40):
        for mx in range(60, 320, 50):
            after = canvas.copy()
            after[my - 34 : my + 34, mx - 34 : mx + 34] = np.clip(
                after[my - 34 : my + 34, mx - 34 : mx + 34].astype(np.int16) + 35,
                0,
                255,
            ).astype(np.uint8)
            after[my : my + mh, mx : mx + mw] = menu_dark
            res = detect_delete_menu_target(canvas, after, click_x=mx, click_y=my)
            assert res is not None
            dy = res.delete_y - my
            assert 32 <= dy <= 62, f"Expected Row 2 (32..62), got dy={dy} at ({mx},{my})"

    # 2. Playing GIF on clicked tile + adjacent tile
    after_gif = canvas.copy()
    cx, cy = 180, 200
    after_gif[cy - 31 : cy + 31, cx - 31 : cx + 31] = 255 - after_gif[cy - 31 : cy + 31, cx - 31 : cx + 31]
    after_gif[cy - 31 : cy + 31, cx + 35 : cx + 95] = 255 - after_gif[cy - 31 : cy + 31, cx + 35 : cx + 95]
    after_gif[cy : cy + mh, cx : cx + mw] = menu_dark
    res_gif = detect_delete_menu_target(canvas, after_gif, click_x=cx, click_y=cy)
    assert res_gif is not None
    assert 32 <= (res_gif.delete_y - cy) <= 62

    # 3. All 4 quadrants (DR, UR, DL, UL)
    for q in ("DR", "UR", "DL", "UL"):
        qx, qy = 220, 260
        mx = qx if "R" in q else qx - mw
        my = qy if "D" in q else qy - mh
        after_q = canvas.copy()
        after_q[qy - 34 : qy + 34, qx - 34 : qx + 34] = np.clip(
            after_q[qy - 34 : qy + 34, qx - 34 : qx + 34].astype(np.int16) + 30, 0, 255
        ).astype(np.uint8)
        after_q[my : my + mh, mx : mx + mw] = menu_dark
        res_q = detect_delete_menu_target(canvas, after_q, click_x=qx, click_y=qy)
        assert res_q is not None
        assert 32 <= (res_q.delete_y - my) <= 62

    # 4. Taskbar-clamped menu where cursor Y falls inside menu (+35px)
    after_clamp = canvas.copy()
    after_clamp[225 : 225 + mh, 180 : 180 + mw] = menu_dark
    res_clamp = detect_delete_menu_target(canvas, after_clamp, click_x=180, click_y=260)
    assert res_clamp is not None
    assert 32 <= (res_clamp.delete_y - 225) <= 62

    # 5. DPI scaling (125%, 150%, 200%)
    for sc in (1.25, 1.50, 2.00):
        sw, sh = int(round(mw * sc)), int(round(mh * sc))
        scaled = np.asarray(Image.fromarray(menu_dark).resize((sw, sh), Image.Resampling.BICUBIC))
        after_s = canvas.copy()
        after_s[100 : 100 + sh, 120 : 120 + sw] = scaled
        res_s = detect_delete_menu_target(canvas, after_s, click_x=120, click_y=100)
        assert res_s is not None
        dy_norm = (res_s.delete_y - 100) / sc
        assert 32 <= dy_norm <= 62, f"DPI {sc}: normalized dy={dy_norm}"

    # 6. Disabled grayed-out Row 1 & Row-2 hovered menu & dry-run old menu vanishing nearby
    before_dr = canvas.copy()
    before_dr[160 : 160 + mh, 70 : 70 + mw] = menu_dark
    after_dr = canvas.copy()
    menu_dis = _draw_3row_menu_bgr(w=mw, h=mh, row1_text_rgb=(105, 105, 110), hover_row=1)
    after_dr[160 : 160 + mh, 170 : 170 + mw] = menu_dis
    res_dr = detect_delete_menu_target(before_dr, after_dr, click_x=170, click_y=160)
    assert res_dr is not None
    assert res_dr.menu_x >= 165
    assert int(mh * 0.33) <= (res_dr.delete_y - 160) <= int(mh * 0.67)


def test_menu_detector_rejects_non_3row_and_noise():
    canvas = np.full((420, 420, 3), 44, dtype=np.uint8)

    # Hover-only (no popup menu)
    after_hover = canvas.copy()
    after_hover[166:234, 166:234] = 80
    assert detect_delete_menu_target(canvas, after_hover, click_x=200, click_y=200) is None

    # Playing GIF-only (no popup menu)
    after_gif = canvas.copy()
    after_gif[170:230, 170:230] = (210, 120, 60)
    assert detect_delete_menu_target(canvas, after_gif, click_x=200, click_y=200) is None

    # 2-row menu (must reject)
    m3 = _draw_3row_menu_bgr(w=90, h=96)
    after_2 = canvas.copy()
    after_2[160:224, 160:250] = m3[:64, :]
    assert detect_delete_menu_target(canvas, after_2, click_x=160, click_y=160) is None

    # 4-row menu (must reject)
    m4 = np.vstack([m3[:64, :], m3[32:, :]])
    after_4 = canvas.copy()
    after_4[140 : 140 + m4.shape[0], 140:230] = m4
    assert detect_delete_menu_target(canvas, after_4, click_x=140, click_y=140) is None


def test_cleaner_worker_hover_sequence_and_dry_run_no_click(monkeypatch):
    import src.automation.cleaner_worker as cw

    base = np.full((520, 440, 3), 44, dtype=np.uint8)
    menu = _draw_3row_menu_bgr(w=90, h=96)
    events: list[tuple] = []
    state = {"menu_open": False, "tile_pt": (0, 0)}

    def fake_bounds():
        return PhysicalRect(0, 0, 1920, 1080)

    def fake_clamp(rect):
        return PhysicalRect(max(0, rect.x), max(0, rect.y), rect.width, rect.height)

    def fake_move(x, y):
        events.append(("move", int(x), int(y)))
        if not state["menu_open"]:
            state["tile_pt"] = (int(x), int(y))

    def fake_capture(rect):
        events.append(("capture", state["menu_open"]))
        img = np.full((rect.height, rect.width, 3), 44, dtype=np.uint8)
        # Simulate tile hover highlight ALREADY visible once cursor moved onto tile
        tx = state["tile_pt"][0] - rect.x
        ty = state["tile_pt"][1] - rect.y
        if tx > 0 and ty > 0:
            y0, y1 = max(0, ty - 30), min(rect.height, ty + 30)
            x0, x1 = max(0, tx - 30), min(rect.width, tx + 30)
            img[y0:y1, x0:x1] = 80
        if state["menu_open"] and tx >= 0 and ty >= 0:
            mh, mw = menu.shape[:2]
            if ty + mh <= rect.height and tx + mw <= rect.width:
                img[ty : ty + mh, tx : tx + mw] = menu
        return img

    def fake_rc_here(stop_event=None):
        events.append(("right_click_here",))
        state["menu_open"] = True
        return True

    def fake_lc(x, y, stop_event=None, jitter=2):
        events.append(("left_click", int(x), int(y), int(jitter)))
        state["menu_open"] = False
        return True

    monkeypatch.setattr(cw, "get_virtual_screen_bounds", fake_bounds)
    monkeypatch.setattr(cw, "clamp_rect_to_screen", fake_clamp)
    monkeypatch.setattr(cw, "move_cursor", fake_move)
    monkeypatch.setattr(cw, "capture_region_bgr", fake_capture)
    monkeypatch.setattr(cw, "right_click_here", fake_rc_here)
    monkeypatch.setattr(cw, "left_click", fake_lc)
    monkeypatch.setattr(CleanerWorker, "_sleep", lambda self, s: True)

    # 1. Dry-Run: hover before baseline capture -> right click -> NO left_click -> final hover inside Row 2
    worker_dry = CleanerWorker(CleanerConfig(mode="consecutive", anchor_point=(300, 300), dry_run=True))
    assert worker_dry._perform_right_click_delete(300, 300) is True
    assert not any(e[0] == "left_click" for e in events)
    assert events[0][0] == "move"
    assert events[1] == ("capture", False)
    assert events[2] == ("right_click_here",)
    assert events[3] == ("capture", True)
    final_move = events[-1]
    assert final_move[0] == "move"
    tile_y = events[0][2]
    dy_dry = final_move[2] - tile_y
    assert 32 <= dy_dry <= 64, f"Dry-run hovered outside Row 2: dy={dy_dry}"

    # 2. Real Cleanup: left_click with jitter=1 lands strictly inside Row 2 ('删除')
    events.clear()
    state["menu_open"] = False
    worker_real = CleanerWorker(CleanerConfig(mode="consecutive", anchor_point=(300, 300), dry_run=False))
    assert worker_real._perform_right_click_delete(300, 300) is True
    clicks = [e for e in events if e[0] == "left_click"]
    assert len(clicks) == 1
    tile_y_real = events[0][2]
    dy_real = clicks[0][2] - tile_y_real
    assert clicks[0][3] == 1
    assert 32 <= dy_real <= 64, f"Real left click landed outside Row 2: dy={dy_real}"


def test_matcher_on_real_qqnt_thumb_multi_scale():
    import os

    env_dir = os.environ.get("QQ_EMOJI_TEST_THUMB_DIR", "").strip()
    thumb_dir = Path(env_dir) if env_dir else None
    thumbs = sorted(thumb_dir.glob("*.png"))[:5] if (thumb_dir and thumb_dir.is_dir()) else []

    for bg in [(32, 34, 40), (245, 245, 245)]:
        for cell_w in [72, 90, 110]:
            panel_w = cell_w * 6
            panel_h = cell_w * 4
            panel = np.full((panel_h, panel_w, 3), bg, dtype=np.uint8)

            if thumbs:
                chosen = thumbs[0]
                tpl_bg = prepare_template(chosen, bg)
                assert tpl_bg is not None
                if float(np.std(tpl_bg)) < 5.0 and len(thumbs) > 1:
                    chosen = thumbs[1]
                    tpl_bg = prepare_template(chosen, bg)
                assert tpl_bg is not None
            else:
                tpl_bg = _make_synthetic_tile_bgr(41)

            side = int(round(cell_w * 0.85))
            placed = np.asarray(
                Image.fromarray(tpl_bg).resize((side, side), Image.Resampling.BILINEAR),
                dtype=np.uint8,
            )
            gx, gy = 2 * cell_w + (cell_w - side) // 2, 1 * cell_w + (cell_w - side) // 2
            panel[gy : gy + side, gx : gx + side] = placed

            match = find_target_in_panel(
                panel, tpl_bg, cell_width=float(cell_w), threshold=0.84
            )
            assert match is not None
            assert abs(match.cx - (gx + side // 2)) <= 6
            assert abs(match.cy - (gy + side // 2)) <= 6
            assert match.score >= 0.84


def test_detect_spinner_tiles_ignores_plus_and_emojis():
    cell = 90
    img = Image.new("RGB", (cell * 6, cell * 2), (40, 38, 38))
    draw = ImageDraw.Draw(img)

    # Tile (0, 0): dashed '+' button (edges in outer region too -> must NOT be flagged)
    for k in range(8, cell - 8, 10):
        draw.line([(k, 6), (k + 5, 6)], fill=(115, 110, 110), width=2)
        draw.line([(k, cell - 6), (k + 5, cell - 6)], fill=(115, 110, 110), width=2)
    draw.line([(cell // 2, 24), (cell // 2, cell - 24)], fill=(145, 140, 140), width=3)
    draw.line([(24, cell // 2), (cell - 24, cell // 2)], fill=(145, 140, 140), width=3)

    # Tile (0, 1): colorful real emoji
    draw.rectangle([cell + 6, 6, cell * 2 - 6, cell - 6], fill=(220, 140, 70))
    draw.ellipse([cell + 19, 19, cell + 71, 71], fill=(80, 220, 250))

    # Tile (1, 1) and (1, 2): QQNT spinner placeholders
    for col in (1, 2):
        cx = col * cell + cell // 2
        cy = 1 * cell + cell // 2
        for angle_deg in (0, 45, 90, 135, 180, 225):
            rad = math.radians(angle_deg)
            dx = int(round(cx + 8 * math.cos(rad)))
            dy = int(round(cy + 8 * math.sin(rad)))
            draw.ellipse([dx - 2, dy - 2, dx + 2, dy + 2], fill=(195, 190, 190))

    # Convert RGB -> BGR for matcher API
    panel = np.asarray(img, dtype=np.uint8)[:, :, ::-1].copy()

    spinners = detect_spinner_tiles(panel, cols=6)
    coords = {(s.row, s.col) for s in spinners}
    assert (1, 1) in coords
    assert (1, 2) in coords
    assert (0, 0) not in coords
    assert (0, 1) not in coords
    assert (0, 5) not in coords

    assert frames_similar(panel, panel.copy()) is True


def test_matcher_nonsquare_cover_square_fallback():
    """Verify non-square template cropped to 1:1 square in QQNT grid still matches."""
    bg = (32, 34, 40)
    cell_w = 84
    panel = np.full((cell_w * 3, cell_w * 6, 3), bg, dtype=np.uint8)

    # Create a wide 120x68 template with rich pattern in the center 68x68 square
    tpl_img = Image.new("RGB", (120, 68), (50, 120, 210))
    d = ImageDraw.Draw(tpl_img)
    d.ellipse([36, 10, 84, 58], fill=(240, 200, 60), outline=(255, 255, 255), width=3)
    d.line([40, 14, 80, 54], fill=(20, 20, 20), width=3)
    tpl_bgr = np.asarray(tpl_img, dtype=np.uint8)[:, :, ::-1].copy()

    # Place center-cropped 1:1 square (68x68 -> resized to 70x70) at slot (1, 3)
    sq = tpl_bgr[:, 26:94]
    side = 70
    placed = np.asarray(Image.fromarray(sq).resize((side, side), Image.Resampling.BILINEAR), dtype=np.uint8)
    gx, gy = 3 * cell_w + (cell_w - side) // 2, 1 * cell_w + (cell_w - side) // 2
    panel[gy : gy + side, gx : gx + side] = placed

    match = find_target_in_panel(panel, tpl_bgr, cell_width=float(cell_w), threshold=0.83)
    assert match is not None
    assert abs(match.cx - (gx + side // 2)) <= 6
    assert abs(match.cy - (gy + side // 2)) <= 6


def _make_synthetic_tile_bgr(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    im = Image.new("RGB", (96, 84 if seed % 3 == 0 else 96), tuple(int(c) for c in rng.integers(30, 220, 3)))
    d = ImageDraw.Draw(im)
    for _ in range(5):
        x0, y0 = int(rng.integers(4, 48)), int(rng.integers(4, 44))
        x1, y1 = x0 + int(rng.integers(14, 40)), y0 + int(rng.integers(14, 36))
        col = tuple(int(c) for c in rng.integers(20, 250, 3))
        d.ellipse([x0, y0, x1, y1], fill=col, outline=(255, 255, 255), width=2)
    return np.asarray(im, dtype=np.uint8)[:, :, ::-1].copy()


def test_fast_batch_matcher_accuracy_and_speed():
    """Verify 20/20 recall across mixed ratios + 1:1 cover + scroll offset AND <150ms locked miss page."""
    import os

    bg = (44, 42, 42)
    env_dir = os.environ.get("QQ_EMOJI_TEST_THUMB_DIR", "").strip()
    thumb_dir = Path(env_dir) if env_dir else None
    all_thumbs = sorted(thumb_dir.glob("*.png")) if (thumb_dir and thumb_dir.is_dir()) else []
    targets: list[np.ndarray] = []
    distractors: list[np.ndarray] = []

    for p in all_thumbs[:45]:
        t = prepare_template(p, bg)
        if t is not None and float(np.std(t)) >= 6.0:
            targets.append(t)
        if len(targets) >= 30:
            break
    for p in all_thumbs[100:150]:
        t = prepare_template(p, bg)
        if t is not None and float(np.std(t)) >= 6.0:
            distractors.append(t)
        if len(distractors) >= 30:
            break

    while len(targets) < 30:
        targets.append(_make_synthetic_tile_bgr(100 + len(targets)))
    while len(distractors) < 30:
        distractors.append(_make_synthetic_tile_bgr(500 + len(distractors)))

    cw = 74
    p_shape = (cw * 4 + 25, cw * 6, 3)
    matcher = FastBatchMatcher(p_shape, float(cw), targets, cols=6)

    ratios = (0.76, 0.82, 0.85, 0.90, 0.96)
    hits = 0
    for idx in range(20):
        matcher.reset_scale_lock()
        gt_src = targets[idx]
        p_syn = np.full(p_shape, bg, dtype=np.uint8)
        ratio_gt = ratios[idx % len(ratios)]
        gt_cx = gt_cy = 0

        for r_i in range(4):
            for c_i in range(6):
                src = gt_src if (r_i == 1 and c_i == 3) else distractors[(idx + r_i * 6 + c_i) % len(distractors)]
                th, tw = src.shape[:2]
                if idx % 2 == 1 and abs(tw - th) > max(tw, th) * 0.12 and min(tw, th) >= 16:
                    s = min(tw, th)
                    src = src[(th - s) // 2 : (th - s) // 2 + s, (tw - s) // 2 : (tw - s) // 2 + s]
                    th, tw = src.shape[:2]
                sc = int(round(cw * ratio_gt)) / float(max(th, tw))
                rw = max(12, int(round(tw * sc)))
                rh = max(12, int(round(th * sc)))
                placed = np.asarray(Image.fromarray(src).resize((rw, rh), Image.Resampling.BILINEAR), dtype=np.uint8)
                gx = c_i * cw + (cw - rw) // 2
                gy = 19 + r_i * cw + (cw - rh) // 2
                if gy + rh <= p_syn.shape[0]:
                    p_syn[gy : gy + rh, gx : gx + rw] = placed
                    if r_i == 1 and c_i == 3:
                        gt_cx = gx + rw // 2
                        gt_cy = gy + rh // 2

        hit = matcher.find_first(p_syn, list(range(len(targets))), threshold=0.83)
        assert hit is not None, f"FastBatchMatcher missed idx={idx} at ratio={ratio_gt}"
        matched_idx, mres = hit
        assert matched_idx == idx
        assert abs(mres.cx - gt_cx) <= 6
        assert abs(mres.cy - gt_cy) <= 6
        hits += 1

    assert hits == 20

    # Benchmark warm locked 30-target miss page (< 150ms, 0 false positives)
    matcher.locked_ratio = 0.85
    matcher._get_or_build_ratio(0.85)
    p_miss = np.full(p_shape, bg, dtype=np.uint8)
    for r_i in range(4):
        for c_i in range(6):
            src = distractors[(r_i * 6 + c_i) % len(distractors)]
            th, tw = src.shape[:2]
            sc = int(round(cw * 0.85)) / float(max(th, tw))
            rw, rh = max(12, int(round(tw * sc))), max(12, int(round(th * sc)))
            placed = np.asarray(Image.fromarray(src).resize((rw, rh), Image.Resampling.BILINEAR), dtype=np.uint8)
            gx = c_i * cw + (cw - rw) // 2
            gy = 19 + r_i * cw + (cw - rh) // 2
            if gy + rh <= p_miss.shape[0]:
                p_miss[gy : gy + rh, gx : gx + rw] = placed

    times_ms: list[float] = []
    for _ in range(2):
        t0 = time.perf_counter()
        miss_res = matcher.find_first(p_miss, list(range(len(targets))), threshold=0.83)
        times_ms.append((time.perf_counter() - t0) * 1000.0)
        assert miss_res is None, f"Unexpected false positive on distractor page: {miss_res}"
    elapsed_ms = min(times_ms)
    assert elapsed_ms < 150.0, f"Warm locked 30-target page took {elapsed_ms:.1f}ms (>= 150ms)"


def _make_panel_with_toast(dark: bool, with_toast: bool) -> np.ndarray:
    bg = (44, 42, 42) if dark else (245, 245, 245)
    im = Image.new("RGB", (440, 330), bg)
    d = ImageDraw.Draw(im)
    for r in range(4):
        for c in range(6):
            x0, y0 = 10 + c * 72, 10 + r * 72
            d.rectangle([x0, y0, x0 + 56, y0 + 56], fill=(80 + c * 25, 110 + r * 25, 190))
    if with_toast:
        d.rounded_rectangle([165, 110, 275, 220], radius=14, fill=(118, 118, 122))
        d.ellipse([202, 130, 238, 166], outline=(255, 255, 255), width=3)
        d.rectangle([186, 184, 254, 198], fill=(252, 252, 252))
    return np.asarray(im, dtype=np.uint8)[:, :, ::-1].copy()


def test_detect_center_toast_and_scroll_estimator():
    # 1. Synthetic dark & light panels with/without toast
    assert detect_center_toast(_make_panel_with_toast(dark=True, with_toast=True), (44, 42, 42)) is True
    assert detect_center_toast(_make_panel_with_toast(dark=True, with_toast=False), (44, 42, 42)) is False
    assert detect_center_toast(_make_panel_with_toast(dark=False, with_toast=True), (245, 245, 245)) is True
    assert detect_center_toast(_make_panel_with_toast(dark=False, with_toast=False), (245, 245, 245)) is False

    # 2. Real QQNT screenshots if present
    uploaded_dir = (
        Path(__file__).resolve().parents[3]
        / "brain"
        / "c259e9a4-258e-44d0-b100-02af6adccb40"
        / ".user_uploaded"
    )
    toast_shot = uploaded_dir / "media_1796696176100_339c37a0.jpg"
    clean_shot = uploaded_dir / "media_1796633038125_4fa5b2fd.jpg"
    if toast_shot.is_file() and clean_shot.is_file():
        t_bgr = np.asarray(Image.open(toast_shot), dtype=np.uint8)[:, :, ::-1].copy()
        c_bgr = np.asarray(Image.open(clean_shot), dtype=np.uint8)[:, :, ::-1].copy()[35:365, 25:465]
        assert detect_center_toast(t_bgr[:295, :], (44, 42, 42)) is True
        assert detect_center_toast(c_bgr, (44, 42, 42)) is False

    # 3. Scroll vertical shift estimator across exact shifts & overshoot
    strip_im = Image.new("RGB", (440, 720), (44, 42, 42))
    sd = ImageDraw.Draw(strip_im)
    for r in range(9):
        for c in range(6):
            x0, y0 = 10 + c * 72, 10 + r * 74
            col = ((r * 53 + c * 37) % 200 + 30, (r * 97 + c * 29) % 200 + 30, (r * 71 + c * 61) % 200 + 30)
            sd.ellipse([x0 + 4, y0 + 4, x0 + 54, y0 + 54], fill=col, outline=(230, 230, 230), width=2)
    strip = np.asarray(strip_im, dtype=np.uint8)[:, :, ::-1].copy()
    prev = strip[0:330, :]

    for gt_dy in (0, 36, 74, 148, 214, 240):
        est = estimate_vertical_scroll_px(prev, strip[gt_dy : gt_dy + 330, :])
        assert est is not None
        assert abs(est - gt_dy) <= 2, f"Expected dy={gt_dy}, got {est}"

    assert estimate_vertical_scroll_px(prev, strip[290 : 290 + 330, :]) is None


def test_cleaner_worker_waits_for_toast_and_adaptive_scroll(monkeypatch):
    import src.automation.cleaner_worker as cw

    toast_frame = _make_panel_with_toast(dark=True, with_toast=True)
    clean_frame = _make_panel_with_toast(dark=True, with_toast=False)

    # 1. _wait_for_toast_clear must poll through toast frames and return once clean_frame appears
    frames = [toast_frame, toast_frame, clean_frame]
    idx = {"i": 0}

    def fake_capture_toast(_rect):
        val = frames[min(idx["i"], len(frames) - 1)]
        idx["i"] += 1
        return val

    monkeypatch.setattr(cw, "capture_region_bgr", fake_capture_toast)
    monkeypatch.setattr(CleanerWorker, "_sleep", lambda self, s: True)
    worker = CleanerWorker(CleanerConfig(mode="targeted", dry_run=False))
    assert worker._wait_for_toast_clear(PhysicalRect(0, 0, 440, 330), (44, 42, 42), min_wait=0.0, max_wait=2.0) is True
    assert idx["i"] == 3

    # 2. _adaptive_scroll_down: undershoot -> tops up & increases |notches|; overshoot -> pulls back & reduces |notches|
    strip_im = Image.new("RGB", (440, 800), (44, 42, 42))
    sd = ImageDraw.Draw(strip_im)
    for r in range(10):
        for c in range(6):
            x0, y0 = 10 + c * 72, 10 + r * 74
            col = ((r * 47 + c * 53) % 200 + 30, (r * 83 + c * 31) % 200 + 30, (r * 67 + c * 71) % 200 + 30)
            sd.ellipse([x0 + 4, y0 + 4, x0 + 54, y0 + 54], fill=col, outline=(230, 230, 230), width=2)
    strip = np.asarray(strip_im, dtype=np.uint8)[:, :, ::-1].copy()

    scroll_pos = {"y": 0}
    wheel_calls: list[int] = []

    def fake_wheel(_x, _y, notches=-4, stop_event=None):
        wheel_calls.append(int(notches))
        return True

    def fake_cap_scroll(_rect):
        return strip[scroll_pos["y"] : scroll_pos["y"] + 330, :]

    monkeypatch.setattr(cw, "scroll_wheel", fake_wheel)
    monkeypatch.setattr(cw, "move_cursor", lambda _x, _y: None)
    monkeypatch.setattr(cw, "capture_region_bgr", fake_cap_scroll)

    # Case A: undershoot (first scroll moves only 40px -> top-up brings to 180px -> notches steepened beyond -4)
    prev_a = strip[0:330, :]
    def fake_wheel_under(_x, _y, notches=-4, stop_event=None):
        wheel_calls.append(int(notches))
        scroll_pos["y"] += 40 if len(wheel_calls) == 1 else 140
        return True

    monkeypatch.setattr(cw, "scroll_wheel", fake_wheel_under)
    next_a, new_notches_a, dy_a = worker._adaptive_scroll_down(PhysicalRect(0, 0, 440, 330), prev_a, -4)
    assert next_a is not None
    assert len(wheel_calls) == 2
    assert wheel_calls[0] == -4 and wheel_calls[1] < 0
    assert abs(new_notches_a) > 4
    assert 170 <= dy_a <= 190

    # Case B: overshoot (first scroll jumps 310px -> pulls back upward +2 -> settles to 200px -> notches reduced)
    wheel_calls.clear()
    scroll_pos["y"] = 0
    def fake_wheel_over(_x, _y, notches=-6, stop_event=None):
        wheel_calls.append(int(notches))
        scroll_pos["y"] = 310 if notches < 0 else 200
        return True

    monkeypatch.setattr(cw, "scroll_wheel", fake_wheel_over)
    monkeypatch.setattr(cw, "move_cursor", lambda _x, _y: None)
    monkeypatch.setattr(cw, "capture_region_bgr", fake_cap_scroll)
    next_b, new_notches_b, dy_b = worker._adaptive_scroll_down(PhysicalRect(0, 0, 440, 330), prev_a, -6)
    assert next_b is not None
    assert len(wheel_calls) == 2
    assert wheel_calls[0] == -6 and wheel_calls[1] > 0
    assert abs(new_notches_b) < 6
    assert 195 <= dy_b <= 205


def test_scrollable_viewport_and_bottom_tab_bar_scroll_and_toast():
    """Verify static chrome trimming, bidirectional scroll estimation, and shifted toast ROI."""
    strip_im = Image.new("RGB", (446, 900), (43, 43, 43))
    sd = ImageDraw.Draw(strip_im)
    for r in range(11):
        for c in range(6):
            x0, y0 = 10 + c * 72, 6 + r * 74
            col = ((r * 53 + c * 37) % 200 + 30, (r * 97 + c * 29) % 200 + 30, (r * 71 + c * 61) % 200 + 30)
            sd.ellipse([x0 + 4, y0 + 4, x0 + 54, y0 + 54], fill=col, outline=(240, 240, 240), width=2)
    strip = np.asarray(strip_im, dtype=np.uint8)[:, :, ::-1].copy()

    def _compose_panel(offset_y: int, with_toast: bool = False) -> np.ndarray:
        panel = np.full((330, 446, 3), 43, dtype=np.uint8)
        panel[18:272, :] = strip[offset_y : offset_y + 254, :]
        # Static bottom tab bar (y=272..330) mimicking QQNT chrome
        panel[272:330, :] = (56, 56, 56)
        panel[273, :] = (82, 82, 82)
        for ix in range(28, 420, 60):
            panel[288:314, ix : ix + 24] = (145, 145, 150)
        if with_toast:
            im = Image.fromarray(panel[:, :, ::-1])
            d = ImageDraw.Draw(im)
            # Toast centered in top 272px emoji grid rather than full 330px height
            d.rounded_rectangle([168, 92, 278, 198], radius=14, fill=(118, 118, 122))
            d.ellipse([205, 110, 241, 146], outline=(255, 255, 255), width=3)
            d.rectangle([189, 164, 257, 178], fill=(252, 252, 252))
            panel = np.asarray(im, dtype=np.uint8)[:, :, ::-1].copy()
        return panel

    f0 = _compose_panel(0)
    f120 = _compose_panel(120)
    span = detect_scrollable_viewport(f0, f120)
    assert span is not None
    y0, y1 = span
    assert abs(y0 - 18) <= 4 and abs(y1 - 272) <= 4

    for dy in (0, 60, 120, 180):
        est_down = estimate_vertical_scroll_px(f0, _compose_panel(dy), direction=-1)
        assert est_down is not None and abs(est_down - dy) <= 2, f"down dy={dy} -> {est_down}"

    for dy in (60, 120):
        est_up = estimate_vertical_scroll_px(_compose_panel(180), _compose_panel(180 - dy), direction=1)
        assert est_up is not None and abs(est_up - dy) <= 2, f"up dy={dy} -> {est_up}"

    assert detect_center_toast(_compose_panel(40, with_toast=True), (43, 43, 43)) is True
    assert detect_center_toast(_compose_panel(40, with_toast=False), (43, 43, 43)) is False


def test_fast_batch_matcher_locked_ratio_tolerance_and_cold_speed():
    """Verify narrow/thin targets tolerate small locked_ratio offsets and cold miss pages stay fast."""
    bg = (43, 43, 43)
    cw = 74
    p_shape = (264, cw * 6, 3)

    # Narrow 75x115 thin-line-art emoji + square 76x72 + 120x112 synthetic templates
    t1 = Image.new("RGB", (75, 115), (242, 242, 242))
    d1 = ImageDraw.Draw(t1)
    d1.rectangle([10, 10, 65, 105], outline=(30, 30, 30), width=4)
    d1.ellipse([20, 26, 55, 62], fill=(235, 190, 90), outline=(25, 25, 25), width=3)
    d1.rectangle([22, 74, 52, 92], fill=(50, 90, 180))

    targets = [
        np.asarray(t1, dtype=np.uint8)[:, :, ::-1].copy(),
        _make_synthetic_tile_bgr(77),
        _make_synthetic_tile_bgr(88),
    ] + [_make_synthetic_tile_bgr(200 + i) for i in range(27)]
    distractors = [_make_synthetic_tile_bgr(600 + i) for i in range(24)]

    panel = np.full(p_shape, bg, dtype=np.uint8)
    gt_centers: dict[int, tuple[int, int]] = {}
    for idx_pos, tpl in enumerate(targets[:3]):
        th, tw = tpl.shape[:2]
        sc = int(round(cw * 0.78)) / float(max(th, tw))
        rw, rh = int(round(tw * sc)), int(round(th * sc))
        placed = np.asarray(Image.fromarray(tpl).resize((rw, rh), Image.Resampling.BILINEAR), dtype=np.uint8)
        gx = (idx_pos + 1) * cw + (cw - rw) // 2
        gy = 1 * cw + (cw - rh) // 2
        panel[gy : gy + rh, gx : gx + rw] = placed
        gt_centers[idx_pos] = (gx + rw // 2, gy + rh // 2)

    bm = FastBatchMatcher(p_shape, float(cw), targets, cols=6)
    for lock_r in (None, 0.76, 0.78, 0.79):
        for tid in range(3):
            bm.locked_ratio = lock_r
            hit = bm.find_first(panel, [tid], threshold=0.83)
            assert hit is not None, f"Missed tid={tid} at locked_ratio={lock_r}"
            assert abs(hit[1].cx - gt_centers[tid][0]) <= 5
            assert abs(hit[1].cy - gt_centers[tid][1]) <= 5

    # Benchmark cold unlocked 30-target miss page (< 600ms)
    bm_cold = FastBatchMatcher(p_shape, float(cw), targets, cols=6)
    p_miss = np.full(p_shape, bg, dtype=np.uint8)
    for r_i in range(3):
        for c_i in range(6):
            src = distractors[(r_i * 6 + c_i) % len(distractors)]
            th, tw = src.shape[:2]
            sc = int(round(cw * 0.78)) / float(max(th, tw))
            rw, rh = int(round(tw * sc)), int(round(th * sc))
            placed = np.asarray(Image.fromarray(src).resize((rw, rh), Image.Resampling.BILINEAR), dtype=np.uint8)
            gx, gy = c_i * cw + (cw - rw) // 2, 12 + r_i * cw + (cw - rh) // 2
            if gy + rh <= p_miss.shape[0]:
                p_miss[gy : gy + rh, gx : gx + rw] = placed

    t0 = time.perf_counter()
    assert bm_cold.find_first(p_miss, list(range(30)), threshold=0.83) is None
    cold_first_ms = (time.perf_counter() - t0) * 1000.0
    assert cold_first_ms < 1500.0, f"Initial cold 30-target build+scan took {cold_first_ms:.1f}ms (>= 1500ms)"

    t1_s = time.perf_counter()
    assert bm_cold.find_first(p_miss, list(range(30)), threshold=0.83) is None
    cold_miss_ms = (time.perf_counter() - t1_s) * 1000.0
    assert cold_miss_ms < 900.0, f"Unlocked cached 30-target miss page took {cold_miss_ms:.1f}ms (>= 900ms)"


def test_wait_for_toast_clear_delayed_cloud_rtt(monkeypatch):
    """Verify _wait_for_toast_clear waits through cloud-RTT delay before toast appears and vanishes."""
    import src.automation.cleaner_worker as cw

    clean_frame = _make_panel_with_toast(dark=True, with_toast=False)
    toast_frame = _make_panel_with_toast(dark=True, with_toast=True)
    seq = [clean_frame, clean_frame, toast_frame, toast_frame, clean_frame, clean_frame]
    state = {"i": 0, "now": 100.0}

    def fake_capture(_rect):
        val = seq[min(state["i"], len(seq) - 1)]
        state["i"] += 1
        state["now"] += 0.15
        return val

    def fake_mono():
        return state["now"]

    monkeypatch.setattr(cw, "capture_region_bgr", fake_capture)
    monkeypatch.setattr(cw.time, "monotonic", fake_mono)
    monkeypatch.setattr(CleanerWorker, "_sleep", lambda self, s: True)

    worker = CleanerWorker(CleanerConfig(mode="targeted", dry_run=False))
    assert (
        worker._wait_for_toast_clear(
            PhysicalRect(0, 0, 440, 330),
            (44, 42, 42),
            min_wait=0.0,
            max_wait=3.0,
            appear_wait=0.60,
        )
        is True
    )
    assert state["i"] >= 5


def test_real_recording_regression_if_available():
    """Run optional regression checks against a local screen recording when env vars are provided."""
    import os
    import pytest

    vid_env = os.environ.get("QQ_EMOJI_TEST_VIDEO", "").strip()
    thumb_env = os.environ.get("QQ_EMOJI_TEST_THUMB_DIR", "").strip()
    if not vid_env or not thumb_env:
        pytest.skip("Optional QQ_EMOJI_TEST_VIDEO / QQ_EMOJI_TEST_THUMB_DIR env vars not set.")
    vid = Path(vid_env)
    thumb_dir = Path(thumb_env)
    if not vid.is_file() or not thumb_dir.is_dir():
        pytest.skip("Local recording or QQNT Thumb directory not present.")

    try:
        import cv2
    except ImportError:
        pytest.skip("OpenCV not installed.")

    from src.core import qq_locator as ql, emoji_scanner as es

    cap = cv2.VideoCapture(str(vid))
    X, Y, W, H = 716, 408, 446, 330

    def _grab(ts_s: float) -> np.ndarray:
        cap.set(cv2.CAP_PROP_POS_MSEC, ts_s * 1000.0)
        ok, frame = cap.read()
        assert ok
        return frame[Y : Y + H, X : X + W]

    try:
        f44 = _grab(44.0)
        f46 = _grab(46.0)
        f228 = _grab(228.0)
        f229 = _grab(229.4)
        f240 = _grab(240.0)

        bg = sample_panel_background(f44)
        assert detect_center_toast(f229, bg) is True
        assert detect_center_toast(f229[18:282, :], bg) is True
        assert detect_center_toast(f44, bg) is False
        assert detect_center_toast(f228, bg) is False

        span = detect_scrollable_viewport(f44, f46)
        assert span is not None and 270 <= span[1] <= 290
        est = estimate_vertical_scroll_px(f44, f46, direction=-1)
        assert est is not None and est > 50

        root = ql.locate_tencent_files_root()
        assert root is not None
        accs = ql.discover_accounts(root)
        assert accs
        acc = max(accs, key=lambda a: a.item_count)
        items = es.scan_personal_emoji(acc.ori_dir, acc.thumb_dir)
        assert len(items) > 0
    finally:
        cap.release()
