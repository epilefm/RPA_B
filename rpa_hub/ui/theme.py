"""Tokens de design + folha de estilo QSS (tema escuro, estilo dashboard web moderno)."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication


class T:
    BG = "#0b0f17"
    SIDEBAR = "#080b12"
    SURFACE = "#111723"
    RAISED = "#172031"
    HOVER = "#1d283c"
    BORDER = "#232e42"
    BORDER_STRONG = "#2f3d57"
    TEXT = "#e7ecf4"
    TEXT_2 = "#a3afc2"
    MUTED = "#8592a8"     # contraste ≥ 4,5:1 sobre o fundo (WCAG AA para texto pequeno)
    ACCENT = "#4f8cff"
    ACCENT_HOVER = "#6a9fff"
    ACCENT_SOFT = "#16264a"
    VIOLET = "#8b5cf6"
    SUCCESS = "#22c55e"
    SUCCESS_SOFT = "#0f2a1c"
    WARNING = "#f59e0b"
    WARNING_SOFT = "#2e220b"
    DANGER = "#ef4444"
    DANGER_SOFT = "#321416"
    INFO = "#38bdf8"
    INFO_SOFT = "#0d2533"
    MONO = "Cascadia Mono, Consolas, monospace"
    RADIUS = 10


STATE_COLORS = {
    "idle": (T.TEXT_2, T.RAISED),
    "running": (T.INFO, T.INFO_SOFT),
    "success": (T.SUCCESS, T.SUCCESS_SOFT),
    "warning": (T.WARNING, T.WARNING_SOFT),
    "error": (T.DANGER, T.DANGER_SOFT),
    "stopped": (T.WARNING, T.WARNING_SOFT),
    "disabled": (T.MUTED, T.RAISED),
    "queued": ("#c4b5fd", "#221a3d"),
    "waiting": (T.WARNING, T.WARNING_SOFT),
    "cancelled": (T.MUTED, T.RAISED),
}

LOG_COLORS = {"info": T.TEXT_2, "success": T.SUCCESS, "warn": T.WARNING, "error": T.DANGER,
              "debug": T.MUTED}


QSS = f"""
* {{ outline: none; }}
QWidget {{ background: transparent; color: {T.TEXT}; font-size: 10pt; }}
QMainWindow, QDialog, #Root {{ background: {T.BG}; }}
QToolTip {{ background: {T.RAISED}; color: {T.TEXT}; border: 1px solid {T.BORDER_STRONG};
            padding: 6px 8px; border-radius: 6px; }}

/* ---------- sidebar */
#Sidebar {{ background: {T.SIDEBAR}; border-right: 1px solid {T.BORDER}; }}
#Brand {{ font-size: 15pt; font-weight: 700; }}
#BrandSub {{ color: {T.MUTED}; font-size: 8.5pt; }}
#NavButton {{ text-align: left; padding: 10px 14px; border-radius: 8px; color: {T.TEXT_2};
              font-weight: 500; border: none; }}
#NavButton:hover {{ background: {T.SURFACE}; color: {T.TEXT}; }}
#NavButton:checked {{ background: {T.ACCENT_SOFT}; color: {T.TEXT}; }}
#SideStatus {{ background: {T.SURFACE}; border: 1px solid {T.BORDER}; border-radius: 10px; }}
#SideStatusText {{ color: {T.TEXT_2}; font-size: 9pt; }}

/* ---------- tipografia */
#H1 {{ font-size: 19pt; font-weight: 700; }}
#H2 {{ font-size: 12.5pt; font-weight: 650; }}
#H3 {{ font-size: 10.5pt; font-weight: 600; }}
#Muted {{ color: {T.MUTED}; }}
#Secondary {{ color: {T.TEXT_2}; }}
#Small {{ color: {T.MUTED}; font-size: 8.5pt; }}
#Mono {{ font-family: {T.MONO}; font-size: 9pt; color: {T.TEXT_2}; }}
#KpiValue {{ font-size: 22pt; font-weight: 700; }}
#KpiLabel {{ color: {T.TEXT_2}; font-size: 9pt; font-weight: 500; }}

/* ---------- cards */
#Card, #RobotCard, #KpiCard, #OptionCard {{ background: {T.SURFACE}; border: 1px solid {T.BORDER};
          border-radius: {T.RADIUS + 2}px; }}
#RobotCard:hover, #OptionCard:hover {{ border-color: {T.BORDER_STRONG}; background: #131b29; }}
#OptionCard[selected="true"] {{ border: 1px solid {T.ACCENT}; background: {T.ACCENT_SOFT}; }}
#RobotCard[state="running"] {{ border-color: #1f5f80; }}
#RobotCard[state="error"] {{ border-color: #5c2226; }}
#Banner {{ background: {T.WARNING_SOFT}; border: 1px solid #5a4210; border-radius: 10px; }}
#Banner QLabel {{ color: #fcd38a; }}
#InfoBox {{ background: {T.INFO_SOFT}; border: 1px solid #164863; border-radius: 10px; }}
#InfoBox QLabel {{ color: #b8e4fb; }}

/* ---------- badges e chips */
#Badge {{ border-radius: 9px; padding: 2px 9px; font-size: 8.5pt; font-weight: 600; }}
#Chip {{ background: {T.RAISED}; color: {T.TEXT_2}; border: 1px solid {T.BORDER};
         border-radius: 9px; padding: 2px 8px; font-size: 8.5pt; }}
#ChipAccent {{ background: {T.ACCENT_SOFT}; color: #9cc0ff; border: 1px solid #24407a;
               border-radius: 9px; padding: 2px 8px; font-size: 8.5pt; font-weight: 600; }}

/* ---------- botões */
QPushButton {{ background: {T.RAISED}; border: 1px solid {T.BORDER_STRONG}; border-radius: 8px;
               padding: 7px 14px; color: {T.TEXT}; font-weight: 500; }}
QPushButton:hover {{ background: {T.HOVER}; }}
QPushButton:pressed {{ background: {T.BORDER}; }}
QPushButton:disabled {{ color: {T.MUTED}; background: {T.SURFACE}; border-color: {T.BORDER}; }}
QPushButton#Primary {{ background: {T.ACCENT}; border: 1px solid {T.ACCENT}; color: white;
                       font-weight: 600; }}
QPushButton#Primary:hover {{ background: {T.ACCENT_HOVER}; }}
QPushButton#Primary:disabled {{ background: #2a3b5e; border-color: #2a3b5e; color: #8ea2c6; }}
QPushButton#Danger {{ background: transparent; border: 1px solid #5c2226; color: #fca5a5; }}
QPushButton#Danger:hover {{ background: {T.DANGER_SOFT}; }}
QPushButton#Ghost, QToolButton#Ghost {{ background: transparent; border: none; color: {T.TEXT_2};
                     padding: 6px; border-radius: 7px; }}
QPushButton#Ghost:hover, QToolButton#Ghost:hover {{ background: {T.RAISED}; color: {T.TEXT}; }}
QToolButton#Ghost::menu-indicator {{ image: none; }}
QPushButton#Segment {{ border-radius: 0; padding: 6px 14px; border: 1px solid {T.BORDER_STRONG}; }}
QPushButton#Segment:checked {{ background: {T.ACCENT_SOFT}; color: white; border-color: #2c4d8f; }}
QPushButton#SegmentLeft {{ border-top-right-radius: 0; border-bottom-right-radius: 0; }}

/* ---------- entradas */
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextEdit, QTimeEdit {{
    background: {T.BG}; border: 1px solid {T.BORDER_STRONG}; border-radius: 8px;
    padding: 6px 9px; selection-background-color: {T.ACCENT}; color: {T.TEXT}; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTimeEdit:focus {{
    border: 1px solid {T.ACCENT}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: {T.MUTED}; background: {T.SURFACE}; }}
QLineEdit#Search {{ padding-left: 30px; border-radius: 9px; background: {T.SURFACE}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {T.RAISED}; border: 1px solid {T.BORDER_STRONG};
    selection-background-color: {T.ACCENT_SOFT}; padding: 4px; outline: none; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 16px; border: none; }}
QCheckBox, QRadioButton {{ spacing: 8px; color: {T.TEXT}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid {T.BORDER_STRONG}; background: {T.BG}; }}
QRadioButton::indicator {{ border-radius: 9px; }}
QCheckBox::indicator:checked {{ background: {T.ACCENT}; border-color: {T.ACCENT};
    image: url(:/check.svg); }}
QRadioButton::indicator:checked {{ border: 1px solid {T.ACCENT};
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
        stop:0 #ffffff, stop:0.32 #ffffff, stop:0.42 {T.ACCENT}, stop:1 {T.ACCENT}); }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {T.MUTED}; }}

/* ---------- tabelas */
QTableView, QTableWidget, QListWidget {{ background: {T.SURFACE}; border: 1px solid {T.BORDER};
    border-radius: 10px; gridline-color: {T.BORDER}; selection-background-color: {T.ACCENT_SOFT};
    selection-color: {T.TEXT}; alternate-background-color: #0f1520; }}
QTableView::item, QTableWidget::item {{ padding: 4px 6px; border: none; }}
QHeaderView::section {{ background: {T.RAISED}; color: {T.TEXT_2}; border: none;
    border-bottom: 1px solid {T.BORDER}; padding: 7px 8px; font-weight: 600; font-size: 9pt; }}
QTableCornerButton::section {{ background: {T.RAISED}; border: none; }}
QListWidget::item {{ padding: 8px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {T.ACCENT_SOFT}; }}

/* ---------- abas */
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {T.TEXT_2}; padding: 9px 16px; margin-right: 4px;
    border-bottom: 2px solid transparent; font-weight: 500; }}
QTabBar::tab:hover {{ color: {T.TEXT}; }}
QTabBar::tab:selected {{ color: {T.TEXT}; border-bottom: 2px solid {T.ACCENT}; }}

/* ---------- scroll */
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {T.BORDER_STRONG}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #3d4e6d; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {T.BORDER_STRONG}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

/* ---------- foco do teclado (Tab) — visível para quem navega sem mouse */
QPushButton:focus, QToolButton:focus {{ border: 2px solid {T.ACCENT_HOVER}; }}
QPushButton#Primary:focus {{ border: 2px solid #ffffff; }}
QPushButton#NavButton:focus {{ border: 2px solid {T.ACCENT_HOVER}; }}
QCheckBox:focus, QRadioButton:focus {{ color: #ffffff; }}
QCheckBox::indicator:focus, QRadioButton::indicator:focus {{ border: 2px solid {T.ACCENT_HOVER}; }}
QTableView:focus, QTableWidget:focus, QListWidget:focus, QPlainTextEdit:focus {{ border: 1px solid {T.ACCENT}; }}

QProgressBar {{ background: {T.RAISED}; border: none; border-radius: 2px; max-height: 3px; }}
QProgressBar::chunk {{ background: {T.INFO}; border-radius: 2px; }}
QMenu {{ background: {T.RAISED}; border: 1px solid {T.BORDER_STRONG}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 7px 18px 7px 12px; border-radius: 5px; }}
QMenu::item:selected {{ background: {T.HOVER}; }}
QMenu::separator {{ height: 1px; background: {T.BORDER}; margin: 4px 6px; }}
QSplitter::handle {{ background: {T.BORDER}; }}
QGroupBox {{ border: 1px solid {T.BORDER}; border-radius: 10px; margin-top: 14px; padding: 14px 12px 12px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {T.TEXT_2}; font-weight: 600; }}
"""


def apply(app: QApplication) -> None:
    app.setStyle("Fusion")
    font = QFont("Segoe UI Variable Text")
    if not font.exactMatch():
        font = QFont("Segoe UI")
    font.setPointSizeF(10)
    app.setFont(font)
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(T.BG))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(T.TEXT))
    pal.setColor(QPalette.ColorRole.Base, QColor(T.SURFACE))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#0f1520"))
    pal.setColor(QPalette.ColorRole.Text, QColor(T.TEXT))
    pal.setColor(QPalette.ColorRole.Button, QColor(T.RAISED))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(T.TEXT))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(T.ACCENT))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(T.MUTED))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(T.RAISED))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(T.TEXT))
    app.setPalette(pal)
    from . import icons
    icons.register_check_resource()
    app.setStyleSheet(QSS.replace("url(:/check.svg)", f"url({icons.check_path()})"))
