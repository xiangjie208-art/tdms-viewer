"""Input widgets that leave the mouse wheel available for page scrolling."""

from PySide6.QtCore import QPointF, Signal
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QApplication, QAbstractScrollArea, QButtonGroup, QComboBox,
    QDoubleSpinBox, QFrame, QHBoxLayout, QPushButton, QSpinBox,
)


def forward_wheel_to_scroll_area(widget, event):
    parent = widget.parentWidget()
    while parent is not None and not isinstance(parent, QAbstractScrollArea):
        parent = parent.parentWidget()
    if parent is None:
        event.ignore()
        return
    viewport = parent.viewport()
    position = QPointF(viewport.mapFromGlobal(event.globalPosition().toPoint()))
    forwarded = QWheelEvent(
        position, event.globalPosition(), event.pixelDelta(), event.angleDelta(),
        event.buttons(), event.modifiers(), event.phase(), event.inverted(),
    )
    QApplication.sendEvent(viewport, forwarded)
    event.accept()


class WheelSafeComboBox(QComboBox):
    def wheelEvent(self, event):
        forward_wheel_to_scroll_area(self, event)


class WheelSafeDoubleSpinBox(QDoubleSpinBox):
    def wheelEvent(self, event):
        forward_wheel_to_scroll_area(self, event)


class WheelSafeSpinBox(QSpinBox):
    def wheelEvent(self, event):
        forward_wheel_to_scroll_area(self, event)


class SegmentedControl(QFrame):
    """TFA-style sunken pill segmented selector with a QComboBox-compatible API."""

    currentIndexChanged = Signal(int)

    def __init__(self, items=None, display_labels=None, parent=None):
        super().__init__(parent)
        self.setObjectName("SegmentedTrack")
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(2, 2, 2, 2)
        self._layout.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._values: list[str] = []
        self._buttons: list[QPushButton] = []
        self._current_index = -1
        self._group.idClicked.connect(self._on_clicked)
        if items:
            self.addItems(items, display_labels=display_labels)

    def wheelEvent(self, event):
        forward_wheel_to_scroll_area(self, event)

    def addItems(self, items, display_labels=None):
        labels = list(display_labels) if display_labels is not None else list(items)
        for value, label in zip(items, labels):
            idx = len(self._values)
            self._values.append(str(value))
            btn = QPushButton(str(label))
            btn.setObjectName("SegmentBtn")
            btn.setCheckable(True)
            self._group.addButton(btn, idx)
            self._layout.addWidget(btn, 1)
            self._buttons.append(btn)
        if self._current_index < 0 and self._buttons:
            self._current_index = 0
            self._buttons[0].setChecked(True)

    def set_display_labels(self, labels):
        for btn, label in zip(self._buttons, labels):
            btn.setText(str(label))

    def _on_clicked(self, index: int):
        if index != self._current_index:
            self._current_index = index
            self.currentIndexChanged.emit(index)

    def count(self) -> int:
        return len(self._values)

    def itemText(self, index: int) -> str:
        return self._values[index] if 0 <= index < len(self._values) else ""

    def findText(self, text: str) -> int:
        try:
            return self._values.index(str(text))
        except ValueError:
            return -1

    def currentIndex(self) -> int:
        return self._current_index

    def currentText(self) -> str:
        return self.itemText(self._current_index)

    def setCurrentIndex(self, index: int):
        if not 0 <= index < len(self._buttons):
            return
        changed = index != self._current_index
        self._current_index = index
        self._buttons[index].setChecked(True)
        if changed and not self.signalsBlocked():
            self.currentIndexChanged.emit(index)

    def setCurrentText(self, text: str):
        idx = self.findText(text)
        if idx >= 0:
            self.setCurrentIndex(idx)
