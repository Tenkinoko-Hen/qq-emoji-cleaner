"""Application entry point for QQ 表情管家 (QQEmojiCleaner) v2.0.0."""

from __future__ import annotations

import multiprocessing
import os
from pathlib import Path
import sys
import traceback

from PySide6.QtGui import QIcon, QImageReader
from PySide6.QtWidgets import QApplication, QMessageBox

from src.automation.win_input import PhysicalRect, ensure_dpi_aware
from src.ui.main_window import MainWindow
from src.ui.theme import build_stylesheet, get_tokens, load_theme_name


def resource_path(rel_path: str) -> Path:
    """Resolve bundled resource path for both source run and PyInstaller frozen EXE."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base = Path(sys._MEIPASS)  # type: ignore[attr-defined]
    else:
        base = Path(__file__).resolve().parent
    return base / rel_path


def _close_splash() -> None:
    """Close PyInstaller bootloader splash screen if active."""
    try:
        import pyi_splash  # type: ignore[import-not-found]

        pyi_splash.close()
    except Exception:
        pass


def _install_crash_handler() -> None:
    """Log unhandled exceptions to %LOCALAPPDATA% and display a dialog in GUI mode."""
    def _handle_exception(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        log_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "QQEmojiCleaner"
        log_file = log_dir / "crash.log"
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_file.write_text(tb_text, encoding="utf-8")
        except OSError:
            pass
        if QApplication.instance() is not None:
            QMessageBox.critical(
                None,
                "程序遇到未处理异常",
                f"发生意外错误，详情已记录到：\n{log_file}\n\n错误信息：{exc_value}",
            )
        else:
            sys.stderr.write(tb_text)

    sys.excepthook = _handle_exception


def _run_self_test(report_path: Path, shots_dir: Path | None = None) -> int:
    """Run non-interactive frozen/source self-test exercising dark & light themes and GIF QMovie."""
    lines: list[str] = []
    paint_errors: list[str] = []

    def _capture_excepthook(exc_type, exc_value, exc_tb) -> None:
        paint_errors.append("".join(traceback.format_exception(exc_type, exc_value, exc_tb)))

    old_hook = sys.excepthook
    sys.excepthook = _capture_excepthook
    try:
        import mss
        import numpy
        import PIL
        import pynput.keyboard._win32  # noqa: F401
        import pynput.mouse._win32  # noqa: F401
        from PySide6.QtCore import QThreadPool
        from src.core.emoji_scanner import scan_account_emojis
        from src.core.qq_locator import discover_accounts, locate_tencent_files_root

        ensure_dpi_aware()
        app = QApplication(sys.argv)
        app.setApplicationName("QQ 表情管家")

        icon_file = resource_path("assets/app_icon.ico")
        icon = QIcon(str(icon_file)) if icon_file.is_file() else QIcon()
        assert not icon.isNull(), f"App icon failed to load from {icon_file}"

        formats = sorted(
            fmt.data().decode("ascii", errors="ignore").lower()
            for fmt in QImageReader.supportedImageFormats()
        )
        for req in ("gif", "jpeg", "png", "webp"):
            assert req in formats, f"Missing Qt imageformat: {req} (got {formats})"

        win = MainWindow(auto_scan=False, theme_name="dark")
        win.setWindowIcon(icon)

        root = locate_tencent_files_root()
        accounts = discover_accounts(root) if root is not None else []
        gif_checked = "skipped (no local QQNT account)"
        loaded_count = 0
        if accounts:
            acc = accounts[0]
            items = scan_account_emojis(
                acc.ori_dir, acc.thumb_dir, acc.marketface_dir, include_marketface=False, compute_sha256=False
            )
            loaded_count = len(items)
            win.accounts = accounts
            win._populate_accounts()
            win.load_items_directly(items)

            gif_item = next((it for it in items if it.real_format == "GIF"), None)
            if gif_item is not None:
                win.inspector_panel.set_focused_item(gif_item)
                app.processEvents()
                mv = win.inspector_panel._movie
                assert mv is not None and mv.isValid(), "Inline Inspector QMovie invalid"
                gif_checked = f"OK ({gif_item.ori_path.name}, frames={mv.frameCount()})"

            # Pre-select 3 items so the floating selection dock & inspector queue strip also render
            for sample in items[:3]:
                win.selected_ids.add(sample.id)
            win._on_selection_changed()

        if shots_dir is not None:
            shots_dir.mkdir(parents=True, exist_ok=True)

        # Render & verify Dark theme across all 3 pages (图库 / 去重 / 备份站)
        win.show()
        win.apply_theme("dark", persist=False)
        app.processEvents()
        QThreadPool.globalInstance().waitForDone(3000)
        app.processEvents()
        for page_idx in range(3):
            win.switch_page(page_idx)
            app.processEvents()
            pix = win.grab()
            assert not pix.isNull(), f"Dark grab() failed on page {page_idx}"
            if shots_dir is not None and page_idx == 0:
                pix.save(str(shots_dir / "dark_gallery.png"))
            elif shots_dir is not None and page_idx == 2:
                pix.save(str(shots_dir / "dark_backup_bin.png"))

        # Exercise show_toast with duration_ms kwarg
        win.show_toast("自检完成", "success", duration_ms=1500)
        app.processEvents()

        # Exercise AgentOverlayController (glow rings + cursor tag + bottom control dock + pause state)
        win.agent_overlay.start_session(
            "QQ 表情管家 · 精准点杀",
            "real",
            panel_rect=PhysicalRect(120, 120, 440, 330),
        )
        win.agent_overlay.set_progress(3, 20)
        win.agent_overlay.set_action_hint("锁定第 2 行「删除」· 点击清理")
        app.processEvents()
        assert win.agent_overlay.dock.capture_excluded is True, "AgentControlDock WDA_EXCLUDEFROMCAPTURE failed"
        assert win.agent_overlay.glow.all_excluded is True, "AgentGlowOverlay WDA_EXCLUDEFROMCAPTURE failed"
        if shots_dir is not None:
            pix_dock = win.agent_overlay.dock.grab()
            assert not pix_dock.isNull(), "AgentControlDock grab() failed"
            pix_dock.save(str(shots_dir / "agent_overlay_dock.png"))
            pix_tag = win.agent_overlay.cursor_tag.grab()
            assert not pix_tag.isNull(), "CursorActionTag grab() failed"
            pix_tag.save(str(shots_dir / "agent_cursor_tag.png"))
            win.agent_overlay.set_paused(True)
            app.processEvents()
            pix_paused = win.agent_overlay.dock.grab()
            assert not pix_paused.isNull(), "Paused AgentControlDock grab() failed"
            pix_paused.save(str(shots_dir / "agent_overlay_dock_paused.png"))
        win.agent_overlay.stop_session()
        app.processEvents()

        # Render & verify Light theme
        win.apply_theme("light", persist=False)
        win.switch_page(0)
        app.processEvents()
        pix_light = win.grab()
        assert not pix_light.isNull(), "Light grab() failed"
        if shots_dir is not None:
            pix_light.save(str(shots_dir / "light_gallery.png"))

        win.close()
        assert not paint_errors, "Unhandled exception during paint/render:\n" + "\n".join(paint_errors)

        lines.extend([
            "STATUS=OK",
            f"frozen={getattr(sys, 'frozen', False)}",
            f"icon={icon_file}",
            f"qt_imageformats={','.join(formats)}",
            f"numpy={numpy.__version__}, mss={mss.__version__}, PIL={PIL.__version__}",
            f"accounts_found={len(accounts)}",
            f"loaded_items={loaded_count}",
            "paint_dark=OK",
            "paint_light=OK",
            f"inline_gif_movie={gif_checked}",
            "agent_overlay=OK (capture_excluded=True)",
        ])
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 0
    except Exception:
        tb = traceback.format_exc()
        if paint_errors:
            tb += "\n--- Paint Errors ---\n" + "\n".join(paint_errors)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text("STATUS=FAILED\n" + tb, encoding="utf-8")
        return 1
    finally:
        sys.excepthook = old_hook
        _close_splash()


def main() -> int:
    multiprocessing.freeze_support()

    if len(sys.argv) >= 3 and sys.argv[1] == "--self-test":
        shots_dir = None
        if "--save-shots" in sys.argv:
            idx = sys.argv.index("--save-shots")
            if idx + 1 < len(sys.argv):
                shots_dir = Path(sys.argv[idx + 1])
        return _run_self_test(Path(sys.argv[2]), shots_dir=shots_dir)

    _install_crash_handler()
    ensure_dpi_aware()

    app = QApplication(sys.argv)
    app.setApplicationName("QQ 表情管家")
    theme_name = load_theme_name()
    app.setStyleSheet(build_stylesheet(get_tokens(theme_name)))

    icon_file = resource_path("assets/app_icon.ico")
    if icon_file.is_file():
        app.setWindowIcon(QIcon(str(icon_file)))

    window = MainWindow(auto_scan=True, theme_name=theme_name)
    if icon_file.is_file():
        window.setWindowIcon(QIcon(str(icon_file)))

    _close_splash()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
