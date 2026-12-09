"""Tests for qq_locator, emoji_scanner, dedup, exporter, and local_vault."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

from src.core.backup_bin import (
    empty_backup_bin,
    export_backup_entries,
    list_backup_entries,
    move_to_backup_bin,
    permanent_delete_from_backup,
    restore_from_backup_bin,
)
from src.core.dedup import find_duplicate_groups, hamming_distance
from src.core.deleted_store import load_deleted_map, mark_deleted
from src.core.emoji_scanner import (
    EmojiItem,
    detect_real_format,
    scan_account_emojis,
    scan_marketface_emoji,
    scan_personal_emoji,
)
from src.core.exporter import export_emojis
from src.core.qq_locator import discover_accounts, locate_tencent_files_root


def _make_sample_image(path: Path, fmt: str, color: tuple[int, int, int], size=(64, 64)) -> None:
    img = Image.new("RGB", size, color=color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([8, 8, size[0] - 8, size[1] - 8], outline=(255, 255, 255), width=3)
    draw.line([8, 8, size[0] - 8, size[1] - 8], fill=(0, 0, 0), width=2)
    if fmt == "GIF":
        frame2 = Image.new("RGB", size, color=(color[2], color[1], color[0]))
        img.save(path, format="GIF", save_all=True, append_images=[frame2], duration=100, loop=0)
    else:
        img.save(path, format=fmt)


def test_real_qqnt_locator_and_scanner():
    import pytest

    root = locate_tencent_files_root()
    if root is None or not root.is_dir():
        pytest.skip("Local QQNT Tencent Files directory not present on this machine.")
    accounts = discover_accounts(root)
    if not accounts:
        pytest.skip("No local QQNT accounts discovered.")

    target = max(accounts, key=lambda acc: acc.item_count)
    items = scan_personal_emoji(target.ori_dir, target.thumb_dir, compute_sha256=True)
    assert len(items) == target.item_count

    if items:
        formats = {it.real_format for it in items}
        assert formats.issubset({"GIF", "JPG", "PNG", "WEBP", "OTHER"})

    # Ensure dedup runs cleanly on all real items without crashing
    groups = find_duplicate_groups(items, max_hamming=6)
    assert isinstance(groups, list)

    # Also verify marketface scanning when marketface_dir exists
    if target.marketface_dir is not None:
        mf_items = scan_marketface_emoji(target.marketface_dir, compute_sha256=False)
        assert all(it.source == "market" for it in mf_items)
        assert all(it.real_format in ("GIF", "PNG", "JPG", "WEBP") for it in mf_items)
        assert all(it.ori_path.name.lower() not in ("gray.png", "color.png") for it in mf_items)

        combined = scan_account_emojis(
            target.ori_dir,
            target.thumb_dir,
            target.marketface_dir,
            include_marketface=True,
            compute_sha256=False,
        )
        assert len(combined) == len(items) + len(mf_items)


def test_detect_real_format_disguised_extensions(tmp_path: Path):
    gif_as_jpg = tmp_path / "abc.jpg"
    png_as_jpg = tmp_path / "def.jpg"
    webp_as_jpg = tmp_path / "ghi.jpg"
    jpg_real = tmp_path / "jkl.jpg"

    _make_sample_image(gif_as_jpg, "GIF", (200, 40, 40))
    _make_sample_image(png_as_jpg, "PNG", (40, 200, 40))
    _make_sample_image(webp_as_jpg, "WEBP", (40, 40, 200))
    _make_sample_image(jpg_real, "JPEG", (180, 180, 30))

    assert detect_real_format(gif_as_jpg) == "GIF"
    assert detect_real_format(png_as_jpg) == "PNG"
    assert detect_real_format(webp_as_jpg) == "WEBP"
    assert detect_real_format(jpg_real) == "JPG"


def test_synthetic_dedup_and_exporter(tmp_path: Path):
    ori = tmp_path / "Ori"
    thumb = tmp_path / "Thumb"
    ori.mkdir()
    thumb.mkdir()

    # Exact duplicate pair + near duplicate (resized) + distinct image
    _make_sample_image(ori / "1111.jpg", "GIF", (220, 60, 60), size=(96, 96))
    _make_sample_image(ori / "2222.jpg", "GIF", (220, 60, 60), size=(96, 96))
    _make_sample_image(ori / "3333.jpg", "PNG", (220, 60, 60), size=(64, 64))
    # Distinct pattern
    distinct = Image.new("RGB", (64, 64), (20, 180, 220))
    d = ImageDraw.Draw(distinct)
    for y in range(0, 64, 8):
        d.line([0, y, 64, y], fill=(255, 255, 0), width=2)
    distinct.save(ori / "4444.jpg", format="JPEG")

    items = scan_personal_emoji(ori, thumb)
    assert len(items) == 4

    groups = find_duplicate_groups(items, max_hamming=6)
    assert len(groups) >= 1
    first = groups[0]
    assert len(first.items) >= 2
    assert first.keep_item.is_animated is True  # GIF prioritized over static PNG
    assert len(first.recommended_delete_ids()) >= 1
    by_id = {it.id: it for it in items}
    assert hamming_distance(by_id["1111"].dhash, by_id["2222"].dhash) == 0

    export_dir = tmp_path / "exported"
    res = export_emojis(items, export_dir)
    assert res.exported_count == 4
    assert (export_dir / "1111.gif").is_file()
    assert (export_dir / "3333.png").is_file()
    assert (export_dir / "4444.jpg").is_file()

    # Cached scan + hidden_deleted filter test
    cache_file = tmp_path / "scan_cache.json"
    first_scan = scan_personal_emoji(ori, thumb, cache_path=cache_file)
    assert len(first_scan) == 4
    assert cache_file.is_file()

    cached_scan = scan_personal_emoji(ori, thumb, cache_path=cache_file)
    assert [it.id for it in cached_scan] == [it.id for it in first_scan]
    assert [it.dhash for it in cached_scan] == [it.dhash for it in first_scan]

    # Hidden deleted filter stays hidden by ID even if QQNT updates mtime on disk later
    by_id = {it.id: it for it in cached_scan}
    hidden = {"1111": by_id["1111"].mtime}
    filtered_scan = scan_personal_emoji(ori, thumb, cache_path=cache_file, hidden_deleted=hidden)
    assert all(it.id != "1111" for it in filtered_scan)
    assert len(filtered_scan) == 3

    hidden_older = {"1111": by_id["1111"].mtime - 60000.0}
    still_hidden = scan_personal_emoji(ori, thumb, cache_path=cache_file, hidden_deleted=hidden_older)
    assert all(it.id != "1111" for it in still_hidden)
    assert len(still_hidden) == 3

    # 0-byte broken placeholder files in Ori are automatically skipped
    empty_file = ori / "0000EMPTY.jpg"
    empty_file.write_bytes(b"")
    after_empty = scan_personal_emoji(ori, thumb, cache_path=cache_file)
    assert all(it.id != "0000EMPTY" for it in after_empty)
    assert len(after_empty) == 4
    empty_file.unlink()

    # Backup Bin two-stage delete / restore / secondary permanent wipe test
    bin_base = tmp_path / "appdata"
    uin = "999888"
    target_item = by_id["1111"]
    entry = move_to_backup_bin(uin, target_item, reason="qq_deleted", base_dir=bin_base)
    assert entry is not None
    assert entry.backup_file.is_file()
    assert entry.backup_file.suffix == ".gif"
    assert not target_item.ori_path.exists()
    assert "1111" in load_deleted_map(uin, base_dir=bin_base)
    assert len(list_backup_entries(uin, base_dir=bin_base)) == 1

    # Export from backup bin
    recover_dir = tmp_path / "recover"
    assert export_backup_entries(list_backup_entries(uin, base_dir=bin_base), recover_dir) == 1
    assert (recover_dir / "1111.gif").is_file()

    # Restore back to gallery
    assert restore_from_backup_bin(uin, ["1111"], base_dir=bin_base) == 1
    assert target_item.ori_path.is_file()
    assert len(list_backup_entries(uin, base_dir=bin_base)) == 0
    assert "1111" not in load_deleted_map(uin, base_dir=bin_base)

    # Move again and permanently delete (secondary wipe) -> ID remains in deleted_map to prevent resurrection
    assert move_to_backup_bin(uin, target_item, reason="hidden_old", base_dir=bin_base) is not None
    cnt, freed = permanent_delete_from_backup(uin, ["1111"], base_dir=bin_base)
    assert cnt == 1 and freed > 0
    assert len(list_backup_entries(uin, base_dir=bin_base)) == 0
    assert not entry.backup_file.exists()
    assert not target_item.ori_path.exists()
    assert "1111" in load_deleted_map(uin, base_dir=bin_base)

    # Empty backup bin on remaining item
    assert move_to_backup_bin(uin, by_id["3333"], reason="hidden_old", base_dir=bin_base) is not None
    cnt2, _ = empty_backup_bin(uin, base_dir=bin_base)
    assert cnt2 == 1
    assert len(list_backup_entries(uin, base_dir=bin_base)) == 0
