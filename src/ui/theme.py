"""Dual theme token system (Obsidian Dark Pro + Win11 Fluent Mica Light)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ThemeTokens:
    """Design tokens controlling every surface, border, text, and semantic accent."""

    name: str
    is_dark: bool
    canvas_bg: str
    sidebar_bg: str
    panel_bg: str
    card_bg: str
    card_hover_bg: str
    card_selected_bg: str
    input_bg: str
    border_subtle: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_soft_bg: str
    accent_text: str
    danger: str
    danger_hover: str
    danger_soft_bg: str
    success: str
    success_soft_bg: str
    badge_gif: str
    badge_png: str
    badge_jpg: str
    badge_webp: str
    badge_other: str
    thumb_slot_bg: str


DARK_TOKENS = ThemeTokens(
    name="dark",
    is_dark=True,
    canvas_bg="#111215",
    sidebar_bg="#15171C",
    panel_bg="#191B21",
    card_bg="#20232B",
    card_hover_bg="#262A35",
    card_selected_bg="#2F1B20",
    input_bg="#13151A",
    border_subtle="#262A35",
    border_strong="#363C4C",
    text_primary="#F1F5F9",
    text_secondary="#A3AEC2",
    text_muted="#6B758A",
    accent="#F59E0B",
    accent_hover="#FBBF24",
    accent_soft_bg="#282217",
    accent_text="#111215",
    danger="#EF4444",
    danger_hover="#F87171",
    danger_soft_bg="#331B1F",
    success="#10B981",
    success_soft_bg="#142C25",
    badge_gif="#8B5CF6",
    badge_png="#10B981",
    badge_jpg="#3B82F6",
    badge_webp="#F59E0B",
    badge_other="#64748B",
    thumb_slot_bg="#14161B",
)

LIGHT_TOKENS = ThemeTokens(
    name="light",
    is_dark=False,
    canvas_bg="#F8FAFC",
    sidebar_bg="#F1F4F9",
    panel_bg="#FFFFFF",
    card_bg="#FFFFFF",
    card_hover_bg="#F1F5F9",
    card_selected_bg="#FEF2F2",
    input_bg="#FFFFFF",
    border_subtle="#E2E8F0",
    border_strong="#CBD5E1",
    text_primary="#0F172A",
    text_secondary="#475569",
    text_muted="#94A3B8",
    accent="#0067C0",
    accent_hover="#0078D4",
    accent_soft_bg="#E8F2FC",
    accent_text="#FFFFFF",
    danger="#DC2626",
    danger_hover="#EF4444",
    danger_soft_bg="#FEE2E2",
    success="#059669",
    success_soft_bg="#DCFCE7",
    badge_gif="#7C3AED",
    badge_png="#059669",
    badge_jpg="#0284C7",
    badge_webp="#D97706",
    badge_other="#64748B",
    thumb_slot_bg="#F1F5F9",
)


def get_tokens(name: str) -> ThemeTokens:
    """Return ThemeTokens by theme name ('dark' or 'light')."""
    return LIGHT_TOKENS if name == "light" else DARK_TOKENS


def _settings_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "QQEmojiCleaner"
    return base / "settings.json"


def load_theme_name() -> str:
    """Read persisted theme preference ('dark' or 'light'), defaulting to 'dark'."""
    p = _settings_path()
    if not p.is_file():
        return "dark"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        val = str(data.get("theme", "dark")).lower()
        return "light" if val == "light" else "dark"
    except Exception:
        return "dark"


def save_theme_name(name: str) -> None:
    """Persist theme preference cleanly."""
    p = _settings_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        data["theme"] = "light" if name == "light" else "dark"
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def load_guide_dismissed() -> bool:
    """Return True if the user dismissed the gallery onboarding guidance banner."""
    p = _settings_path()
    if not p.is_file():
        return False
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return bool(data.get("guide_dismissed", False))
    except Exception:
        return False


def save_guide_dismissed(dismissed: bool = True) -> None:
    """Persist gallery guidance banner dismissal."""
    p = _settings_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        data["guide_dismissed"] = bool(dismissed)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def build_stylesheet(t: ThemeTokens) -> str:
    """Compile complete application QSS stylesheet from ThemeTokens."""
    scroll_handle = "#363C4C" if t.is_dark else "#CBD5E1"
    scroll_hover = "#4B5368" if t.is_dark else "#94A3B8"
    return f"""
QMainWindow, QDialog {{
    background-color: {t.canvas_bg};
    color: {t.text_primary};
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}}

QWidget {{
    color: {t.text_primary};
}}

QFrame#Sidebar {{
    background-color: {t.sidebar_bg};
    border-right: 1px solid {t.border_subtle};
}}

QFrame#InspectorDock {{
    background-color: {t.panel_bg};
    border-left: 1px solid {t.border_subtle};
}}

QFrame#TopToolbar {{
    background-color: {t.canvas_bg};
    border-bottom: 1px solid {t.border_subtle};
}}

QFrame#Card, QGroupBox {{
    background-color: {t.card_bg};
    border: 1px solid {t.border_subtle};
    border-radius: 10px;
}}

QFrame#SubPanel {{
    background-color: {t.input_bg};
    border: 1px solid {t.border_subtle};
    border-radius: 10px;
}}

QFrame#FloatingDock {{
    background-color: {t.panel_bg};
    border: 1px solid {t.border_strong};
    border-radius: 22px;
}}

QGroupBox {{
    margin-top: 14px;
    padding: 14px 12px 12px 12px;
    font-weight: 600;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: {t.text_secondary};
}}

QPushButton {{
    background-color: {t.card_bg};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: {t.card_hover_bg};
    border-color: {t.accent};
}}

QPushButton:pressed {{
    background-color: {t.input_bg};
}}

QPushButton:disabled {{
    background-color: {t.sidebar_bg};
    color: {t.text_muted};
    border-color: {t.border_subtle};
}}

QPushButton#AccentBtn {{
    background-color: {t.accent};
    border-color: {t.accent};
    color: {t.accent_text};
    font-weight: 600;
}}

QPushButton#AccentBtn:hover {{
    background-color: {t.accent_hover};
    border-color: {t.accent_hover};
}}

QPushButton#DangerBtn {{
    background-color: {t.danger};
    border-color: {t.danger};
    color: #FFFFFF;
    font-weight: 600;
}}

QPushButton#DangerBtn:hover {{
    background-color: {t.danger_hover};
    border-color: {t.danger_hover};
}}

QPushButton#GhostBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {t.text_secondary};
    padding: 5px 10px;
}}

QPushButton#GhostBtn:hover {{
    background-color: {t.card_hover_bg};
    color: {t.text_primary};
}}

QPushButton#PillToggle {{
    background-color: {t.card_bg};
    border: 1px solid {t.border_subtle};
    border-radius: 14px;
    padding: 4px 12px;
    color: {t.text_secondary};
}}

QPushButton#PillToggle[checked_pill="true"] {{
    background-color: {t.danger_soft_bg};
    border-color: {t.danger};
    color: {t.danger};
    font-weight: 600;
}}

QPushButton#NavBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 9px 10px;
    text-align: left;
    font-size: 13px;
    color: {t.text_secondary};
}}

QPushButton#NavBtn:hover {{
    background-color: {t.card_hover_bg};
    color: {t.text_primary};
}}

QPushButton#NavBtn[active="true"] {{
    background-color: {t.accent_soft_bg};
    border-color: {t.accent};
    color: {t.text_primary};
    font-weight: 600;
}}

QPushButton#SegmentedBtn {{
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 4px 8px;
    min-width: 0px;
    color: {t.text_secondary};
    font-size: 12px;
}}

QPushButton#SegmentedBtn:hover {{
    color: {t.text_primary};
}}

QPushButton#SegmentedBtn[active="true"] {{
    background-color: {t.card_bg};
    color: {t.text_primary};
    font-weight: 600;
}}

QFrame#SegmentedBar {{
    background-color: {t.sidebar_bg};
    border: 1px solid {t.border_subtle};
    border-radius: 8px;
}}

QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    background-color: {t.input_bg};
    color: {t.text_primary};
    border: 1px solid {t.border_subtle};
    border-radius: 7px;
    padding: 5px 10px;
    min-height: 22px;
}}

QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: {t.border_strong};
}}

QComboBox:focus, QLineEdit:focus {{
    border-color: {t.accent};
}}

QComboBox QAbstractItemView {{
    background-color: {t.panel_bg};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    selection-background-color: {t.accent};
    selection-color: {t.accent_text};
}}

QListView, QListWidget, QScrollArea {{
    background-color: {t.canvas_bg};
    border: none;
}}

QPlainTextEdit, QTextEdit {{
    background-color: {t.input_bg};
    color: {t.text_primary};
    border: 1px solid {t.border_subtle};
    border-radius: 8px;
    padding: 8px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
}}

QProgressBar {{
    background-color: {("#2E3546" if t.is_dark else "#DCE3EE")};
    border: none;
    border-radius: 4px;
    text-align: center;
    height: 8px;
}}

QProgressBar::chunk {{
    background-color: {t.accent};
    border-radius: 4px;
}}

QSlider::groove:horizontal {{
    height: 4px;
    background: {t.border_strong};
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    background: {t.accent};
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background: {scroll_handle};
    min-height: 28px;
    border-radius: 4px;
}}

QScrollBar::handle:vertical:hover {{
    background: {scroll_hover};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QMenu {{
    background-color: {t.panel_bg};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-radius: 8px;
    padding: 4px;
}}

QMenu::item {{
    padding: 6px 14px;
    border-radius: 5px;
}}

QMenu::item:selected {{
    background-color: {t.accent_soft_bg};
    color: {t.text_primary};
}}
"""


DARK_STYLESHEET = build_stylesheet(DARK_TOKENS)
LIGHT_STYLESHEET = build_stylesheet(LIGHT_TOKENS)
