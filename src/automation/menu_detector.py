"""Detect QQNT right-click context menu via click-anchored diffing and 3-row text band analysis."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass(slots=True, frozen=True)
class MenuDetectionResult:
    """Detected QQNT context menu bounds and target middle row ('删除') center."""

    menu_x: int
    menu_y: int
    menu_w: int
    menu_h: int
    delete_x: int
    delete_y: int
    row_centers: tuple[int, int, int] = (0, 0, 0)


def _morph_dilate_3x3(grid: np.ndarray) -> np.ndarray:
    """3x3 binary dilation on a 2D boolean array."""
    h, w = grid.shape
    padded = np.pad(grid, 1, mode="constant", constant_values=False)
    out = np.zeros_like(grid, dtype=bool)
    for dy in range(3):
        for dx in range(3):
            out |= padded[dy : dy + h, dx : dx + w]
    return out


def _morph_erode_3x3(grid: np.ndarray) -> np.ndarray:
    """3x3 binary erosion on a 2D boolean array."""
    h, w = grid.shape
    padded = np.pad(grid, 1, mode="constant", constant_values=False)
    out = np.ones_like(grid, dtype=bool)
    for dy in range(3):
        for dx in range(3):
            out &= padded[dy : dy + h, dx : dx + w]
    return out


def _find_connected_boxes(mask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    """Return list of (x, y, w, h, pixel_count) for 8-connected components in a small boolean mask."""
    h, w = mask.shape
    visited = np.zeros((h, w), dtype=bool)
    boxes: list[tuple[int, int, int, int, int]] = []

    ys, xs = np.nonzero(mask)
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if visited[sy, sx]:
            continue
        visited[sy, sx] = True
        queue = deque([(sy, sx)])
        min_x = max_x = sx
        min_y = max_y = sy
        count = 0

        while queue:
            cy, cx = queue.popleft()
            count += 1
            if cx < min_x:
                min_x = cx
            if cx > max_x:
                max_x = cx
            if cy < min_y:
                min_y = cy
            if cy > max_y:
                max_y = cy

            y0 = max(0, cy - 1)
            y1 = min(h, cy + 2)
            x0 = max(0, cx - 1)
            x1 = min(w, cx + 2)
            for ny in range(y0, y1):
                for nx in range(x0, x1):
                    if mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        queue.append((ny, nx))

        boxes.append((min_x, min_y, max_x - min_x + 1, max_y - min_y + 1, count))
    return boxes


def _find_1d_runs(
    mask_1d: np.ndarray,
    min_len: int = 2,
    max_gap: int = 2,
) -> list[tuple[int, int]]:
    """Bridge small internal gaps <= max_gap and return inclusive (start, end) runs with length >= min_len."""
    n = len(mask_1d)
    if n == 0:
        return []
    m = mask_1d.copy()
    i = 0
    while i < n:
        if m[i]:
            j = i
            while j < n and m[j]:
                j += 1
            k = j
            while k < n and not m[k]:
                k += 1
            if k < n and (k - j) <= max_gap:
                m[j:k] = True
                continue
            i = k
        else:
            i += 1

    runs: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if m[i]:
            j = i
            while j < n and m[j]:
                j += 1
            if (j - i) >= min_len:
                runs.append((i, j - 1))
            i = j
        else:
            i += 1
    return runs


def _trim_to_menu_surface(
    img_after: np.ndarray,
    mx: int,
    my: int,
    mw: int,
    mh: int,
) -> tuple[int, int, int, int]:
    """Trim non-menu protrusions (e.g. adjacent playing GIF) inward to the solid menu surface."""
    patch = img_after[my : my + mh, mx : mx + mw].astype(np.float32)
    cy0, cy1 = int(mh * 0.2), max(int(mh * 0.2) + 1, int(mh * 0.8))
    cx0, cx1 = int(mw * 0.2), max(int(mw * 0.2) + 1, int(mw * 0.8))
    bg = np.median(patch[cy0:cy1, cx0:cx1].reshape(-1, 3), axis=0)
    surf = np.abs(patch - bg).max(axis=2) <= 22.0

    col_cov = surf.mean(axis=0)
    c_runs = _find_1d_runs(col_cov >= 0.55, min_len=40, max_gap=2)
    if not c_runs:
        return mx, my, mw, mh
    best_c = max(c_runs, key=lambda r: r[1] - r[0])
    tx0, tx1 = best_c[0], best_c[1] + 1

    row_cov = surf[:, tx0:tx1].mean(axis=1)
    r_runs = _find_1d_runs(row_cov >= 0.50, min_len=45, max_gap=2)
    if not r_runs:
        return mx + tx0, my, tx1 - tx0, mh
    best_r = max(r_runs, key=lambda r: r[1] - r[0])
    ty0, ty1 = best_r[0], best_r[1] + 1
    return mx + tx0, my + ty0, tx1 - tx0, ty1 - ty0


def _search_menu_in_regions(
    mask_full: np.ndarray,
    img_after: np.ndarray,
    regions: list[tuple[int, int, int, int]],
    offset_x: int,
    offset_y: int,
    lcx: int | None,
    lcy: int | None,
    min_w: int,
    max_w: int,
    min_h: int,
    max_h: int,
) -> MenuDetectionResult | None:
    """Search candidate ROI regions for a genuine 3-row context menu and return Row 2 ('删除') center."""
    best_result: MenuDetectionResult | None = None
    best_score = -1e9
    step = 4

    for qx0, qy0, qx1, qy1 in regions:
        sub_mask = mask_full[qy0:qy1, qx0:qx1]
        sh, sw = sub_mask.shape
        if sh < min_h or sw < min_w:
            continue
        dh, dw = sh // step, sw // step
        if dh < 4 or dw < 4:
            continue

        small = sub_mask[: dh * step, : dw * step].reshape(dh, step, dw, step).any(axis=(1, 3))
        # 2-pass closing bridges up to ~16px text-row gaps on dark-on-dark panels
        closed = _morph_erode_3x3(_morph_erode_3x3(_morph_dilate_3x3(_morph_dilate_3x3(small))))

        for sx, sy, sw_c, sh_c, _count in _find_connected_boxes(closed):
            fx = qx0 + sx * step
            fy = qy0 + sy * step
            fw = sw_c * step
            fh = sh_c * step
            if not (min_w <= fw <= max_w + 90 and min_h <= fh <= max_h + 90):
                continue

            if lcx is not None and lcy is not None:
                dx_dist = max(0, fx - lcx, lcx - (fx + fw))
                dy_dist = max(0, fy - lcy, lcy - (fy + fh))
                if dx_dist > 28 or dy_dist > 28:
                    continue

            local_m = mask_full[fy : fy + fh, fx : fx + fw]
            ry_idx = np.nonzero(local_m.any(axis=1))[0]
            rx_idx = np.nonzero(local_m.any(axis=0))[0]
            if len(ry_idx) < min_h * 0.7 or len(rx_idx) < min_w * 0.7:
                continue

            mx0 = fx + int(rx_idx[0])
            my0 = fy + int(ry_idx[0])
            mw0 = int(rx_idx[-1] - rx_idx[0] + 1)
            mh0 = int(ry_idx[-1] - ry_idx[0] + 1)

            cands = [(mx0, my0, mw0, mh0)]
            trimmed = _trim_to_menu_surface(img_after, mx0, my0, mw0, mh0)
            if trimmed != cands[0]:
                cands.append(trimmed)

            for mx, my, mw, mh in cands:
                if not (min_w <= mw <= max_w and min_h <= mh <= max_h):
                    continue
                aspect = mw / float(mh)
                if not (0.45 <= aspect <= 2.4):
                    continue
                if lcx is not None and lcy is not None:
                    cdx = max(0, mx - lcx, lcx - (mx + mw))
                    cdy = max(0, my - lcy, lcy - (my + mh))
                    if cdx > 28 or cdy > 28:
                        continue

                pad_x = max(4, int(mw * 0.08))
                pad_y = max(3, int(mh * 0.04))
                interior = img_after[
                    my + pad_y : my + mh - pad_y,
                    mx + pad_x : mx + mw - pad_x,
                ].astype(np.float32)
                if interior.shape[0] < 36 or interior.shape[1] < 30:
                    continue

                # BGR luminance
                lum = (
                    0.114 * interior[:, :, 0]
                    + 0.587 * interior[:, :, 1]
                    + 0.299 * interior[:, :, 2]
                )
                bg_lum = float(np.median(lum))
                text_mask = np.abs(lum - bg_lum) > 28.0
                row_text_cnt = text_mask.sum(axis=1)

                min_cols = max(3, int(interior.shape[1] * 0.04))
                max_cols = int(interior.shape[1] * 0.85)
                row_is_text = (row_text_cnt >= min_cols) & (row_text_cnt <= max_cols)

                min_bh = max(5, int(mh * 0.06))
                max_bh = max(28, int(mh * 0.30))
                max_bgap = max(2, int(mh * 0.03))
                bands = _find_1d_runs(row_is_text, min_len=min_bh, max_gap=max_bgap)
                bands = [b for b in bands if min_bh <= (b[1] - b[0] + 1) <= max_bh]
                if len(bands) != 3:
                    continue

                centers = [(b[0] + b[1]) / 2.0 for b in bands]
                gap1 = centers[1] - centers[0]
                gap2 = centers[2] - centers[1]
                avg_gap = (gap1 + gap2) / 2.0
                if avg_gap < max(15.0, mh * 0.18):
                    continue
                if abs(gap1 - gap2) > max(4.0, avg_gap * 0.25):
                    continue

                ih = float(interior.shape[0])
                if not (
                    centers[0] < ih * 0.45
                    and ih * 0.30 <= centers[1] <= ih * 0.70
                    and centers[2] > ih * 0.55
                ):
                    continue

                non_text = lum[~text_mask]
                if len(non_text) < 100:
                    continue
                iqr = float(np.percentile(non_text, 75) - np.percentile(non_text, 25))
                if iqr > 22.0:
                    continue

                del_x = offset_x + mx + mw // 2
                del_y = offset_y + my + pad_y + int(round(centers[1]))
                row_centers = (
                    offset_y + my + pad_y + int(round(centers[0])),
                    del_y,
                    offset_y + my + pad_y + int(round(centers[2])),
                )

                spacing_err = abs(gap1 - gap2) / avg_gap
                score = 100.0 - spacing_err * 30.0 - iqr * 0.5
                if lcx is not None and lcy is not None:
                    corner_d = min(
                        abs(mx - lcx) + abs(my - lcy),
                        abs(mx - lcx) + abs(my + mh - lcy),
                        abs(mx + mw - lcx) + abs(my - lcy),
                        abs(mx + mw - lcx) + abs(my + mh - lcy),
                    )
                    score -= corner_d * 0.3

                if score > best_score:
                    best_score = score
                    best_result = MenuDetectionResult(
                        menu_x=offset_x + mx,
                        menu_y=offset_y + my,
                        menu_w=mw,
                        menu_h=mh,
                        delete_x=del_x,
                        delete_y=del_y,
                        row_centers=row_centers,
                    )

    return best_result


def detect_delete_menu_target(
    img_before: np.ndarray,
    img_after: np.ndarray,
    offset_x: int = 0,
    offset_y: int = 0,
    min_w: int = 55,
    max_w: int = 380,
    min_h: int = 60,
    max_h: int = 300,
    click_x: int | None = None,
    click_y: int | None = None,
) -> MenuDetectionResult | None:
    """Locate the middle '删除' row center of QQNT's 3-item emoji context menu."""
    if img_before.shape != img_after.shape or img_before.size == 0:
        return None

    h, w = img_before.shape[:2]
    diff = np.abs(img_before.astype(np.int16) - img_after.astype(np.int16)).mean(axis=2)
    mask_full = diff > 7.0

    lcx = (click_x - offset_x) if click_x is not None else None
    lcy = (click_y - offset_y) if click_y is not None else None

    if lcx is not None and lcy is not None and 0 <= lcx < w and 0 <= lcy < h:
        m = 10
        strict_quadrants = [
            (max(0, lcx - m), max(0, lcy - m), w, h),
            (max(0, lcx - m), 0, w, min(h, lcy + m)),
            (0, max(0, lcy - m), min(w, lcx + m), h),
            (0, 0, min(w, lcx + m), min(h, lcy + m)),
        ]
        res = _search_menu_in_regions(
            mask_full, img_after, strict_quadrants,
            offset_x, offset_y, lcx, lcy, min_w, max_w, min_h, max_h,
        )
        if res is not None:
            return res

        half_planes = [
            (max(0, lcx - m), 0, w, h),
            (0, 0, min(w, lcx + m), h),
        ]
        res = _search_menu_in_regions(
            mask_full, img_after, half_planes,
            offset_x, offset_y, lcx, lcy, min_w, max_w, min_h, max_h,
        )
        if res is not None:
            return res

    return _search_menu_in_regions(
        mask_full, img_after, [(0, 0, w, h)],
        offset_x, offset_y, lcx, lcy, min_w, max_w, min_h, max_h,
    )
