"""Multi-scale NumPy FFT template matching and QQNT spinner tile detection."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image


@dataclass(slots=True, frozen=True)
class MatchResult:
    """Matched emoji bounding box and score inside the captured panel image."""

    x: int
    y: int
    w: int
    h: int
    cx: int
    cy: int
    score: float
    color_diff: float


@dataclass(slots=True, frozen=True)
class SpinnerTile:
    """Detected loading/broken spinner placeholder tile inside the panel."""

    row: int
    col: int
    cx: int
    cy: int
    center_energy: float
    outer_energy: float


def sample_panel_background(panel_bgr: np.ndarray) -> tuple[int, int, int]:
    """Estimate QQNT emoji panel background BGR color via median of corner/edge pixels."""
    if panel_bgr.size == 0:
        return (30, 30, 30)
    h, w = panel_bgr.shape[:2]
    samples = np.concatenate(
        [
            panel_bgr[0, :w],
            panel_bgr[h - 1, :w],
            panel_bgr[:h, 0],
            panel_bgr[:h, w - 1],
        ],
        axis=0,
    )
    med = np.median(samples, axis=0)
    return (int(med[0]), int(med[1]), int(med[2]))


def prepare_template(thumb_path: Path, bg_bgr: tuple[int, int, int]) -> np.ndarray | None:
    """Load Thumb/*.png via Pillow and alpha-composite onto bg_bgr."""
    try:
        with Image.open(thumb_path) as im:
            rgba = im.convert("RGBA")
            bg_rgb = (int(bg_bgr[2]), int(bg_bgr[1]), int(bg_bgr[0]), 255)
            canvas = Image.new("RGBA", rgba.size, bg_rgb)
            canvas.paste(rgba, mask=rgba.getchannel("A"))
            rgb = canvas.convert("RGB")
            arr = np.asarray(rgb, dtype=np.uint8)
            return arr[:, :, ::-1].copy()
    except Exception:
        return None


def _next_fast_len(n: int) -> int:
    """Return smallest 5-smooth number (2^a * 3^b * 5^c) >= n for optimal NumPy FFT speed."""
    if n <= 8:
        return max(2, n)
    best = 1 << (n - 1).bit_length()
    p5 = 1
    while p5 < best:
        p3 = p5
        while p3 < best:
            p2 = p3
            while p2 < n:
                p2 <<= 1
            if p2 < best:
                best = p2
            p3 *= 3
        p5 *= 5
    return best


def _bgr_to_gray_half(bgr: np.ndarray) -> np.ndarray:
    """2x2 anti-aliased box-downscale BGR image to float32 grayscale (0.5x pyramid level)."""
    h, w = bgr.shape[:2]
    h2, w2 = h // 2, w // 2
    box = bgr[: h2 * 2, : w2 * 2].astype(np.float32).reshape(h2, 2, w2, 2, 3).mean(axis=(1, 3))
    return (0.114 * box[:, :, 0] + 0.587 * box[:, :, 1] + 0.299 * box[:, :, 2]).astype(np.float32)


def _integral_2d(arr: np.ndarray) -> np.ndarray:
    """Compute 2D cumulative sum padded with a top row and left column of zeros."""
    h, w = arr.shape[:2]
    c = arr.shape[2]
    out = np.zeros((h + 1, w + 1, c), dtype=np.float64)
    out[1:, 1:, :] = arr.astype(np.float64).cumsum(axis=0).cumsum(axis=1)
    return out


def _match_template_ncc(
    panel_f: np.ndarray,
    panel_int1: np.ndarray,
    panel_int2: np.ndarray,
    panel_ffts: dict[tuple[int, int], np.ndarray],
    template_bgr: np.ndarray,
) -> tuple[float, int, int]:
    """Exact multi-channel TM_CCOEFF_NORMED via 2D FFT + integral images."""
    ph, pw = panel_f.shape[:2]
    th, tw = template_bgr.shape[:2]
    out_h = ph - th + 1
    out_w = pw - tw + 1
    if out_h <= 0 or out_w <= 0:
        return -1.0, 0, 0

    t_f = template_bgr.astype(np.float64)
    t_mean = t_f.mean(axis=(0, 1), keepdims=True)
    t_zero = t_f - t_mean
    t_norm = float(np.sqrt(np.sum(t_zero * t_zero)))
    if t_norm < 1e-6:
        return -1.0, 0, 0

    fft_shape = (_next_fast_len(ph + th - 1), _next_fast_len(pw + tw - 1))
    p_fft = panel_ffts.get(fft_shape)
    if p_fft is None:
        p_fft = np.fft.rfft2(panel_f.astype(np.float64), s=fft_shape, axes=(0, 1))
        panel_ffts[fft_shape] = p_fft

    t_rev = t_zero[::-1, ::-1, :]
    t_fft = np.fft.rfft2(t_rev, s=fft_shape, axes=(0, 1))
    conv = np.fft.irfft2(p_fft * t_fft, s=fft_shape, axes=(0, 1))
    numerator = conv[th - 1 : ph, tw - 1 : pw, :].sum(axis=2)

    win_sum = (
        panel_int1[th : ph + 1, tw : pw + 1, :]
        - panel_int1[0:out_h, tw : pw + 1, :]
        - panel_int1[th : ph + 1, 0:out_w, :]
        + panel_int1[0:out_h, 0:out_w, :]
    )
    win_sq = (
        panel_int2[th : ph + 1, tw : pw + 1, :]
        - panel_int2[0:out_h, tw : pw + 1, :]
        - panel_int2[th : ph + 1, 0:out_w, :]
        + panel_int2[0:out_h, 0:out_w, :]
    )
    area = float(th * tw)
    win_var = np.sum(np.maximum(win_sq - (win_sum * win_sum) / area, 0.0), axis=2)

    # Reject flat/uniform background patches to avoid 0/0 division artifacts
    min_var = area * 12.0
    valid_mask = win_var >= min_var
    if not np.any(valid_mask):
        return -1.0, 0, 0

    denom = t_norm * np.sqrt(np.where(valid_mask, win_var, 1.0))
    score_map = np.where(valid_mask, numerator / denom, -1.0)
    score_map = np.clip(score_map, -1.0, 1.0)
    best_flat = int(np.argmax(score_map))
    by, bx = divmod(best_flat, out_w)
    return float(score_map[by, bx]), int(bx), int(by)


class FastBatchMatcher:
    """Two-stage (0.5x batched grayscale shared-FFT + full-res local ROI NCC) multi-target matcher."""

    def __init__(
        self,
        panel_shape: tuple[int, ...],
        cell_width: float,
        targets_bgr: list[np.ndarray],
        cols: int = 6,
    ) -> None:
        self.ph = int(panel_shape[0])
        self.pw = int(panel_shape[1])
        self.cell_width = float(cell_width) if cell_width > 0 else self.pw / float(max(1, cols))
        self.cols = cols
        self.targets_bgr = targets_bgr
        self.locked_ratio: float | None = None

        self.h2 = max(8, self.ph // 2)
        self.w2 = max(8, self.pw // 2)
        max_tpl_half = int(round(self.cell_width * 0.54)) + 4
        self.fft_shape = (
            _next_fast_len(self.h2 + max_tpl_half),
            _next_fast_len(self.w2 + max_tpl_half),
        )
        self.coarse_ratios = (0.78, 0.84, 0.74, 0.88, 0.94, 0.72, 1.00)
        self._bank: dict[float, tuple[np.ndarray, list[tuple[int, bool, int, int, float]]] | None] = {}

    def reset_scale_lock(self) -> None:
        """Clear locked panel scale ratio (e.g., after manual resize/pause)."""
        self.locked_ratio = None

    def _get_or_build_ratio(
        self, ratio: float
    ) -> tuple[np.ndarray, list[tuple[int, bool, int, int, float]]] | None:
        if ratio in self._bank:
            return self._bank[ratio]

        half_cw = self.cell_width * 0.5
        ffts: list[np.ndarray] = []
        metas: list[tuple[int, bool, int, int, float]] = []

        for idx, tpl in enumerate(self.targets_bgr):
            variants: list[tuple[np.ndarray, bool]] = [(tpl, False)]
            th, tw = tpl.shape[:2]
            if abs(tw - th) > max(tw, th) * 0.12 and min(tw, th) >= 16:
                side = min(tw, th)
                sq = tpl[(th - side) // 2 : (th - side) // 2 + side, (tw - side) // 2 : (tw - side) // 2 + side]
                variants.append((sq, True))

            for var_bgr, is_sq in variants:
                vh, vw = var_bgr.shape[:2]
                target_side = max(10, int(round(half_cw * ratio)))
                sc = target_side / float(max(vw, vh))
                rw = max(8, int(round(vw * sc)))
                rh = max(8, int(round(vh * sc)))
                if rw >= self.w2 or rh >= self.h2:
                    continue

                gray_im = Image.fromarray(var_bgr[:, :, ::-1]).convert("L").resize(
                    (rw, rh), Image.Resampling.BILINEAR
                )
                arr = np.asarray(gray_im, dtype=np.float32)
                if float(np.std(arr)) < 4.0:
                    continue
                arr -= arr.mean()
                norm = float(np.sqrt(np.sum(arr * arr)))
                if norm < 1e-4:
                    continue

                t_fft = np.fft.rfft2(arr[::-1, ::-1], s=self.fft_shape).astype(np.complex64)
                ffts.append(t_fft)
                metas.append((idx, is_sq, rw, rh, norm))

        entry = (np.stack(ffts, axis=0), metas) if ffts else None
        self._bank[ratio] = entry
        return entry

    def _verify_local_roi(
        self,
        panel_bgr: np.ndarray,
        target_idx: int,
        is_sq: bool,
        est_cx: int,
        est_cy: int,
        est_ratio: float,
        threshold: float,
        max_color_diff: float,
    ) -> MatchResult | None:
        tpl = self.targets_bgr[target_idx]
        if is_sq:
            th, tw = tpl.shape[:2]
            side = min(tw, th)
            tpl = tpl[(th - side) // 2 : (th - side) // 2 + side, (tw - side) // 2 : (tw - side) // 2 + side]

        th, tw = tpl.shape[:2]
        base_side = max(tw, th)
        half_roi = int(round(self.cell_width * 0.54)) + 8
        rx0 = max(0, est_cx - half_roi)
        ry0 = max(0, est_cy - half_roi)
        rx1 = min(panel_bgr.shape[1], est_cx + half_roi)
        ry1 = min(panel_bgr.shape[0], est_cy + half_roi)
        roi = panel_bgr[ry0:ry1, rx0:rx1]
        if roi.shape[0] < 16 or roi.shape[1] < 16:
            return None

        roi_f = roi.astype(np.float32)
        int1 = _integral_2d(roi_f)
        int2 = _integral_2d(roi_f * roi_f)
        ffts: dict[tuple[int, int], np.ndarray] = {}
        tpl_pil = Image.fromarray(tpl)

        is_locked = self.locked_ratio is not None
        center_r = self.locked_ratio if is_locked else est_ratio
        deltas = (
            (0.0, -0.015, 0.015, -0.03, 0.03)
            if is_locked
            else (0.0, -0.02, 0.02, -0.04, 0.04, -0.01, 0.01, -0.03, 0.03)
        )

        best: MatchResult | None = None
        best_r = center_r
        for delta in deltas:
            r = round(center_r + delta, 3)
            if not (0.68 <= r <= 1.04):
                continue
            sc = max(16, int(round(self.cell_width * r))) / float(base_side)
            rw = max(12, int(round(tw * sc)))
            rh = max(12, int(round(th * sc)))
            if rw >= roi.shape[1] or rh >= roi.shape[0]:
                continue
            resample = Image.Resampling.BILINEAR if sc < 1.0 else Image.Resampling.BICUBIC
            resized = np.asarray(tpl_pil.resize((rw, rh), resample), dtype=np.uint8)
            if float(np.std(resized)) < 4.0:
                continue

            val, mx, my = _match_template_ncc(roi_f, int1, int2, ffts, resized)
            patch = roi[my : my + rh, mx : mx + rw]
            cdiff = float(np.mean(np.abs(patch.astype(np.float32) - resized.astype(np.float32))))
            if val >= threshold and cdiff <= max_color_diff:
                cand = MatchResult(
                    x=rx0 + mx,
                    y=ry0 + my,
                    w=rw,
                    h=rh,
                    cx=rx0 + mx + rw // 2,
                    cy=ry0 + my + rh // 2,
                    score=float(val),
                    color_diff=cdiff,
                )
                if best is None or cand.score > best.score:
                    best = cand
                    best_r = r
                # When already locked, short-circuit strong matches; when unlocking, search all deltas for true peak
                if is_locked and best.score >= 0.94:
                    break
            elif delta == 0.0 and is_locked and (val < 0.60 or cdiff > max_color_diff * 1.35):
                # Locked scale already differs drastically at 3ch full-res -> obvious non-match
                break

        if best is not None and not is_locked:
            self.locked_ratio = best_r
        return best

    def find_first(
        self,
        panel_bgr: np.ndarray,
        active_indices: list[int],
        threshold: float = 0.83,
        max_color_diff: float = 34.0,
    ) -> tuple[int, MatchResult] | None:
        """Scan panel once with batched 0.5x gray FFT and verify top candidates at full-res ROI."""
        if not active_indices or panel_bgr.shape[0] < 20 or panel_bgr.shape[1] < 20:
            return None

        p_gray = _bgr_to_gray_half(panel_bgr)
        h2, w2 = p_gray.shape
        p64 = p_gray.astype(np.float64)
        int1 = np.zeros((h2 + 1, w2 + 1), dtype=np.float64)
        int1[1:, 1:] = p64.cumsum(axis=0).cumsum(axis=1)
        int2 = np.zeros((h2 + 1, w2 + 1), dtype=np.float64)
        int2[1:, 1:] = (p64 * p64).cumsum(axis=0).cumsum(axis=1)

        p_fft = np.fft.rfft2(p_gray, s=self.fft_shape).astype(np.complex64)
        active_set = set(active_indices)
        coarse_thresh = max(0.45, threshold - 0.38)
        strong_thresh = max(0.68, threshold - 0.14)
        var_cache: dict[tuple[int, int], tuple[int, int, np.ndarray]] = {}
        deferred: dict[tuple[int, bool], tuple[float, float, int, bool, int, int]] = {}

        ratios = [self.locked_ratio] if self.locked_ratio is not None else list(self.coarse_ratios)
        roi_budget = 5 if self.locked_ratio is not None else 999
        roi_used = 0
        for r in ratios:
            entry = self._get_or_build_ratio(r)
            if entry is None:
                continue
            T_stack, metas = entry
            sel = [i for i, m in enumerate(metas) if m[0] in active_set]
            if not sel:
                continue

            convs = np.fft.irfft2(p_fft[None, :, :] * T_stack[sel], s=self.fft_shape, axes=(1, 2))
            strong_cands: list[tuple[float, int, bool, int, int]] = []

            for k, orig_i in enumerate(sel):
                t_idx, is_sq, rw, rh, norm = metas[orig_i]
                if h2 - rh + 1 <= 0 or w2 - rw + 1 <= 0:
                    continue

                v_entry = var_cache.get((rh, rw))
                if v_entry is None:
                    oh, ow = h2 - rh + 1, w2 - rw + 1
                    ws = (
                        int1[rh : h2 + 1, rw : w2 + 1]
                        - int1[:oh, rw : w2 + 1]
                        - int1[rh : h2 + 1, :ow]
                        + int1[:oh, :ow]
                    )
                    wsq = (
                        int2[rh : h2 + 1, rw : w2 + 1]
                        - int2[:oh, rw : w2 + 1]
                        - int2[rh : h2 + 1, :ow]
                        + int2[:oh, :ow]
                    )
                    area = float(rh * rw)
                    wvar = np.maximum(wsq - (ws * ws) / area, 0.0)
                    valid = wvar >= area * 8.0
                    inv_std = np.where(
                        valid, 1.0 / np.sqrt(np.where(valid, wvar, 1.0)), 0.0
                    ).astype(np.float32)
                    v_entry = (oh, ow, inv_std)
                    var_cache[(rh, rw)] = v_entry

                oh, ow, inv_std = v_entry
                sc_map = convs[k, rh - 1 : h2, rw - 1 : w2] * (inv_std / norm)
                bf = int(np.argmax(sc_map))
                bv = float(sc_map.ravel()[bf])
                if bv >= coarse_thresh:
                    by, bx = divmod(bf, ow)
                    ecx, ecy = (bx + rw // 2) * 2, (by + rh // 2) * 2
                    if bv >= strong_thresh:
                        strong_cands.append((bv, t_idx, is_sq, ecx, ecy))
                    else:
                        dkey = (t_idx, is_sq)
                        prev = deferred.get(dkey)
                        if prev is None or bv > prev[0]:
                            deferred[dkey] = (bv, r, t_idx, is_sq, ecx, ecy)

            if strong_cands and roi_used < roi_budget:
                strong_cands.sort(key=lambda x: x[0], reverse=True)
                take = min(5, roi_budget - roi_used) if self.locked_ratio is not None else 5
                for _bv, t_idx, is_sq, ecx, ecy in strong_cands[:take]:
                    roi_used += 1
                    verified = self._verify_local_roi(
                        panel_bgr, t_idx, is_sq, ecx, ecy, r, threshold, max_color_diff
                    )
                    if verified is not None:
                        return t_idx, verified

        if deferred and roi_used < roi_budget:
            rem = min(5, roi_budget - roi_used)
            top_deferred = sorted(deferred.values(), key=lambda x: x[0], reverse=True)[:rem]
            for _bv, best_r, t_idx, is_sq, ecx, ecy in top_deferred:
                verified = self._verify_local_roi(
                    panel_bgr, t_idx, is_sq, ecx, ecy, best_r, threshold, max_color_diff
                )
                if verified is not None:
                    return t_idx, verified

        return None


def find_target_in_panel(
    panel_bgr: np.ndarray,
    template_bgr: np.ndarray,
    cell_width: float | None = None,
    threshold: float = 0.83,
    max_color_diff: float = 34.0,
    cols: int = 6,
) -> MatchResult | None:
    """Find template_bgr inside panel_bgr using fast pyramid + local-ROI NCC."""
    ph, pw = panel_bgr.shape[:2]
    if ph >= 64 and pw >= 64:
        cw = float(cell_width) if (cell_width is not None and cell_width > 0) else pw / float(max(1, cols))
        hit = FastBatchMatcher(panel_bgr.shape, cw, [template_bgr], cols=cols).find_first(
            panel_bgr,
            [0],
            threshold=threshold,
            max_color_diff=max_color_diff,
        )
        return hit[1] if hit is not None else None

    res = _find_single_template(
        panel_bgr,
        template_bgr,
        cell_width=cell_width,
        threshold=threshold,
        max_color_diff=max_color_diff,
        cols=cols,
    )
    if res is not None:
        return res

    # Fallback for non-square emojis cropped to 1:1 square via CSS object-fit: cover in QQNT
    th, tw = template_bgr.shape[:2]
    if abs(tw - th) > max(tw, th) * 0.12:
        side = min(tw, th)
        if side >= 16:
            x0 = (tw - side) // 2
            y0 = (th - side) // 2
            square_tpl = template_bgr[y0 : y0 + side, x0 : x0 + side]
            return _find_single_template(
                panel_bgr,
                square_tpl,
                cell_width=cell_width,
                threshold=threshold,
                max_color_diff=max_color_diff,
                cols=cols,
            )
    return None


def _find_single_template(
    panel_bgr: np.ndarray,
    template_bgr: np.ndarray,
    cell_width: float | None = None,
    threshold: float = 0.83,
    max_color_diff: float = 34.0,
    cols: int = 6,
) -> MatchResult | None:
    ph, pw = panel_bgr.shape[:2]
    th, tw = template_bgr.shape[:2]
    if ph < 20 or pw < 20 or th < 8 or tw < 8:
        return None

    if cell_width is None or cell_width <= 0:
        cell_width = pw / float(max(1, cols))

    panel_f = panel_bgr.astype(np.float32)
    panel_int1 = _integral_2d(panel_f)
    panel_int2 = _integral_2d(panel_f * panel_f)
    panel_ffts: dict[tuple[int, int], np.ndarray] = {}

    tpl_pil = Image.fromarray(template_bgr)

    base_side = max(tw, th)
    coarse_ratios = (0.72, 0.76, 0.80, 0.84, 0.88, 0.92, 0.96, 1.00)
    best: MatchResult | None = None
    best_ratio = 0.85
    best_coarse_score = -1.0

    def _eval_ratio(ratio: float) -> tuple[float, MatchResult | None]:
        target_side = max(16, int(round(cell_width * ratio)))
        scale = target_side / float(base_side)
        rw = max(12, int(round(tw * scale)))
        rh = max(12, int(round(th * scale)))
        if rw >= pw or rh >= ph:
            return -1.0, None

        resample = Image.Resampling.BILINEAR if scale < 1.0 else Image.Resampling.BICUBIC
        resized = np.asarray(tpl_pil.resize((rw, rh), resample), dtype=np.uint8)
        if float(np.std(resized)) < 4.0:
            return -1.0, None

        max_val, mx, my = _match_template_ncc(
            panel_f, panel_int1, panel_int2, panel_ffts, resized
        )
        patch = panel_bgr[my : my + rh, mx : mx + rw]
        color_diff = float(np.mean(np.abs(patch.astype(np.float32) - resized.astype(np.float32))))
        cand = MatchResult(
            x=mx,
            y=my,
            w=rw,
            h=rh,
            cx=mx + rw // 2,
            cy=my + rh // 2,
            score=float(max_val),
            color_diff=color_diff,
        )
        return float(max_val), cand

    for ratio in coarse_ratios:
        raw_score, cand = _eval_ratio(ratio)
        if raw_score > best_coarse_score:
            best_coarse_score = raw_score
            best_ratio = ratio
        if cand is not None and cand.score >= threshold and cand.color_diff <= max_color_diff:
            if best is None or cand.score > best.score:
                best = cand

    if best_coarse_score >= max(0.55, threshold - 0.25):
        for delta in (-0.03, -0.02, -0.01, 0.01, 0.02, 0.03):
            r = round(best_ratio + delta, 3)
            if not (0.68 <= r <= 1.04):
                continue
            _, cand = _eval_ratio(r)
            if cand is not None and cand.score >= threshold and cand.color_diff <= max_color_diff:
                if best is None or cand.score > best.score:
                    best = cand

    return best


def detect_spinner_tiles(
    panel_bgr: np.ndarray,
    cols: int = 6,
    skip_top_left_plus: bool = False,
) -> list[SpinnerTile]:
    """Detect QQNT loading/spinner placeholder tiles inside a 6-column grid screenshot."""
    if panel_bgr.size == 0 or cols <= 0:
        return []

    ph, pw = panel_bgr.shape[:2]
    cell_w = pw / float(cols)
    if cell_w < 24:
        return []
    cell_h = cell_w
    rows = max(1, int(ph // cell_h))

    gray = (
        0.114 * panel_bgr[:, :, 0].astype(np.float32)
        + 0.587 * panel_bgr[:, :, 1].astype(np.float32)
        + 0.299 * panel_bgr[:, :, 2].astype(np.float32)
    )
    results: list[SpinnerTile] = []

    for r in range(rows):
        y0 = int(round(r * cell_h))
        y1 = min(ph, int(round((r + 1) * cell_h)))
        if y1 - y0 < 24:
            continue
        for c in range(cols):
            if skip_top_left_plus and r == 0 and c == 0:
                continue
            x0 = int(round(c * cell_w))
            x1 = min(pw, int(round((c + 1) * cell_w)))
            if x1 - x0 < 24:
                continue

            pad_x = max(2, int((x1 - x0) * 0.08))
            pad_y = max(2, int((y1 - y0) * 0.08))
            tile = gray[y0 + pad_y : y1 - pad_y, x0 + pad_x : x1 - pad_x]
            th, tw = tile.shape[:2]
            if th < 18 or tw < 18:
                continue

            cx0, cx1 = int(tw * 0.33), int(tw * 0.67)
            cy0, cy1 = int(th * 0.33), int(th * 0.67)
            center = tile[cy0:cy1, cx0:cx1]
            if center.size == 0:
                continue

            outer_mask = np.ones_like(tile, dtype=bool)
            outer_mask[int(th * 0.27) : int(th * 0.73), int(tw * 0.27) : int(tw * 0.73)] = False
            outer_pixels = tile[outer_mask]
            if outer_pixels.size == 0:
                continue

            outer_std = float(np.std(outer_pixels))
            if outer_std > 4.5:
                continue

            outer_med = float(np.median(outer_pixels))
            center_diff = np.abs(center - outer_med)
            bright_pixels = np.count_nonzero(center_diff > 22.0)
            bright_ratio = bright_pixels / float(center.size)
            center_std = float(np.std(center))

            if not (0.012 <= bright_ratio <= 0.30 and center_std >= 4.0):
                continue

            outer_diff_ratio = float(
                np.count_nonzero(np.abs(outer_pixels - outer_med) > 16.0)
            ) / float(outer_pixels.size)
            if outer_diff_ratio > 0.025:
                continue

            results.append(
                SpinnerTile(
                    row=r,
                    col=c,
                    cx=(x0 + x1) // 2,
                    cy=(y0 + y1) // 2,
                    center_energy=center_std,
                    outer_energy=outer_std,
                )
            )

    return results


def frames_similar(frame_a: np.ndarray, frame_b: np.ndarray, threshold: float = 0.995) -> bool:
    """Return True if two BGR frames are nearly identical (used to detect scroll bottom)."""
    if frame_a.shape != frame_b.shape or frame_a.size == 0:
        return False
    diff = np.abs(frame_a.astype(np.float32) - frame_b.astype(np.float32))
    mean_norm_diff = float(np.mean(diff)) / 255.0
    similarity = 1.0 - mean_norm_diff
    return similarity >= threshold


def detect_scrollable_viewport(
    prev_bgr: np.ndarray,
    next_bgr: np.ndarray,
) -> tuple[int, int] | None:
    """Detect active scrollable vertical bounds (y0, y1) inside a framed panel, stripping static chrome."""
    if prev_bgr.shape != next_bgr.shape or prev_bgr.size == 0:
        return None
    h = prev_bgr.shape[0]
    if h < 100:
        return None

    row_diff = np.mean(np.abs(prev_bgr.astype(np.float32) - next_bgr.astype(np.float32)), axis=(1, 2))
    active = row_diff > 5.0
    if not np.any(active):
        return None

    # Bridge tiny 1-2px gaps where adjacent scroll rows momentarily match
    closed = active.copy()
    idx = np.flatnonzero(active)
    for k in range(len(idx) - 1):
        if 1 < idx[k + 1] - idx[k] <= 3:
            closed[idx[k] : idx[k + 1] + 1] = True

    best_len = 0
    best_span: tuple[int, int] | None = None
    in_run = False
    start = 0
    for y, val in enumerate(closed):
        if val and not in_run:
            in_run = True
            start = y
        elif not val and in_run:
            in_run = False
            if y - start > best_len:
                best_len = y - start
                best_span = (start, y)
    if in_run and h - start > best_len:
        best_len = h - start
        best_span = (start, h)

    if best_span is None:
        return None
    y0, y1 = best_span
    if (y1 - y0) < max(100, int(h * 0.55)):
        return None
    if not (y0 >= 6 or (h - y1) >= 16):
        return None
    return (int(y0), int(y1))


def _is_toast_patch(
    center: np.ndarray,
    bg_bgr: tuple[int, int, int] | None = None,
) -> bool:
    if center.size == 0:
        return False

    sat = center.max(axis=2).astype(np.int16) - center.min(axis=2).astype(np.int16)
    lum = (
        0.114 * center[:, :, 0].astype(np.float32)
        + 0.587 * center[:, :, 1].astype(np.float32)
        + 0.299 * center[:, :, 2].astype(np.float32)
    )

    frosted = (sat <= 16) & (lum >= 55.0) & (lum <= 215.0)
    bright_white = (sat <= 18) & (lum >= 225.0)
    if (
        float(frosted.mean()) < 0.38
        or float(bright_white.mean()) < 0.025
        or float(np.median(sat)) > 14.0
    ):
        return False

    frosted_lums = lum[frosted]
    frosted_med = float(np.median(frosted_lums))
    if bg_bgr is not None:
        bg_lum = 0.114 * bg_bgr[0] + 0.587 * bg_bgr[1] + 0.299 * bg_bgr[2]
        if abs(frosted_med - bg_lum) < 30.0:
            return False

    iqr = float(np.percentile(frosted_lums, 75) - np.percentile(frosted_lums, 25))
    return iqr <= 48.0


def detect_center_toast(
    panel_bgr: np.ndarray,
    bg_bgr: tuple[int, int, int] | None = None,
) -> bool:
    """Detect QQNT's centered frosted-glass '✓ 删除成功' toast overlay inside panel_bgr."""
    if panel_bgr.size == 0:
        return False
    h, w = panel_bgr.shape[:2]
    if h < 80 or w < 100:
        return False

    center = panel_bgr[int(h * 0.28) : int(h * 0.78), int(w * 0.34) : int(w * 0.66)]
    if _is_toast_patch(center, bg_bgr):
        return True

    # Also check upward-shifted grid center when user framed the bottom tab bar inside panel_rect
    if h / float(w) >= 0.66:
        upper_center = panel_bgr[int(h * 0.20) : int(h * 0.66), int(w * 0.34) : int(w * 0.66)]
        if _is_toast_patch(upper_center, bg_bgr):
            return True

    return False


def estimate_vertical_scroll_px(
    prev_bgr: np.ndarray,
    next_bgr: np.ndarray,
    direction: int = -1,
) -> int | None:
    """Estimate vertical scroll shift dy >= 0 in pixels (direction < 0 down, > 0 up), or None on overshoot/mismatch."""
    if prev_bgr.shape != next_bgr.shape or prev_bgr.size == 0:
        return None
    h, w = prev_bgr.shape[:2]
    if h < 60 or w < 60:
        return None

    h2, w2 = h // 2, w // 2
    p_sub = prev_bgr[: h2 * 2 : 2, : w2 * 2 : 2].astype(np.float32)
    n_sub = next_bgr[: h2 * 2 : 2, : w2 * 2 : 2].astype(np.float32)

    # Check interior scrollable region so a static bottom tab bar never masks zero/real motion
    iy0, iy1 = max(2, int(h2 * 0.10)), min(h2 - 2, int(h2 * 0.75))
    if iy1 > iy0 and float(np.mean(np.abs(p_sub[iy0:iy1] - n_sub[iy0:iy1]))) < 2.5:
        return 0
    if float(np.mean(np.abs(p_sub - n_sub))) < 2.5:
        return 0

    margin = max(4, int(h2 * 0.03))
    if w2 - 2 * margin < 16:
        return None

    # Narrow to active non-static vertical span so static top/bottom chrome (tab bar) is excluded
    row_diff = np.mean(np.abs(p_sub - n_sub), axis=(1, 2))
    active_rows = np.flatnonzero(row_diff > 2.5)
    if active_rows.size == 0:
        return 0
    y_act0 = int(active_rows[0])
    y_act1 = int(active_rows[-1]) + 1
    act_h2 = y_act1 - y_act0
    if act_h2 < 24:
        return 0

    act_margin = max(3, int(act_h2 * 0.03))
    band_h = max(18, int(act_h2 * 0.20))
    if band_h >= act_h2 - 2 * act_margin:
        return None

    if direction < 0:
        y_start = y_act1 - act_margin - band_h
        y_lo, y_hi = y_act0, y_start
    else:
        y_start = y_act0 + act_margin
        y_lo, y_hi = y_start, y_act1 - band_h

    if y_lo > y_hi:
        return None

    band = p_sub[y_start : y_start + band_h, margin : w2 - margin, :]
    b_zero = band - band.mean(axis=(0, 1), keepdims=True)
    b_norm = float(np.linalg.norm(b_zero))
    if b_norm < 1e-4:
        return None

    search_w = n_sub[:, margin : w2 - margin, :]
    best_sc = -1.0
    best_y = y_start
    for y in range(y_lo, y_hi + 1):
        patch = search_w[y : y + band_h, :, :]
        p_zero = patch - patch.mean(axis=(0, 1), keepdims=True)
        p_norm = float(np.linalg.norm(p_zero))
        if p_norm > 1e-4:
            sc = float(np.sum(p_zero * b_zero) / (p_norm * b_norm))
            if sc > best_sc:
                best_sc = sc
                best_y = y

    best_mae = float(np.mean(np.abs(search_w[best_y : best_y + band_h] - band)))
    if best_sc < 0.84 or best_mae > 18.0:
        return None
    return int((y_start - best_y) * 2) if direction < 0 else int((best_y - y_start) * 2)
