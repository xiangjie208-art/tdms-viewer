from __future__ import annotations

import sys

import pyqtgraph as pg
from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import QApplication

from .main_window import APP_NAME, MainWindow
from .theme import apply_app_theme, fade_in_window


def configure_chinese_font(app):
    """Kept for compatibility: the UI font is now configured by the theme.

    The previous implementation registered the ~20 MB ``msyh.ttc`` with
    ``QFontDatabase.addApplicationFont`` on every start, although the font is
    already installed system-wide. Using family fallbacks avoids that cost.
    """
    apply_app_theme(app)


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME); app.setOrganizationName("TDMSViewerPortable"); app.setStyle("Fusion")
    apply_app_theme(app)
    QLocale.setDefault(QLocale(QLocale.Chinese, QLocale.China))
    pg.setConfigOptions(antialias=False, foreground="#E7ECEA", background="#0D1110")
    window = MainWindow()
    fade_in_window(window, 280)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
