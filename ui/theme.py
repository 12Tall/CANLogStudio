"""Light/dark theme handling (Fusion style + palette + a small QSS)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

RESOURCES = Path(__file__).resolve().parent.parent / "resources"


def _dark_palette() -> QPalette:
    p = QPalette()
    base = QColor(30, 32, 36)
    window = QColor(38, 40, 45)
    text = QColor(225, 228, 232)
    disabled = QColor(120, 124, 130)
    accent = QColor(64, 132, 214)
    p.setColor(QPalette.Window, window)
    p.setColor(QPalette.WindowText, text)
    p.setColor(QPalette.Base, base)
    p.setColor(QPalette.AlternateBase, QColor(44, 47, 52))
    p.setColor(QPalette.ToolTipBase, window)
    p.setColor(QPalette.ToolTipText, text)
    p.setColor(QPalette.Text, text)
    p.setColor(QPalette.Button, QColor(48, 51, 57))
    p.setColor(QPalette.ButtonText, text)
    p.setColor(QPalette.BrightText, Qt.red)
    p.setColor(QPalette.Highlight, accent)
    p.setColor(QPalette.HighlightedText, Qt.white)
    p.setColor(QPalette.Link, accent.lighter(130))
    p.setColor(QPalette.PlaceholderText, disabled)
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        p.setColor(QPalette.Disabled, role, disabled)
    return p


def _light_palette() -> QPalette:
    p = QPalette()
    p.setColor(QPalette.Window, QColor(246, 247, 249))
    p.setColor(QPalette.WindowText, QColor(30, 32, 36))
    p.setColor(QPalette.Base, Qt.white)
    p.setColor(QPalette.AlternateBase, QColor(240, 242, 245))
    p.setColor(QPalette.Text, QColor(30, 32, 36))
    p.setColor(QPalette.Button, QColor(250, 250, 252))
    p.setColor(QPalette.ButtonText, QColor(30, 32, 36))
    p.setColor(QPalette.Highlight, QColor(37, 110, 200))
    p.setColor(QPalette.HighlightedText, Qt.white)
    p.setColor(QPalette.PlaceholderText, QColor(140, 144, 150))
    return p


def system_is_dark() -> bool:
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:  # Qt < 6.5
        return QApplication.palette().color(QPalette.Window).lightness() < 128


def apply_theme(app: QApplication, theme: str) -> str:
    """Apply ``system``/``light``/``dark``; returns the effective theme."""
    app.setStyle("Fusion")
    effective = theme if theme in ("light", "dark") else ("dark" if system_is_dark() else "light")
    app.setPalette(_dark_palette() if effective == "dark" else _light_palette())
    qss = ""
    try:
        qss = (RESOURCES / "style.qss").read_text(encoding="utf-8")
    except OSError:
        pass
    app.setStyleSheet(qss)
    app.setProperty("effectiveTheme", effective)
    return effective
