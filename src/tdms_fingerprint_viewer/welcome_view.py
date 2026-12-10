"""Empty-state welcome view shown before any TDMS data folder is opened."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from .i18n import tr
from .theme import set_variant


class WelcomeView(QWidget):
    """Centered onboarding card with quick actions and recent folders."""

    openFolderRequested = Signal()
    openSessionRequested = Signal()
    recentFolderSelected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)

        row = QHBoxLayout()
        row.addStretch(1)

        card = QFrame()
        card.setObjectName("WelcomeCard")
        card.setMaximumWidth(540)
        card.setMinimumWidth(360)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(32, 28, 32, 28)
        card_layout.setSpacing(12)

        self.title_label = QLabel("TDMS Viewer")
        self.title_label.setObjectName("WelcomeTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.title_label)

        self.subtitle_label = QLabel()
        self.subtitle_label.setObjectName("WelcomeSubtitle")
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.subtitle_label)

        card_layout.addSpacing(6)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.open_folder_button = QPushButton()
        set_variant(self.open_folder_button, "primary")
        self.open_folder_button.clicked.connect(self.openFolderRequested.emit)

        self.open_session_button = QPushButton()
        self.open_session_button.clicked.connect(self.openSessionRequested.emit)

        actions.addWidget(self.open_folder_button, 1)
        actions.addWidget(self.open_session_button, 1)
        card_layout.addLayout(actions)

        self.drop_hint_label = QLabel()
        self.drop_hint_label.setObjectName("Hint")
        self.drop_hint_label.setWordWrap(True)
        self.drop_hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.drop_hint_label)

        self.recent_section = QWidget()
        recent_layout = QVBoxLayout(self.recent_section)
        recent_layout.setContentsMargins(0, 8, 0, 0)
        recent_layout.setSpacing(6)
        self.recent_title = QLabel()
        self.recent_title.setObjectName("Muted")
        recent_layout.addWidget(self.recent_title)
        self.recent_buttons_layout = QVBoxLayout()
        self.recent_buttons_layout.setSpacing(4)
        recent_layout.addLayout(self.recent_buttons_layout)
        self.recent_section.hide()
        card_layout.addWidget(self.recent_section)

        row.addWidget(card)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)

        self.retranslate()

    def set_recent_folders(self, folders: list[str]) -> None:
        while self.recent_buttons_layout.count():
            item = self.recent_buttons_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        existing = [f for f in folders if f and Path(f).is_dir()][:3]
        for folder in existing:
            path = Path(folder)
            button = QPushButton(f"{path.name}  —  {folder}")
            set_variant(button, "ghost")
            button.setToolTip(folder)
            button.setStyleSheet("QPushButton { text-align: left; padding: 5px 10px; }")
            button.clicked.connect(lambda _=False, target=folder: self.recentFolderSelected.emit(target))
            self.recent_buttons_layout.addWidget(button)
        self.recent_section.setVisible(bool(existing))

    def retranslate(self) -> None:
        self.title_label.setText(tr("app.title"))
        self.subtitle_label.setText(tr("welcome.subtitle"))
        self.open_folder_button.setText(tr("welcome.open_folder"))
        self.open_session_button.setText(tr("welcome.open_session"))
        self.drop_hint_label.setText(tr("welcome.drop_hint"))
        self.recent_title.setText(tr("welcome.recent_title"))
