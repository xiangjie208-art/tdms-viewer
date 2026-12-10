"""Application look and feel: palette, style sheet and small motion helpers.

Design notes
------------
The chrome is a quiet, cool-neutral "lab paper" so that the plots stay the
loudest element on screen. Controls are monochrome (graphite ink); a single
amber signal colour -- the same family as the overview selection region --
marks what is active: the current tab, keyboard focus, progress and selection.
Motion is reserved for responses to user actions (switching tabs, opening
dialogs, confirming a save).
"""
from __future__ import annotations

from pathlib import Path
import html
import math
import tempfile

from PySide6.QtCore import (
    QEasingCurve, QEvent, QObject, QParallelAnimationGroup, QPoint, QPointF,
    QPropertyAnimation, QRectF, Qt, QTimer, QVariantAnimation,
)
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel, QTabBar, QTabWidget, QWidget

from . import __version__

# ---------------------------------------------------------------- tokens
# TFA-inspired scientific palette: cool neutral lab-paper plane, white instrument
# panels, single deep-teal accent (#0F6B66 light / #5CC6B8 dark), amber reserved
# for signal selections and status notices.
LIGHT_TOKENS = {
    "paper": "#F3F4F2",
    "surface": "#FFFFFF",
    "surface_2": "#F7F8F6",
    "alt_base": "#F9FAF8",
    "line": "#E4E6E3",
    "line_strong": "#D2D6D2",
    "ink": "#17201E",
    "ink_2": "#5A6561",
    "muted": "#6E7975",
    "disabled": "#A5AEAA",
    "accent": "#0F6B66",
    "accent_soft": "#E5F0EE",
    "accent_ink": "#0F6B66",
    "highlight": "#CBE6E2",
    "hover": "#F7F8F6",
    "hover_border": "#B7BFBC",
    "pressed": "#ECEEEB",
    "ghost_hover": "#E8EAE7",
    "ghost_pressed": "#DDE0DC",
    "primary_bg": "#0F6B66",
    "primary_fg": "#FFFFFF",
    "primary_hover": "#0C5A56",
    "primary_pressed": "#094845",
    "primary_disabled_bg": "#C8D1CE",
    "primary_disabled_fg": "#F7F8F6",
    "disabled_bg": "#F4F5F3",
    "disabled_border": "#E4E6E3",
    "list_hover": "#F5F7F5",
    "list_selected": "#E5F0EE",
    "gridline": "#ECEEEB",
    "scroll_handle": "#CCD1CE",
    "scroll_hover": "#AAB3AE",
    "progress_bg": "#E4E6E3",
    "chip_bg": "#F7F8F6",
    "check_fg": "#FFFFFF",
    "toast_bg": "rgba(23, 32, 30, 240)",
    "toast_fg": "#F3F4F2",
}

DARK_TOKENS = {
    "paper": "#111514",
    "surface": "#171C1B",
    "surface_2": "#1C2221",
    "alt_base": "#1A201F",
    "line": "#29302E",
    "line_strong": "#37403D",
    "ink": "#E7ECEA",
    "ink_2": "#A2ADA9",
    "muted": "#7D8985",
    "disabled": "#56615D",
    "accent": "#5CC6B8",
    "accent_soft": "#17302D",
    "accent_ink": "#7DD8CC",
    "highlight": "#1F423D",
    "hover": "#1E2523",
    "hover_border": "#485450",
    "pressed": "#252E2C",
    "ghost_hover": "#1D2422",
    "ghost_pressed": "#262F2D",
    "primary_bg": "#5CC6B8",
    "primary_fg": "#0C1615",
    "primary_hover": "#72D1C4",
    "primary_pressed": "#47B3A5",
    "primary_disabled_bg": "#2D3634",
    "primary_disabled_fg": "#6E7A76",
    "disabled_bg": "#141918",
    "disabled_border": "#242B29",
    "list_hover": "#1D2422",
    "list_selected": "#17302D",
    "gridline": "#232A28",
    "scroll_handle": "#37403D",
    "scroll_hover": "#4B5753",
    "progress_bg": "#232A28",
    "chip_bg": "#1C2221",
    "check_fg": "#0C1615",
    "toast_bg": "rgba(28, 34, 33, 244)",
    "toast_fg": "#E7ECEA",
}

PAPER = LIGHT_TOKENS["paper"]
SURFACE = LIGHT_TOKENS["surface"]
SURFACE_2 = LIGHT_TOKENS["surface_2"]
LINE = LIGHT_TOKENS["line"]
LINE_STRONG = LIGHT_TOKENS["line_strong"]
INK = LIGHT_TOKENS["ink"]
INK_2 = LIGHT_TOKENS["ink_2"]
MUTED = LIGHT_TOKENS["muted"]
DISABLED = LIGHT_TOKENS["disabled"]
ACCENT = LIGHT_TOKENS["accent"]
ACCENT_SOFT = LIGHT_TOKENS["accent_soft"]
ACCENT_INK = LIGHT_TOKENS["accent_ink"]

_current_ui_mode = "light"


def theme_tokens(mode: str | None = None) -> dict[str, str]:
    target = mode or _current_ui_mode
    return DARK_TOKENS if target == "dark" else LIGHT_TOKENS


def current_ui_mode() -> str:
    return _current_ui_mode

UI_FONT_FAMILIES = ["Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC"]


def _motion_enabled():
    return QGuiApplication.platformName() not in ("offscreen", "minimal")


# ---------------------------------------------------------------- icons
def _icon_dir():
    folder = Path(tempfile.gettempdir()) / f"tdms-viewer-ui-{__version__}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _draw_icon(path, kind, color, scale):
    size = 16 * scale
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), 1.9 * scale)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap); pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    shape = QPainterPath()
    s = scale
    if kind == "down":
        shape.moveTo(4 * s, 6 * s); shape.lineTo(8 * s, 10 * s); shape.lineTo(12 * s, 6 * s)
    elif kind == "up":
        shape.moveTo(4 * s, 10 * s); shape.lineTo(8 * s, 6 * s); shape.lineTo(12 * s, 10 * s)
    else:  # check mark
        shape.moveTo(3.5 * s, 8.4 * s); shape.lineTo(6.6 * s, 11.4 * s); shape.lineTo(12.5 * s, 4.8 * s)
    painter.drawPath(shape)
    painter.end()
    pixmap.save(str(path), "PNG")


def ensure_icons(mode: str = "light"):
    """Render the few vector glyphs the style sheet needs (1x and @2x)."""
    t = theme_tokens(mode)
    folder = _icon_dir() / ("dark" if mode == "dark" else "light")
    folder.mkdir(parents=True, exist_ok=True)
    specs = {
        "down": ("down", t["ink_2"]), "down-disabled": ("down", t["disabled"]),
        "up": ("up", t["ink_2"]), "up-disabled": ("up", t["disabled"]),
        "check": ("check", t["check_fg"]),
    }
    paths = {}
    for name, (kind, color) in specs.items():
        base = folder / f"{name}.png"
        retina = folder / f"{name}@2x.png"
        try:
            if not base.is_file(): _draw_icon(base, kind, color, 1)
            if not retina.is_file(): _draw_icon(retina, kind, color, 2)
        except OSError:
            pass
        paths[name] = base.as_posix()
    return paths


# ---------------------------------------------------------------- palette and QSS
def build_palette(mode: str = "light"):
    t = theme_tokens(mode)
    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: t["paper"], QPalette.ColorRole.WindowText: t["ink"],
        QPalette.ColorRole.Base: t["surface"], QPalette.ColorRole.AlternateBase: t["alt_base"],
        QPalette.ColorRole.Text: t["ink"], QPalette.ColorRole.Button: t["surface"],
        QPalette.ColorRole.ButtonText: t["ink"], QPalette.ColorRole.BrightText: "#FFFFFF",
        QPalette.ColorRole.Highlight: t["highlight"], QPalette.ColorRole.HighlightedText: t["ink"],
        QPalette.ColorRole.ToolTipBase: t["ink"], QPalette.ColorRole.ToolTipText: t["paper"],
        QPalette.ColorRole.PlaceholderText: t["muted"], QPalette.ColorRole.Link: t["accent"],
        QPalette.ColorRole.Light: t["surface"], QPalette.ColorRole.Midlight: t["line"],
        QPalette.ColorRole.Mid: t["line_strong"], QPalette.ColorRole.Dark: t["line_strong"],
        QPalette.ColorRole.Shadow: t["line"],
    }
    for role, color in roles.items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(t["disabled"]))
    return palette


def build_stylesheet(icons, mode: str = "light"):
    t = theme_tokens(mode)
    return f"""
QMainWindow, QDialog {{ background: {t['paper']}; }}
QWidget {{ color: {t['ink']}; }}
QToolTip {{ background: {t['surface_2']}; color: {t['ink']}; border: 1px solid {t['line_strong']}; padding: 5px 8px; }}

/* ---- cards & flat TFA-style hairline groups ---- */
QFrame#Panel {{ background: {t['surface']}; border: 1px solid {t['line']}; border-radius: 12px; }}
QFrame#SidebarCard {{ background: {t['surface']}; border: 1px solid {t['line']}; border-radius: 12px; }}
QFrame#WelcomeCard {{ background: {t['surface']}; border: 1px solid {t['line']}; border-radius: 14px; }}
QFrame#SignalStrip {{ background: transparent; border: none; }}
QLabel#StripKey {{ color: {t['muted']}; font-size: 8pt; }}
QLabel#StripValue {{ color: {t['ink']}; font-size: 9pt; font-weight: 600; }}
QLabel#WelcomeTitle {{ color: {t['ink']}; font-size: 20pt; font-weight: 700; }}
QLabel#WelcomeSubtitle {{ color: {t['ink_2']}; font-size: 9.5pt; }}
QGroupBox {{
    background: transparent; border: none; border-bottom: 1px solid {t['line']};
    border-radius: 0px; margin-top: 18px; padding: 6px 2px 10px 2px; font-weight: 600;
}}
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 2px; top: 2px; padding: 0; color: {t['muted']}; font-size: 8.5pt; }}
QGroupBox QWidget {{ font-weight: 400; }}
QGroupBox QLabel {{ color: {t['ink_2']}; }}

/* ---- segmented control (TFA-style sunken track) ---- */
QFrame#SegmentedTrack {{
    background: {t['surface_2']}; border: 1px solid {t['line']}; border-radius: 8px;
}}
QPushButton#SegmentBtn {{
    background: transparent; color: {t['muted']}; border: 1px solid transparent;
    border-radius: 6px; padding: 3px 6px; min-height: 20px; font-size: 8.5pt; font-weight: 500;
}}
QPushButton#SegmentBtn:hover {{ color: {t['ink']}; }}
QPushButton#SegmentBtn:checked {{
    background: {t['surface']}; color: {t['ink']}; border: 1px solid {t['line_strong']}; font-weight: 600;
}}

/* ---- tabs ---- */
QTabWidget::pane {{ border: none; background: transparent; top: 0px; }}
QTabWidget::tab-bar {{ left: 2px; }}
QTabBar {{ background: transparent; qproperty-drawBase: 0; }}
QTabBar::tab {{
    background: transparent; color: {t['muted']}; border: none;
    padding: 8px 14px 10px 14px; margin-right: 2px;
}}
QTabBar::tab:hover {{ color: {t['ink_2']}; }}
QTabBar::tab:selected {{ color: {t['ink']}; }}
QScrollArea {{ background: transparent; border: none; }}

/* ---- buttons ---- */
QPushButton {{
    background: {t['surface']}; color: {t['ink']}; border: 1px solid {t['line_strong']};
    border-radius: 7px; padding: 5px 12px; min-height: 18px;
}}
QPushButton:hover {{ background: {t['hover']}; border-color: {t['hover_border']}; }}
QPushButton:pressed {{ background: {t['pressed']}; }}
QPushButton:focus {{ border-color: {t['accent']}; }}
QPushButton:checked {{ background: {t['accent_soft']}; border-color: {t['accent']}; color: {t['accent_ink']}; }}
QPushButton:disabled {{ color: {t['disabled']}; background: {t['disabled_bg']}; border-color: {t['disabled_border']}; }}
QPushButton[variant="primary"] {{
    background: {t['primary_bg']}; color: {t['primary_fg']}; border: 1px solid {t['primary_bg']}; font-weight: 600;
}}
QPushButton[variant="primary"]:hover {{ background: {t['primary_hover']}; border-color: {t['primary_hover']}; }}
QPushButton[variant="primary"]:pressed {{ background: {t['primary_pressed']}; }}
QPushButton[variant="primary"]:disabled {{ background: {t['primary_disabled_bg']}; border-color: {t['primary_disabled_bg']}; color: {t['primary_disabled_fg']}; }}
QPushButton[variant="ghost"] {{ background: transparent; border: 1px solid transparent; color: {t['ink_2']}; }}
QPushButton[variant="ghost"]:hover {{ background: {t['ghost_hover']}; color: {t['ink']}; }}
QPushButton[variant="ghost"]:pressed {{ background: {t['ghost_pressed']}; }}
QPushButton#Swatch {{ border-radius: 6px; padding: 5px 8px; border: 1px solid rgba(128, 128, 128, 80); }}
QToolButton#ModeButton {{ border: 1px solid transparent; border-radius: 6px; padding: 3px; background: transparent; }}
QToolButton#ModeButton:hover {{ background: {t['pressed']}; }}
QToolButton#ModeButton:checked {{ background: {t['accent_soft']}; border-color: {t['accent']}; }}

/* ---- inputs ---- */
QLineEdit, QAbstractSpinBox, QComboBox {{
    background: {t['surface']}; color: {t['ink']}; border: 1px solid {t['line_strong']}; border-radius: 6px;
    padding: 3px 8px; min-height: 20px;
    selection-background-color: {t['highlight']}; selection-color: {t['ink']};
}}
QLineEdit:hover, QAbstractSpinBox:hover, QComboBox:hover {{ border-color: {t['hover_border']}; }}
QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus, QComboBox:on {{ border-color: {t['accent']}; }}
QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled {{ background: {t['disabled_bg']}; color: {t['disabled']}; border-color: {t['disabled_border']}; }}
QLineEdit[readOnly="true"] {{ background: {t['surface_2']}; color: {t['ink_2']}; }}
QComboBox {{ padding-right: 26px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 24px; border: none; }}
QComboBox::down-arrow {{ image: url("{icons['down']}"); width: 12px; height: 12px; }}
QComboBox::down-arrow:disabled {{ image: url("{icons['down-disabled']}"); }}
QComboBox QAbstractItemView {{
    background: {t['surface']}; color: {t['ink']}; border: 1px solid {t['line']}; padding: 4px; outline: 0;
    selection-background-color: {t['accent_soft']}; selection-color: {t['ink']};
}}
QAbstractSpinBox {{ padding-right: 22px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
    subcontrol-origin: border; width: 18px; border: none; border-left: 1px solid {t['line']}; background: transparent;
}}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 6px; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 6px; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {t['hover']}; }}
QAbstractSpinBox::up-arrow {{ image: url("{icons['up']}"); width: 10px; height: 10px; }}
QAbstractSpinBox::down-arrow {{ image: url("{icons['down']}"); width: 10px; height: 10px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{ image: url("{icons['up-disabled']}"); }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{ image: url("{icons['down-disabled']}"); }}

QCheckBox, QRadioButton {{ spacing: 7px; color: {t['ink']}; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {t['disabled']}; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid {t['hover_border']}; border-radius: 4px; background: {t['surface']}; }}
QCheckBox::indicator:hover {{ border-color: {t['muted']}; }}
QCheckBox::indicator:checked {{ background: {t['primary_bg']}; border-color: {t['primary_bg']}; image: url("{icons['check']}"); }}
QCheckBox::indicator:disabled {{ background: {t['disabled_bg']}; border-color: {t['disabled_border']}; }}
QCheckBox::indicator:checked:disabled {{ background: {t['primary_disabled_bg']}; border-color: {t['primary_disabled_bg']}; }}
QRadioButton::indicator {{ width: 15px; height: 15px; border: 1px solid {t['hover_border']}; border-radius: 8px; background: {t['surface']}; }}
QRadioButton::indicator:checked {{ border: 5px solid {t['primary_bg']}; width: 7px; height: 7px; }}

/* ---- lists, tables, text ---- */
QListWidget, QListView, QTableWidget, QTableView, QTreeView, QPlainTextEdit, QTextEdit {{
    background: {t['surface']}; color: {t['ink']}; border: 1px solid {t['line']}; border-radius: 8px;
    selection-background-color: {t['accent_soft']}; selection-color: {t['ink']};
}}
QPlainTextEdit:focus, QTextEdit:focus {{ border-color: {t['accent']}; }}
QListWidget {{ padding: 4px; outline: 0; }}
QListWidget::item {{ padding: 4px 6px; border-radius: 5px; }}
QListWidget::item:hover {{ background: {t['list_hover']}; }}
QListWidget::item:selected {{ background: {t['list_selected']}; }}
QTableView {{ gridline-color: {t['gridline']}; outline: 0; }}
QTableView::item {{ padding: 2px 6px; }}
QTableView::item:selected {{ background: {t['list_selected']}; color: {t['ink']}; }}
QHeaderView::section {{
    background: {t['surface_2']}; color: {t['ink_2']}; border: none;
    border-bottom: 1px solid {t['line']}; border-right: 1px solid {t['gridline']}; padding: 5px 8px; font-weight: 600;
}}
QTableCornerButton::section {{ background: {t['surface_2']}; border: none; border-bottom: 1px solid {t['line']}; }}

/* ---- scroll bars ---- */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t['scroll_handle']}; border-radius: 3px; min-height: 28px; }}
QScrollBar::handle:horizontal {{ background: {t['scroll_handle']}; border-radius: 3px; min-width: 28px; }}
QScrollBar::handle:hover {{ background: {t['scroll_hover']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none; background: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

/* ---- progress, status, menus ---- */
QProgressBar {{
    background: {t['progress_bg']}; border: none; border-radius: 7px; min-height: 14px; max-height: 14px;
    text-align: center; color: {t['ink']}; font-size: 8pt;
}}
QProgressBar::chunk {{ background: {t['accent']}; border-radius: 7px; }}
QProgressBar#BusyBar {{ min-height: 4px; max-height: 4px; border-radius: 2px; }}
QProgressBar#BusyBar::chunk {{ border-radius: 2px; }}
QStatusBar {{ background: {t['surface']}; border-top: 1px solid {t['line']}; color: {t['ink_2']}; }}
QStatusBar::item {{ border: none; }}
QMenu {{ background: {t['surface']}; color: {t['ink']}; border: 1px solid {t['line']}; padding: 4px; }}
QMenu::item {{ padding: 5px 22px 5px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: {t['hover']}; color: {t['ink']}; }}
QMenu::separator {{ height: 1px; background: {t['gridline']}; margin: 4px 6px; }}

/* ---- text roles ---- */
QLabel#Hint {{ color: {t['muted']}; padding: 4px 2px; }}
QLabel#Muted {{ color: {t['muted']}; }}
QLabel#InfoChip {{ background: {t['chip_bg']}; color: {t['ink_2']}; border-radius: 6px; padding: 5px 9px; }}
QLabel#Toast {{ background: {t['toast_bg']}; color: {t['toast_fg']}; border-radius: 9px; padding: 9px 16px; }}
"""


def apply_app_theme(app, mode: str = "light"):
    """Font, palette and style sheet for the whole application."""
    global _current_ui_mode
    _current_ui_mode = "dark" if mode == "dark" else "light"
    font = QFont()
    font.setFamilies(UI_FONT_FAMILIES)
    font.setPointSizeF(9.0)
    app.setFont(font)
    app.setPalette(build_palette(_current_ui_mode))
    app.setStyleSheet(build_stylesheet(ensure_icons(_current_ui_mode), _current_ui_mode))


def set_variant(widget, variant):
    widget.setProperty("variant", variant)
    widget.style().unpolish(widget); widget.style().polish(widget)
    return widget


# ---------------------------------------------------------------- motion
class AnimatedTabBar(QTabBar):
    """Tab bar whose amber underline glides to the selected tab."""

    def __init__(self, parent=None):
        super().__init__(parent)
        # Create the animation state first: setDrawBase/setExpanding trigger
        # tabLayoutChange(), which reads these attributes.
        self._indicator = QRectF()
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(260)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._set_indicator)
        self.currentChanged.connect(self._move_indicator)
        self.setDrawBase(False)
        self.setExpanding(False)

    def _target(self, index):
        rect = self.tabRect(index)
        if rect.isNull():
            return QRectF()
        inset = min(14.0, rect.width() / 4)
        return QRectF(rect.left() + inset, rect.bottom() - 2.5, rect.width() - 2 * inset, 2.5)

    def _set_indicator(self, value):
        self._indicator = QRectF(value); self.update()

    def _snap(self):
        animation = getattr(self, "_animation", None)
        if animation is None:
            return
        if animation.state() != QVariantAnimation.State.Running:
            self._indicator = self._target(self.currentIndex()); self.update()

    def _move_indicator(self, index):
        target = self._target(index)
        if self._indicator.isNull() or not self.isVisible() or not _motion_enabled():
            self._indicator = target; self.update(); return
        self._animation.stop()
        self._animation.setStartValue(QRectF(self._indicator)); self._animation.setEndValue(target)
        self._animation.start()

    def showEvent(self, event):
        super().showEvent(event); self._snap()

    def resizeEvent(self, event):
        super().resizeEvent(event); self._snap()

    def tabLayoutChange(self):
        super().tabLayoutChange(); self._snap()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._indicator.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor(theme_tokens()["accent"]))
        painter.drawRoundedRect(self._indicator, 1.25, 1.25)
        painter.end()


def fade_in_widget(widget, duration=200):
    """Briefly fade a child widget in; the effect is removed afterwards to keep painting cheap."""
    if widget is None or not _motion_enabled():
        return
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)
    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setDuration(duration); animation.setStartValue(0.0); animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def finish():
        try:
            if widget.graphicsEffect() is effect:
                widget.setGraphicsEffect(None)
        except RuntimeError:
            pass

    animation.finished.connect(finish)
    animation.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)


def make_tab_widget():
    tabs = QTabWidget()
    tabs.setTabBar(AnimatedTabBar(tabs))
    tabs.setDocumentMode(True)
    tabs.currentChanged.connect(lambda index: fade_in_widget(tabs.widget(index), 180))
    return tabs


def fade_in_window(window, duration=220):
    if not _motion_enabled():
        return
    window.setWindowOpacity(0.0)
    animation = QPropertyAnimation(window, b"windowOpacity", window)
    animation.setDuration(duration); animation.setStartValue(0.0); animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    # Start once the event loop is running so the first frames are not skipped.
    def start():
        try:
            animation.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
        except RuntimeError:
            try:
                window.setWindowOpacity(1.0)
            except RuntimeError:
                pass

    QTimer.singleShot(0, start)


class _DialogFader(QObject):
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and obj.isWindow():
            fade_in_window(obj, 170)
        return False


_dialog_fader = None


def install_dialog_fade(dialog):
    """Fade a dialog in whenever it is shown (filter is attached to this dialog only)."""
    global _dialog_fader
    if _dialog_fader is None:
        _dialog_fader = _DialogFader()
    dialog.installEventFilter(_dialog_fader)


class Toast(QLabel):
    """A small confirmation pill that rises from the bottom of the window."""

    COLORS = {"success": "#F2B53A", "info": "#9FB4C8", "error": "#F07167"}

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(False)
        self.hide()
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        # One persistent animation group, re-targeted for every show/hide.
        self._hiding = False
        self._group = QParallelAnimationGroup(self)
        self._slide = QPropertyAnimation(self, b"pos", self._group)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade = QPropertyAnimation(self._effect, b"opacity", self._group)
        self._group.addAnimation(self._slide); self._group.addAnimation(self._fade)
        self._group.finished.connect(self._on_finished)
        self._timer = QTimer(self); self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        parent.installEventFilter(self)

    def _resting_position(self):
        parent = self.parentWidget()
        bottom = parent.height()
        status = getattr(parent, "statusBar", None)
        if callable(status) and status().isVisible():
            bottom -= status().height()
        return QPoint(max(8, (parent.width() - self.width()) // 2), max(8, bottom - self.height() - 22))

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Type.Resize and self.isVisible():
            if self._group.state() != QParallelAnimationGroup.State.Running:
                self.move(self._resting_position())
        return False

    def _animate(self, start_pos, end_pos, start_opacity, end_opacity, duration, hiding):
        self._group.stop()
        self._hiding = hiding
        for animation in (self._slide, self._fade):
            animation.setDuration(duration)
        self._slide.setStartValue(start_pos); self._slide.setEndValue(end_pos)
        self._fade.setStartValue(float(start_opacity)); self._fade.setEndValue(float(end_opacity))
        self._group.start()

    def _on_finished(self):
        if self._hiding:
            self.hide()

    def show_message(self, text, kind="success", msecs=2600):
        parent = self.parentWidget()
        if parent is None:
            return
        color = self.COLORS.get(kind, self.COLORS["info"])
        metrics = self.fontMetrics()
        plain = metrics.elidedText(str(text), Qt.TextElideMode.ElideMiddle, max(240, int(parent.width() * 0.55)))
        self.setText(f'<span style="color:{color}">●</span>&nbsp;&nbsp;{html.escape(plain)}')
        self.adjustSize()
        end = self._resting_position()
        if not _motion_enabled():
            self._effect.setOpacity(1.0); self.move(end); self.show(); self.raise_()
            self._timer.start(msecs); return
        start = QPoint(end.x(), end.y() + 14) if not self.isVisible() else self.pos()
        start_opacity = self._effect.opacity() if self.isVisible() else 0.0
        self.move(start); self.show(); self.raise_()
        self._animate(start, end, start_opacity, 1.0, 240, hiding=False)
        self._timer.start(msecs)

    def dismiss(self):
        if not self.isVisible():
            return
        if not _motion_enabled():
            self.hide(); return
        end = QPoint(self.x(), self.y() + 10)
        self._animate(self.pos(), end, self._effect.opacity(), 0.0, 220, hiding=True)


class _ThemeRippleOverlay(QWidget):
    """TFA-style circular radial reveal overlay when switching light/dark themes."""

    def __init__(self, window, snapshot: QPixmap, origin: QPointF, duration=460):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setGeometry(window.rect())
        self._snapshot = snapshot
        self._origin = origin
        self._radius = 0.0
        w, h = float(window.width()), float(window.height())
        max_r = max(
            math.hypot(origin.x(), origin.y()),
            math.hypot(w - origin.x(), origin.y()),
            math.hypot(origin.x(), h - origin.y()),
            math.hypot(w - origin.x(), h - origin.y()),
        )
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(duration)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(max_r)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_step)
        self._anim.finished.connect(self._finish)
        self.show()
        self.raise_()
        self._anim.start()

    def _on_step(self, value):
        self._radius = float(value)
        self.update()

    def _finish(self):
        self.hide()
        self.deleteLater()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        path.addRect(QRectF(self.rect()))
        if self._radius > 0.5:
            path.addEllipse(self._origin, self._radius, self._radius)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, self._snapshot)
        painter.end()


def animate_theme_transition(window, trigger_widget, apply_callback, duration=460):
    """Run ``apply_callback`` with a TFA-style circular reveal from ``trigger_widget``."""
    if not _motion_enabled() or window is None or not window.isVisible():
        apply_callback()
        return
    snapshot = window.grab()
    if trigger_widget is not None and trigger_widget.isVisible():
        center = trigger_widget.mapTo(window, trigger_widget.rect().center())
        origin = QPointF(float(center.x()), float(center.y()))
    else:
        origin = QPointF(float(window.width()), 0.0)
    apply_callback()
    _ThemeRippleOverlay(window, snapshot, origin, duration=duration)
