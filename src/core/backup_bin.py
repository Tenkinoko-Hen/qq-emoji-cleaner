"""Two-stage Backup Bin (quarantine) for soft-hiding, restoring, and permanently wiping emojis."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import shutil

from .deleted_store import cleanup_orphan_cache, load_deleted_map, mark_deleted, save_deleted_map
from .emoji_scanner import EmojiItem


@dataclass(slots=True)
class BackupEntry:
    """Metadata for an emoji moved to the Backup Bin."""

    id: str
    md5: str
    backup_path: str
    thumb_backup_path: str
    ori_path: str
    thumb_path: str
    real_format: str
    size_bytes: int
    mtime: float
    deleted_at: float
    width: int
    height: int
    is_animated: bool
    reason: str = "qq_deleted"  # "qq_deleted" | "hidden_old"

    @property
    def backup_file(self) -> Path:
        return Path(self.backup_path)

    @property
    def thumb_backup_file(self) -> Path | None:
        return Path(self.thumb_backup_path) if self.thumb_backup_path else None

    @property
    def reason_label(self) -> str:
        return "QQ已清理" if self.reason == "qq_deleted" else "已从图库隐藏"


def _app_data_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "QQEmojiCleaner"


def _safe_uin(uin: str) -> str:
    clean = "".join(ch for ch in uin if ch.isalnum() or ch in ("_", "-"))
    return clean or "default"


def backup_bin_dir(uin: str, base_dir: Path | None = None) -> Path:
    """Return per-account Backup Bin folder."""
    root = base_dir if base_dir is not None else _app_data_dir()
    return root / "backup_bin" / _safe_uin(uin)


def _manifest_path(uin: str, base_dir: Path | None = None) -> Path:
    return backup_bin_dir(uin, base_dir) / "manifest.json"


def _load_manifest(uin: str, base_dir: Path | None = None) -> dict[str, dict]:
    p = _manifest_path(uin, base_dir)
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_manifest(uin: str, data: dict[str, dict], base_dir: Path | None = None) -> None:
    p = _manifest_path(uin, base_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def move_to_backup_bin(
    uin: str,
    item: EmojiItem,
    reason: str = "qq_deleted",
    base_dir: Path | None = None,
    deleted_map_override: Path | None = None,
) -> BackupEntry | None:
    """Copy emoji with real extension to Backup Bin, hide from gallery, and unlink local cache."""
    bin_dir = backup_bin_dir(uin, base_dir)
    thumbs_dir = bin_dir / "thumbs"
    bin_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir.mkdir(parents=True, exist_ok=True)

    backup_file = bin_dir / f"{item.md5}{item.display_ext}"
    if item.ori_path.is_file():
        try:
            shutil.copy2(item.ori_path, backup_file)
        except OSError:
            return None
    elif not backup_file.is_file():
        return None

    thumb_backup = ""
    if item.thumb_path is not None and item.thumb_path.is_file():
        t_dst = thumbs_dir / f"{item.md5}.png"
        try:
            shutil.copy2(item.thumb_path, t_dst)
            thumb_backup = str(t_dst)
        except OSError:
            thumb_backup = ""

    entry = BackupEntry(
        id=item.id,
        md5=item.md5,
        backup_path=str(backup_file),
        thumb_backup_path=thumb_backup,
        ori_path=str(item.ori_path),
        thumb_path=str(item.thumb_path) if item.thumb_path is not None else "",
        real_format=item.real_format,
        size_bytes=item.size_bytes,
        mtime=item.mtime,
        deleted_at=datetime.now().timestamp(),
        width=item.width,
        height=item.height,
        is_animated=item.is_animated,
        reason=reason,
    )

    manifest = _load_manifest(uin, base_dir)
    manifest[item.id] = asdict(entry)
    _save_manifest(uin, manifest, base_dir)

    if base_dir is None:
        mark_deleted(uin, item.id, item.mtime)
    else:
        mark_deleted(uin, item.id, item.mtime, base_dir=base_dir)
    cleanup_orphan_cache(item)
    return entry


def list_backup_entries(uin: str, base_dir: Path | None = None) -> list[BackupEntry]:
    """Return all valid BackupEntry items for an account, newest first."""
    manifest = _load_manifest(uin, base_dir)
    entries: list[BackupEntry] = []
    dirty = False
    for key in list(manifest.keys()):
        raw = manifest[key]
        try:
            entry = BackupEntry(**raw)
        except Exception:
            del manifest[key]
            dirty = True
            continue
        if not Path(entry.backup_path).is_file():
            del manifest[key]
            dirty = True
            continue
        entries.append(entry)

    if dirty:
        _save_manifest(uin, manifest, base_dir)

    entries.sort(key=lambda e: e.deleted_at, reverse=True)
    return entries


def restore_from_backup_bin(
    uin: str,
    entry_ids: list[str],
    base_dir: Path | None = None,
) -> int:
    """Restore backed-up emojis back to their original QQ cache folder and unhide them."""
    if not entry_ids:
        return 0
    manifest = _load_manifest(uin, base_dir)
    deleted_map = load_deleted_map(uin, base_dir=base_dir)
    restored = 0

    for eid in entry_ids:
        raw = manifest.get(eid)
        if raw is None:
            continue
        entry = BackupEntry(**raw)
        src = Path(entry.backup_path)
        ori_dst = Path(entry.ori_path)
        if src.is_file():
            try:
                ori_dst.parent.mkdir(parents=True, exist_ok=True)
                if not ori_dst.is_file():
                    shutil.copy2(src, ori_dst)
                    # Touch mtime so it matches or stays visible
                    os.utime(ori_dst, (entry.mtime, entry.mtime))
            except OSError:
                continue

        if entry.thumb_backup_path and entry.thumb_path:
            tsrc = Path(entry.thumb_backup_path)
            tdst = Path(entry.thumb_path)
            if tsrc.is_file() and not tdst.is_file():
                try:
                    tdst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(tsrc, tdst)
                except OSError:
                    pass

        for p in (src, Path(entry.thumb_backup_path) if entry.thumb_backup_path else None):
            if p is not None and p.is_file():
                try:
                    p.unlink()
                except OSError:
                    pass

        manifest.pop(eid, None)
        deleted_map.pop(eid, None)
        restored += 1

    _save_manifest(uin, manifest, base_dir)
    save_deleted_map(uin, deleted_map, base_dir=base_dir)
    return restored


def permanent_delete_from_backup(
    uin: str,
    entry_ids: list[str],
    base_dir: Path | None = None,
) -> tuple[int, int]:
    """Permanently delete backup files AND any lingering QQ local Ori/Thumb files."""
    if not entry_ids:
        return 0, 0
    manifest = _load_manifest(uin, base_dir)
    deleted_map = load_deleted_map(uin, base_dir=base_dir)
    count = 0
    freed_bytes = 0

    for eid in entry_ids:
        raw = manifest.pop(eid, None)
        if raw is None:
            continue
        entry = BackupEntry(**raw)
        freed_bytes += entry.size_bytes
        for p_str in (entry.backup_path, entry.thumb_backup_path, entry.ori_path, entry.thumb_path):
            if not p_str:
                continue
            p = Path(p_str)
            if p.is_file():
                try:
                    p.unlink()
                except OSError:
                    pass
        # Keep in deleted_map permanently so QQ cache re-writes / syncs never resurrect wiped emojis
        deleted_map[eid] = datetime.now().timestamp()
        count += 1

    _save_manifest(uin, manifest, base_dir)
    save_deleted_map(uin, deleted_map, base_dir=base_dir)
    return count, freed_bytes


def empty_backup_bin(uin: str, base_dir: Path | None = None) -> tuple[int, int]:
    """Permanently delete all entries in an account's Backup Bin."""
    entries = list_backup_entries(uin, base_dir=base_dir)
    return permanent_delete_from_backup(uin, [e.id for e in entries], base_dir=base_dir)


def export_backup_entries(entries: list[BackupEntry], dest_dir: Path) -> int:
    """Export Backup Bin files to a user-chosen folder with corrected extensions."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    exported = 0
    for e in entries:
        src = e.backup_file
        if not src.is_file():
            continue
        target = dest_dir / src.name
        if target.exists():
            idx = 1
            while (dest_dir / f"{src.stem}_{idx}{src.suffix}").exists():
                idx += 1
            target = dest_dir / f"{src.stem}_{idx}{src.suffix}"
        try:
            shutil.copy2(src, target)
            exported += 1
        except OSError:
            pass
    return exported
