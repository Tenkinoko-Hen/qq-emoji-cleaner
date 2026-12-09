"""Locate QQNT data directories and discover QQ accounts on Windows."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(slots=True)
class QQAccount:
    """Represents a discovered QQNT account with local personal_emoji storage."""

    uin: str
    ori_dir: Path
    thumb_dir: Path
    item_count: int
    marketface_dir: Path | None = None


def _read_user_data_info_ini(ini_path: Path) -> Path | None:
    """Parse Tencent QQ UserDataInfo.ini to extract UserDataSavePath."""
    if not ini_path.is_file():
        return None
    for encoding in ("utf-8-sig", "utf-8", "gbk", "utf-16"):
        try:
            text = ini_path.read_text(encoding=encoding, errors="strict")
            break
        except (UnicodeDecodeError, OSError):
            continue
    else:
        text = ini_path.read_text(encoding="utf-8", errors="ignore")

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";", "[")):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip().lower() == "userdatasavepath":
            candidate = Path(value.strip().strip('"'))
            if candidate.exists():
                return candidate
    return None


def locate_tencent_files_root() -> Path | None:
    """Locate the Tencent Files root directory from UserDataInfo.ini or standard defaults."""
    public_dir = os.environ.get("PUBLIC", r"C:\Users\Public")
    ini_candidates = [
        Path(public_dir) / "Documents" / "Tencent" / "QQ" / "UserDataInfo.ini",
        Path(os.environ.get("APPDATA", "")) / "Tencent" / "QQ" / "UserDataInfo.ini",
    ]
    for ini_path in ini_candidates:
        found = _read_user_data_info_ini(ini_path)
        if found is not None:
            return found

    user_profile = Path(os.environ.get("USERPROFILE", str(Path.home())))
    fallback_candidates = [
        user_profile / "Documents" / "Tencent Files",
        user_profile / "OneDrive" / "Documents" / "Tencent Files",
    ]
    for drive in ("C", "D", "E", "F", "G"):
        fallback_candidates.append(Path(f"{drive}:/Tencent Files"))
        fallback_candidates.append(Path(f"{drive}:/Documents/Tencent Files"))
    for candidate in fallback_candidates:
        try:
            if candidate.is_dir():
                return candidate
        except OSError:
            continue
    return None


def _count_files(folder: Path) -> int:
    """Count non-empty regular files inside a folder without recursing."""
    if not folder.is_dir():
        return 0
    count = 0
    try:
        for entry in os.scandir(folder):
            try:
                if entry.is_file() and entry.stat().st_size > 0:
                    count += 1
            except OSError:
                continue
        return count
    except OSError:
        return 0


def discover_accounts(root: Path) -> list[QQAccount]:
    """Scan numeric QQ account directories under root for personal_emoji/Ori."""
    try:
        if not root.is_dir():
            return []
        entries = sorted(os.scandir(root), key=lambda e: e.name)
    except OSError:
        return []

    accounts: list[QQAccount] = []
    for entry in entries:
        try:
            if not entry.is_dir() or not entry.name.isdigit():
                continue
            personal_dir = Path(entry.path) / "nt_qq" / "nt_data" / "Emoji" / "personal_emoji"
            ori_dir = personal_dir / "Ori"
            thumb_dir = personal_dir / "Thumb"
            mf_dir = personal_dir.parent / "marketface"
            if ori_dir.is_dir():
                accounts.append(
                    QQAccount(
                        uin=entry.name,
                        ori_dir=ori_dir,
                        thumb_dir=thumb_dir,
                        item_count=_count_files(ori_dir),
                        marketface_dir=mf_dir if mf_dir.is_dir() else None,
                    )
                )
        except OSError:
            continue
    return accounts


def build_custom_account(personal_emoji_dir: Path) -> QQAccount | None:
    """Construct a QQAccount from a manually selected personal_emoji or Ori directory."""
    target = personal_emoji_dir
    if target.name.lower() == "ori":
        ori_dir = target
        thumb_dir = target.parent / "Thumb"
        mf_dir = target.parent.parent / "marketface"
        uin = target.parent.parent.parent.parent.parent.name or "custom"
    else:
        ori_dir = target / "Ori"
        thumb_dir = target / "Thumb"
        mf_dir = target.parent / "marketface"
        uin = "custom"
    if not ori_dir.is_dir():
        return None
    if not uin.isdigit():
        uin = f"自定义({target.name})"
    return QQAccount(
        uin=uin,
        ori_dir=ori_dir,
        thumb_dir=thumb_dir,
        item_count=_count_files(ori_dir),
        marketface_dir=mf_dir if mf_dir.is_dir() else None,
    )
