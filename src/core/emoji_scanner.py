"""Scan QQNT personal_emoji files fast using metadata cache, Thumb dHash, and thread pool."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from typing import Callable

from PIL import Image, ImageFile

ImageFile.LOAD_TRUNCATED_IMAGES = True

FORMAT_TO_EXT: dict[str, str] = {
    "GIF": ".gif",
    "PNG": ".png",
    "JPG": ".jpg",
    "WEBP": ".webp",
    "OTHER": ".bin",
}


@dataclass(slots=True)
class EmojiItem:
    """Metadata and perceptual hash for a single QQNT favorite or marketface emoji."""

    id: str
    md5: str
    ori_path: Path
    thumb_path: Path | None
    real_format: str
    size_bytes: int
    mtime: float
    width: int
    height: int
    is_animated: bool
    dhash: int
    content_sha256: str = ""
    source: str = "personal"

    @property
    def display_ext(self) -> str:
        """Return corrected file extension for this emoji's real format."""
        return FORMAT_TO_EXT.get(self.real_format, ".bin")

    @property
    def size_kb(self) -> float:
        """Return size in kilobytes."""
        return self.size_bytes / 1024.0


def detect_real_format(path: Path) -> str:
    """Inspect magic bytes of an image file to determine its real format."""
    try:
        with path.open("rb") as fh:
            hdr = fh.read(16)
    except OSError:
        return "OTHER"

    if len(hdr) >= 6 and hdr[:4] == b"GIF8" and hdr[4:6] in (b"7a", b"9a"):
        return "GIF"
    if len(hdr) >= 8 and hdr[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG"
    if len(hdr) >= 3 and hdr[:3] == b"\xff\xd8\xff":
        return "JPG"
    if len(hdr) >= 12 and hdr[:4] == b"RIFF" and hdr[8:12] == b"WEBP":
        return "WEBP"
    return "OTHER"


def compute_dhash_from_image(img: Image.Image, hash_size: int = 8) -> int:
    """Compute a 64-bit horizontal difference hash (dHash) using Pillow."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (128, 128, 128, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        gray = bg.convert("L")
    else:
        gray = img.convert("L")

    resized = gray.resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    if hasattr(resized, "get_flattened_data"):
        pixels = list(resized.get_flattened_data())
    else:
        pixels = list(resized.getdata())
    bits = 0
    row_width = hash_size + 1
    for row in range(hash_size):
        offset = row * row_width
        for col in range(hash_size):
            bits = (bits << 1) | (1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
    return bits


def _inspect_image_metrics(
    ori_path: Path, thumb_path: Path | None, real_format: str
) -> tuple[int, int, bool, int]:
    """Read header dimensions quickly and compute dHash from Thumb when available."""
    width = 0
    height = 0
    is_animated = real_format == "GIF"
    dhash = 0

    try:
        with Image.open(ori_path) as img:
            width, height = img.size
            if not is_animated and bool(getattr(img, "is_animated", False)):
                is_animated = True
            # Compute dHash from tiny 116x116 thumb when present to avoid decoding multi-MB GIFs
            if thumb_path is None or not thumb_path.is_file():
                dhash = compute_dhash_from_image(img)
    except Exception:
        pass

    if dhash == 0 and thumb_path is not None and thumb_path.is_file():
        try:
            with Image.open(thumb_path) as timg:
                if width == 0 or height == 0:
                    width, height = timg.size
                dhash = compute_dhash_from_image(timg)
        except Exception:
            pass

    return width, height, is_animated, dhash


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 digest of file contents."""
    hasher = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                hasher.update(chunk)
        return hasher.hexdigest()
    except OSError:
        return ""


def load_scan_cache(cache_path: Path | None) -> dict[str, dict]:
    """Load persisted per-item scan metadata cache."""
    if cache_path is None or not cache_path.is_file():
        return {}
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_scan_cache(cache_path: Path | None, items: list[EmojiItem]) -> None:
    """Persist per-item scan metadata cache cleanly."""
    if cache_path is None:
        return
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            it.id: {
                "s": it.size_bytes,
                "m": it.mtime,
                "f": it.real_format,
                "w": it.width,
                "h": it.height,
                "a": 1 if it.is_animated else 0,
                "d": it.dhash,
            }
            for it in items
            if it.source == "personal"
        }
        cache_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    except Exception:
        pass


def _scan_one_personal(
    stem: str,
    ori_path: Path,
    thumb_dir: Path | None,
    size_bytes: int,
    mtime: float,
    compute_sha256: bool,
) -> EmojiItem:
    thumb_candidate = (thumb_dir / f"{stem}.png") if thumb_dir is not None else None
    thumb_path = (
        thumb_candidate if (thumb_candidate is not None and thumb_candidate.is_file()) else None
    )
    real_format = detect_real_format(ori_path)
    width, height, is_animated, dhash = _inspect_image_metrics(ori_path, thumb_path, real_format)
    sha256 = compute_file_sha256(ori_path) if compute_sha256 else ""
    return EmojiItem(
        id=stem,
        md5=stem,
        ori_path=ori_path,
        thumb_path=thumb_path,
        real_format=real_format,
        size_bytes=size_bytes,
        mtime=mtime,
        width=width,
        height=height,
        is_animated=is_animated,
        dhash=dhash,
        content_sha256=sha256,
        source="personal",
    )


def scan_personal_emoji(
    ori_dir: Path,
    thumb_dir: Path | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
    compute_sha256: bool = False,
    cache_path: Path | None = None,
    hidden_deleted: dict[str, float] | None = None,
) -> list[EmojiItem]:
    """Scan QQNT personal_emoji/Ori rapidly using metadata cache and thread pool."""
    if not ori_dir.is_dir():
        return []

    raw_entries = [e for e in os.scandir(ori_dir) if e.is_file()]
    stat_rows: list[tuple[str, Path, int, float]] = []
    for entry in raw_entries:
        p = Path(entry.path)
        stem = p.stem
        try:
            st = entry.stat()
            size_bytes = st.st_size
            mtime = st.st_mtime
        except OSError:
            size_bytes = 0
            mtime = 0.0

        if size_bytes <= 0:
            continue
        if hidden_deleted is not None and stem in hidden_deleted:
            continue
        stat_rows.append((stem, p, size_bytes, mtime))

    stat_rows.sort(key=lambda r: r[3], reverse=True)
    total = len(stat_rows)
    if total == 0:
        if progress_cb is not None:
            progress_cb(0, 0)
        return []

    cache = load_scan_cache(cache_path)
    items_by_id: dict[str, EmojiItem] = {}
    misses: list[tuple[str, Path, int, float]] = []

    for stem, p, size_bytes, mtime in stat_rows:
        cached = cache.get(stem)
        if (
            cached is not None
            and not compute_sha256
            and cached.get("s") == size_bytes
            and abs(float(cached.get("m", -1.0)) - mtime) < 0.01
        ):
            thumb_candidate = (thumb_dir / f"{stem}.png") if thumb_dir is not None else None
            thumb_path = (
                thumb_candidate
                if (thumb_candidate is not None and thumb_candidate.is_file())
                else None
            )
            items_by_id[stem] = EmojiItem(
                id=stem,
                md5=stem,
                ori_path=p,
                thumb_path=thumb_path,
                real_format=str(cached.get("f", "OTHER")),
                size_bytes=size_bytes,
                mtime=mtime,
                width=int(cached.get("w", 0)),
                height=int(cached.get("h", 0)),
                is_animated=bool(cached.get("a", 0)),
                dhash=int(cached.get("d", 0)),
                content_sha256="",
                source="personal",
            )
        else:
            misses.append((stem, p, size_bytes, mtime))

    done = len(items_by_id)
    if progress_cb is not None and done > 0:
        progress_cb(done, total)

    if misses:
        workers = min(8, max(2, os.cpu_count() or 4))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(
                    _scan_one_personal,
                    stem,
                    p,
                    thumb_dir,
                    size_bytes,
                    mtime,
                    compute_sha256,
                )
                for stem, p, size_bytes, mtime in misses
            ]
            for fut in as_completed(futures):
                it = fut.result()
                items_by_id[it.id] = it
                done += 1
                if progress_cb is not None and (done % 25 == 0 or done == total):
                    progress_cb(done, total)

    ordered = [items_by_id[stem] for stem, _, _, _ in stat_rows if stem in items_by_id]
    if cache_path is not None and misses:
        save_scan_cache(cache_path, ordered)
    if progress_cb is not None:
        progress_cb(total, total)
    return ordered


def scan_marketface_emoji(
    marketface_dir: Path | None,
    compute_sha256: bool = False,
) -> list[EmojiItem]:
    """Scan QQNT marketface/<pkg_id>/ folders for viewable PNG/GIF sticker caches."""
    if marketface_dir is None or not marketface_dir.is_dir():
        return []

    results: list[EmojiItem] = []
    try:
        pkg_dirs = [e for e in os.scandir(marketface_dir) if e.is_dir() and e.name.isdigit()]
    except OSError:
        return []

    for pkg in pkg_dirs:
        pkg_path = Path(pkg.path)
        by_hash: dict[str, dict[str, Path]] = {}
        try:
            files = [e for e in os.scandir(pkg_path) if e.is_file()]
        except OSError:
            continue

        for entry in files:
            p = Path(entry.path)
            name_low = p.name.lower()
            if name_low in ("gray.png", "color.png"):
                continue
            if name_low.endswith("_temp.gif"):
                base = p.name[: -len("_temp.gif")]
                by_hash.setdefault(base, {})["gif"] = p
            elif name_low.endswith("_aio.png"):
                base = p.name[: -len("_aio.png")]
                by_hash.setdefault(base, {})["aio"] = p
            else:
                fmt = detect_real_format(p)
                if fmt in ("GIF", "PNG", "JPG", "WEBP"):
                    by_hash.setdefault(p.stem, {})["other"] = p

        for base_hash, variants in by_hash.items():
            ori_path = variants.get("gif") or variants.get("other") or variants.get("aio")
            if ori_path is None:
                continue
            thumb_path = variants.get("aio") or ori_path
            real_format = detect_real_format(ori_path)
            if real_format == "OTHER":
                continue

            try:
                st = ori_path.stat()
                size_bytes = st.st_size
                mtime = st.st_mtime
            except OSError:
                size_bytes = 0
                mtime = 0.0

            width, height, is_animated, dhash = _inspect_image_metrics(
                ori_path, thumb_path, real_format
            )
            sha256 = compute_file_sha256(ori_path) if compute_sha256 else ""
            results.append(
                EmojiItem(
                    id=f"mf_{pkg.name}_{base_hash}",
                    md5=base_hash,
                    ori_path=ori_path,
                    thumb_path=thumb_path,
                    real_format=real_format,
                    size_bytes=size_bytes,
                    mtime=mtime,
                    width=width,
                    height=height,
                    is_animated=is_animated,
                    dhash=dhash,
                    content_sha256=sha256,
                    source="market",
                )
            )

    results.sort(key=lambda item: item.mtime, reverse=True)
    return results


def scan_account_emojis(
    ori_dir: Path,
    thumb_dir: Path | None = None,
    marketface_dir: Path | None = None,
    include_marketface: bool = False,
    progress_cb: Callable[[int, int], None] | None = None,
    compute_sha256: bool = False,
    cache_path: Path | None = None,
    hidden_deleted: dict[str, float] | None = None,
) -> list[EmojiItem]:
    """Scan personal_emoji (and optionally marketface) for a QQNT account."""
    personal = scan_personal_emoji(
        ori_dir,
        thumb_dir,
        progress_cb=progress_cb,
        compute_sha256=compute_sha256,
        cache_path=cache_path,
        hidden_deleted=hidden_deleted,
    )
    if not include_marketface or marketface_dir is None:
        return personal
    market = scan_marketface_emoji(marketface_dir, compute_sha256=compute_sha256)
    combined = personal + market
    combined.sort(key=lambda item: item.mtime, reverse=True)
    return combined
