"""Manage a local categorized 'Unlimited Emoji Vault' folder."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil

from PIL import Image

from .emoji_scanner import EmojiItem, detect_real_format
from .exporter import export_emojis

IMAGE_EXTS = {".gif", ".png", ".jpg", ".jpeg", ".webp", ".bmp"}


@dataclass(slots=True)
class VaultItem:
    """An image stored in the local emoji vault."""

    path: Path
    category: str
    real_format: str
    size_bytes: int
    mtime: float
    width: int = 0
    height: int = 0

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def is_animated(self) -> bool:
        return self.real_format == "GIF"


def default_vault_root() -> Path:
    """Return default local vault root under user's Documents."""
    docs = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Documents"
    return docs / "QQEmojiVault"


def ensure_vault_initialized(root: Path) -> Path:
    """Ensure root and a default '未分类' category folder exist."""
    root.mkdir(parents=True, exist_ok=True)
    default_cat = root / "未分类"
    default_cat.mkdir(parents=True, exist_ok=True)
    return root


def list_categories(root: Path) -> list[str]:
    """Return sorted category subfolder names inside root."""
    ensure_vault_initialized(root)
    cats = [e.name for e in os.scandir(root) if e.is_dir() and not e.name.startswith(".")]
    cats.sort()
    return cats


def create_category(root: Path, name: str) -> Path:
    """Create a category folder safely."""
    clean = "".join(ch for ch in name.strip() if ch not in r'\/:*?"<>|')
    if not clean:
        raise ValueError("分类名称不能为空或包含非法字符")
    target = root / clean
    target.mkdir(parents=True, exist_ok=True)
    return target


def list_vault_items(root: Path, category: str | None = None, query: str = "") -> list[VaultItem]:
    """List image files in the given category (or all categories when category is None)."""
    ensure_vault_initialized(root)
    folders: list[tuple[str, Path]] = []
    if category:
        cat_dir = root / category
        if cat_dir.is_dir():
            folders.append((category, cat_dir))
    else:
        for cat in list_categories(root):
            folders.append((cat, root / cat))
        # Also include loose images directly under root
        folders.append(("根目录", root))

    q = query.strip().lower()
    results: list[VaultItem] = []
    for cat_name, folder in folders:
        for entry in os.scandir(folder):
            if not entry.is_file():
                continue
            p = Path(entry.path)
            if p.suffix.lower() not in IMAGE_EXTS:
                continue
            if q and q not in p.name.lower() and q not in cat_name.lower():
                continue
            try:
                st = entry.stat()
                size_bytes = st.st_size
                mtime = st.st_mtime
            except OSError:
                size_bytes = 0
                mtime = 0.0
            fmt = detect_real_format(p)
            if fmt == "OTHER":
                fmt = p.suffix.lstrip(".").upper() or "OTHER"
            w, h = 0, 0
            try:
                with Image.open(p) as im:
                    w, h = im.size
            except Exception:
                pass
            results.append(
                VaultItem(
                    path=p,
                    category=cat_name,
                    real_format=fmt,
                    size_bytes=size_bytes,
                    mtime=mtime,
                    width=w,
                    height=h,
                )
            )

    results.sort(key=lambda item: item.mtime, reverse=True)
    return results


def import_from_qq_items(items: list[EmojiItem], root: Path, category: str) -> int:
    """Import QQ EmojiItems into the specified vault category with fixed extensions."""
    dest = create_category(root, category)
    res = export_emojis(items, dest)
    return res.exported_count + res.skipped_count


def import_local_files(file_paths: list[Path], root: Path, category: str) -> int:
    """Import arbitrary local image files into the specified vault category."""
    dest = create_category(root, category)
    count = 0
    for src in file_paths:
        if not src.is_file():
            continue
        target = dest / src.name
        if target.exists():
            stem = src.stem
            ext = src.suffix
            idx = 1
            while (dest / f"{stem}_{idx}{ext}").exists():
                idx += 1
            target = dest / f"{stem}_{idx}{ext}"
        try:
            shutil.copy2(src, target)
            count += 1
        except OSError:
            pass
    return count


def delete_vault_files(paths: list[Path]) -> int:
    """Delete local vault files safely."""
    deleted = 0
    for p in paths:
        try:
            if p.is_file():
                p.unlink()
                deleted += 1
        except OSError:
            pass
    return deleted
