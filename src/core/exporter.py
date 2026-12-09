"""Lossless emoji exporter that preserves original files and fixes extensions."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import shutil
from typing import Callable

from .emoji_scanner import EmojiItem


@dataclass(slots=True)
class ExportResult:
    """Summary of an export operation."""

    exported_count: int
    skipped_count: int
    failed_count: int
    dest_dir: Path
    exported_paths: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _unique_dest_path(dest_dir: Path, stem: str, ext: str) -> Path:
    """Generate a non-colliding file path inside dest_dir."""
    candidate = dest_dir / f"{stem}{ext}"
    if not candidate.exists():
        return candidate
    idx = 1
    while True:
        candidate = dest_dir / f"{stem}_{idx}{ext}"
        if not candidate.exists():
            return candidate
        idx += 1


def export_emojis(
    items: list[EmojiItem],
    dest_dir: Path,
    progress_cb: Callable[[int, int], None] | None = None,
    overwrite: bool = False,
) -> ExportResult:
    """Copy selected EmojiItem source files to dest_dir with corrected extensions."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    exported = 0
    skipped = 0
    failed = 0
    exported_paths: list[Path] = []
    errors: list[str] = []
    total = len(items)

    for idx, item in enumerate(items, start=1):
        if not item.ori_path.is_file():
            failed += 1
            errors.append(f"源文件不存在: {item.ori_path}")
            if progress_cb is not None:
                progress_cb(idx, total)
            continue

        ext = item.display_ext
        target = dest_dir / f"{item.md5}{ext}"
        if target.exists() and not overwrite:
            # Check if identical size; if so skip, otherwise disambiguate
            try:
                if target.stat().st_size == item.size_bytes:
                    skipped += 1
                    exported_paths.append(target)
                    if progress_cb is not None:
                        progress_cb(idx, total)
                    continue
            except OSError:
                pass
            target = _unique_dest_path(dest_dir, item.md5, ext)

        try:
            shutil.copy2(item.ori_path, target)
            exported += 1
            exported_paths.append(target)
        except OSError as exc:
            failed += 1
            errors.append(f"{item.md5}: {exc}")

        if progress_cb is not None and (idx % 10 == 0 or idx == total):
            progress_cb(idx, total)

    return ExportResult(
        exported_count=exported,
        skipped_count=skipped,
        failed_count=failed,
        dest_dir=dest_dir,
        exported_paths=exported_paths,
        errors=errors,
    )
