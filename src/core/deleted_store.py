"""Persist confirmed cloud-deleted emoji IDs and clean up orphaned local cache files."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .emoji_scanner import EmojiItem


def _app_data_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "QQEmojiCleaner"


def _safe_uin(uin: str) -> str:
    clean = "".join(ch for ch in uin if ch.isalnum() or ch in ("_", "-"))
    return clean or "default"


def scan_cache_path(uin: str) -> Path:
    """Return per-account scan metadata cache file path."""
    return _app_data_dir() / f"scan_cache_{_safe_uin(uin)}.json"


def deleted_store_path(uin: str, base_dir: Path | None = None) -> Path:
    """Return per-account deleted-emoji filter file path."""
    root = base_dir if base_dir is not None else _app_data_dir()
    return root / f"deleted_{_safe_uin(uin)}.json"


def load_deleted_map(uin: str, base_dir: Path | None = None) -> dict[str, float]:
    """Load {item_id: mtime} of emojis confirmed deleted on QQ cloud."""
    p = deleted_store_path(uin, base_dir)
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        return {str(k): float(v) for k, v in raw.items()}
    except Exception:
        return {}


def save_deleted_map(uin: str, mapping: dict[str, float], base_dir: Path | None = None) -> None:
    """Persist deleted map cleanly."""
    p = deleted_store_path(uin, base_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def mark_deleted(uin: str, item_id: str, mtime: float, base_dir: Path | None = None) -> dict[str, float]:
    """Record an item_id as cloud-deleted with its file mtime."""
    mapping = load_deleted_map(uin, base_dir)
    mapping[item_id] = float(mtime)
    save_deleted_map(uin, mapping, base_dir)
    return mapping


def clear_deleted_map(uin: str, base_dir: Path | None = None) -> None:
    """Clear deleted filter history for an account."""
    p = deleted_store_path(uin, base_dir)
    try:
        if p.is_file():
            p.unlink()
    except OSError:
        pass


def cleanup_orphan_cache(item: EmojiItem) -> None:
    """Best-effort delete local Ori and Thumb cache files after confirmed cloud delete."""
    for path in (item.ori_path, item.thumb_path):
        if path is not None and path.is_file():
            try:
                path.unlink()
            except OSError:
                pass
