"""Tema AMOLED rojo de VectorIA (mismos tokens que Tidepool)."""
from __future__ import annotations

import sys
from pathlib import Path

from PyQt6.QtGui import QColor, QPalette

ASSETS_DIR = Path(__file__).resolve().parents[2] / "assets"
ASSETS = ASSETS_DIR.as_posix()

BG = "#000000"
SURFACE = "#0a0a0a"
SURFACE2 = "#121212"
SURFACE3 = "#1a1a1a"
BORDER = "#1f1f1f"
BORDER2 = "#2a2a2a"
TEXT = "#f2f2f2"
MUTED = "#8a8a8a"
DIM = "#555555"
ACCENT = "#ff1744"
ACCENT_HOVER = "#ff4569"
ACCENT_DARK = "#b2102f"
ACCENT_GLOW = "#40ff1744"
SELECTED_BG = "#1a0006"
AMBER = "#ffab00"

def _platform_fonts() -> tuple[str, str, str, str]:
    if sys.platform == "win32":
        return (
            "Segoe UI",
            "Cascadia Mono",
            '"Segoe UI", "Segoe UI Variable", sans-serif',
            '"Cascadia Mono", "Consolas", monospace',
        )
    if sys.platform == "darwin":
        return (
            "SF Pro Text",
            "Menlo",
            '".AppleSystemUIFont", "SF Pro Text", "Helvetica Neue", sans-serif',
            '"SF Mono", "Menlo", "Monaco", monospace',
        )
    return (
        "Noto Sans",
        "Noto Sans Mono",
        '"Noto Sans", "Inter", "Cantarell", "DejaVu Sans", sans-serif',
        '"Noto Sans Mono", "DejaVu Sans Mono", monospace',
    )


FONT_UI, FONT_MONO, FONT_UI_STACK, FONT_MONO_STACK = _platform_fonts()

AGENT_PALETTE = ["#ff1744", "#d50000", "#ff5252", "#ff6d00", "#c51162",
                 "#f50057", "#ff8a80", "#b71c1c", "#ffab00", "#9e9e9e"]

STATUS_COLORS = {
    "idle": DIM,
    "thinking": ACCENT,
    "tool": "#ff6d00",
    "waiting_approval": AMBER,
    "error": "#d50000",
    "done": "#ff8a80",
}

STATUS_NAMES = {
    "idle": "En espera",
    "thinking": "Pensando",
    "tool": "Usando herramienta",
    "waiting_approval": "Esperando aprobación",
    "error": "Error",
    "done": "Hecho",
}


def palette() -> QPalette:
    p = QPalette()
    c = QColor
    R = QPalette.ColorRole
    roles = [
        (R.Window, BG), (R.WindowText, TEXT), (R.Base, SURFACE), (R.AlternateBase, SURFACE2),
        (R.ToolTipBase, SURFACE2), (R.ToolTipText, TEXT), (R.Text, TEXT), (R.Button, SURFACE2),
        (R.ButtonText, TEXT), (R.BrightText, ACCENT), (R.Highlight, ACCENT),
        (R.HighlightedText, "#ffffff"), (R.Link, ACCENT), (R.LinkVisited, ACCENT_DARK),
        (R.PlaceholderText, DIM), (R.Mid, BORDER2), (R.Dark, SURFACE), (R.Light, SURFACE3),
        (R.Shadow, BG),
    ]
    if hasattr(R, "Accent"):
        roles.append((R.Accent, ACCENT))
    for role, col in roles:
        p.setColor(role, c(col))
    for role in (R.Text, R.WindowText, R.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, c(DIM))
    return p


QSS = f"""
* {{
    font-family: {FONT_UI_STACK};
    font-size: 10pt;
    color: {TEXT};
    outline: none;
}}
QWidget {{ background: transparent; }}
QMainWindow, QDialog, QMessageBox, QWidget#Root {{ background: {BG}; }}
QToolTip {{ background: {SURFACE2}; color: {TEXT}; border: 1px solid {ACCENT_DARK}; padding: 4px 8px; border-radius: 6px; }}

/* ---------- Barra lateral ---------- */
QFrame#Sidebar {{ background: {BG}; border-right: 1px solid {BORDER}; }}
QFrame#RightPanel {{ background: {BG}; border-left: 1px solid {BORDER}; }}
QLabel#Brand {{ font-size: 17pt; font-weight: 800; color: {ACCENT}; letter-spacing: 1px; }}
QLabel#BrandSub {{ color: {DIM}; font-size: 8pt; letter-spacing: 3px; }}
QLabel#Section {{ color: {DIM}; font-size: 8pt; font-weight: 700; letter-spacing: 2px; padding: 6px 4px 2px 4px; }}
QPushButton#NavButton {{
    text-align: left; padding: 8px 12px; border: none; border-radius: 10px;
    color: {MUTED}; font-size: 10pt; font-weight: 600; background: transparent;
}}
QPushButton#NavButton:hover {{ background: {SURFACE2}; color: {TEXT}; }}
QPushButton#NavButton:checked {{ background: {SELECTED_BG}; color: {ACCENT}; border-left: 3px solid {ACCENT}; }}
QLabel#MsgBody {{ background: transparent; }}

/* ---------- Barra superior ---------- */
QFrame#TopBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
QPushButton#Tab {{
    background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0;
    padding: 10px 16px; color: {MUTED}; font-weight: 700;
}}
QPushButton#Tab:hover {{ color: {TEXT}; }}
QPushButton#Tab:checked {{ color: {ACCENT}; border-bottom: 2px solid {ACCENT}; }}
QLabel#Cost {{ color: {MUTED}; font-family: {FONT_MONO_STACK}; padding: 0 8px; }}

/* ---------- Texto ---------- */
QLabel#H1 {{ font-size: 18pt; font-weight: 800; }}
QLabel#H2 {{ font-size: 13pt; font-weight: 700; }}
QLabel#H3 {{ font-size: 11pt; font-weight: 700; }}
QLabel#Muted {{ color: {MUTED}; }}
QLabel#Dim {{ color: {DIM}; font-size: 9pt; }}
QLabel#Accent {{ color: {ACCENT}; font-weight: 700; }}
QLabel#Badge {{ background: {ACCENT}; color: white; border-radius: 9px; padding: 1px 7px; font-size: 8pt; font-weight: 800; }}
QLabel#BadgeOff {{ background: {SURFACE3}; color: {DIM}; border-radius: 9px; padding: 1px 7px; font-size: 8pt; font-weight: 800; }}

/* ---------- Tarjetas ---------- */
QFrame#Card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 14px; }}
QFrame#Card:hover {{ border: 1px solid {BORDER2}; }}
QFrame#AccentCard {{ background: #0d0003; border: 1px solid {ACCENT_DARK}; border-radius: 14px; }}
QFrame#Separator {{ background: {BORDER}; max-height: 1px; min-height: 1px; }}
QFrame#Bubble {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame#BubbleUser {{ background: {SELECTED_BG}; border: 1px solid {ACCENT_DARK}; border-radius: 12px; }}
QFrame#BubbleSystem {{ background: transparent; border: 1px dashed {BORDER2}; border-radius: 12px; }}

/* ---------- Botones ---------- */
QPushButton {{
    background: {SURFACE2}; border: 1px solid {BORDER2}; border-radius: 9px;
    padding: 7px 14px; font-weight: 600;
}}
QPushButton:hover {{ border-color: {ACCENT}; color: #ffffff; }}
QPushButton:pressed {{ background: {SURFACE3}; }}
QPushButton:disabled {{ color: {DIM}; border-color: {BORDER}; }}
QPushButton#Primary {{ background: {ACCENT}; border: 1px solid {ACCENT}; color: #ffffff; }}
QPushButton#Primary:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton#Primary:pressed {{ background: {ACCENT_DARK}; }}
QPushButton#Primary:disabled {{ background: {ACCENT_DARK}; border-color: {ACCENT_DARK}; color: {MUTED}; }}
QPushButton#Ghost {{ background: transparent; border: 1px solid transparent; color: {MUTED}; }}
QPushButton#Ghost:hover {{ color: {ACCENT}; border-color: {BORDER2}; }}
QPushButton#Danger {{ background: transparent; border: 1px solid {ACCENT_DARK}; color: {ACCENT}; }}
QPushButton#Danger:hover {{ background: {ACCENT_DARK}; color: #ffffff; }}
QPushButton#Danger:disabled {{ border-color: {BORDER}; color: {DIM}; }}
QToolButton {{ background: transparent; border: none; border-radius: 6px; padding: 4px; color: {MUTED}; }}
QToolButton:hover {{ background: {SURFACE2}; color: {ACCENT}; }}

/* ---------- Entradas ---------- */
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {SURFACE}; border: 1px solid {BORDER2}; border-radius: 8px; padding: 6px 9px;
    selection-background-color: {ACCENT}; selection-color: white;
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus {{ border: 1px solid {ACCENT}; }}
QPlainTextEdit#Composer {{ border-radius: 12px; padding: 8px 12px; font-size: 10.5pt; background: {SURFACE}; }}
QPlainTextEdit#Code, QTextBrowser#Code {{ font-family: {FONT_MONO_STACK}; font-size: 9.5pt; background: {SURFACE}; }}
QTextBrowser {{ background: transparent; border: none; selection-background-color: {ACCENT}; }}
QLineEdit#Search {{ border-radius: 14px; padding: 8px 14px; font-size: 11pt; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {SURFACE2}; border: 1px solid {BORDER2}; selection-background-color: {ACCENT}; padding: 4px; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 2px solid {DIM}; background: transparent; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

/* ---------- Listas y árboles ---------- */
QTreeView, QListWidget, QListView, QTableWidget, QTableView {{
    background: {BG}; border: none; alternate-background-color: {SURFACE};
    selection-background-color: {SELECTED_BG}; selection-color: {TEXT};
}}
QTreeView::item, QListWidget::item, QListView::item {{ padding: 4px 2px; }}
QTreeView::item:hover, QListWidget::item:hover, QListView::item:hover {{ background: {SURFACE2}; }}
QTreeView::item:selected, QListWidget::item:selected, QListView::item:selected {{ background: {SELECTED_BG}; color: {ACCENT}; }}
QTreeView::branch {{ background: transparent; }}
QTreeView::branch:has-children:closed {{ image: url({ASSETS}/branch-closed.svg); }}
QTreeView::branch:has-children:open {{ image: url({ASSETS}/branch-open.svg); }}
QHeaderView::section {{ background: {BG}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER}; padding: 6px; font-weight: 700; }}
QTableView {{ gridline-color: {BORDER}; }}
QTableCornerButton::section {{ background: {BG}; border: none; }}

/* ---------- Barras de desplazamiento ---------- */
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER2}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {ACCENT_DARK}; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {BORDER2}; border-radius: 4px; min-width: 30px; }}
QScrollBar::handle:horizontal:hover {{ background: {ACCENT_DARK}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ---------- Varios ---------- */
QMenu {{ background: {SURFACE2}; border: 1px solid {BORDER2}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 6px 22px 6px 14px; border-radius: 6px; }}
QMenu::item:selected {{ background: {ACCENT}; color: white; }}
QMenu::separator {{ height: 1px; background: {BORDER2}; margin: 4px 8px; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 8px 16px; border-bottom: 2px solid transparent; font-weight: 600; }}
QTabBar::tab:selected {{ color: {ACCENT}; border-bottom: 2px solid {ACCENT}; }}
QSplitter::handle {{ background: {BORDER}; }}
QProgressBar {{ background: {SURFACE3}; border: none; border-radius: 4px; max-height: 8px; min-height: 8px; color: transparent; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
"""

# Capa de cristal sobre el fondo al 72 %; los diálogos y menús siguen legibles.
QSS += """
QMainWindow, QWidget#Root { background: transparent; }
QFrame#Sidebar, QFrame#RightPanel, QFrame#TopBar { background: transparent; }
QFrame#Card, QFrame#ProjectCard, QFrame#Bubble { background: rgba(255,255,255,10); }
QTreeWidget, QListWidget, QTreeView, QListView, QTableView { background: transparent; alternate-background-color: rgba(255,255,255,10); }
QHeaderView, QHeaderView::section, QTableCornerButton::section { background: transparent; }
"""
