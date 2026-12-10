"""Full-height sliding sidebar + 1:1 overview/detail canvas (with collapsible spectrum)."""
from PySide6.QtCore import QByteArray, QEasingCurve, QEvent, Qt, QVariantAnimation
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QPushButton

from .i18n import tr
from .theme import _motion_enabled, fade_in_widget, set_variant

# Gutters between the panel cards: invisible at rest, a soft teal band on hover (TFA-inspired).
SPLITTER_STYLE = (
    "QSplitter::handle { background: transparent; }"
    "QSplitter::handle:hover { background: #C3E3DE; border-radius: 3px; }"
    "QSplitter::handle:pressed { background: #7FC4BB; border-radius: 3px; }"
)
SPLITTER_STYLE_DARK = (
    "QSplitter::handle { background: transparent; }"
    "QSplitter::handle:hover { background: #17302D; border-radius: 3px; }"
    "QSplitter::handle:pressed { background: #26544E; border-radius: 3px; }"
)

SIDEBAR_MIN_WIDTH = 260
SIDEBAR_DEFAULT_WIDTH = 420


class LayoutWorkspace(QWidget):
    """Full-height sliding left sidebar + 1:1 overview/detail right canvas (spectrum hidden by default)."""

    def __init__(self):
        super().__init__()
        self.controls_hidden = False
        self.spectrum_hidden = True
        self.expanded_horizontal = None
        self.expanded_vertical = None
        self.panels = {}
        self._sidebar_anim = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 12)
        layout.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(2, 0, 2, 0)
        toolbar.setSpacing(6)
        layout.addLayout(toolbar)
        self.toolbar = toolbar

        self.controls_button = QPushButton(tr("toolbar.hide_controls"))
        self.controls_button.clicked.connect(self.toggle_controls)
        self.focus_button = QPushButton(tr("toolbar.focus_signal"))
        self.focus_button.setToolTip(tr("toolbar.focus_tip"))
        self.focus_button.clicked.connect(self.toggle_signal_focus)
        self.spectrum_button = QPushButton(tr("toolbar.show_spectrum"))
        self.spectrum_button.setToolTip(tr("toolbar.spectrum_tip"))
        self.spectrum_button.clicked.connect(self.toggle_spectrum)
        self.reset_button = QPushButton(tr("toolbar.reset_layout"))
        self.reset_button.clicked.connect(self.reset_layout)
        for button in (self.controls_button, self.focus_button, self.spectrum_button, self.reset_button):
            set_variant(button, "ghost")

        toolbar.addWidget(self.controls_button)
        toolbar.addStretch(1)
        toolbar.addWidget(self.focus_button)
        toolbar.addWidget(self.spectrum_button)
        toolbar.addWidget(self.reset_button)

        self.horizontal = QSplitter(Qt.Horizontal)
        self.vertical = QSplitter(Qt.Vertical)
        self.splitters = (self.horizontal, self.vertical)
        for splitter in self.splitters:
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(10)
            splitter.setStyleSheet(SPLITTER_STYLE)

        self.welcome_widget = None
        self._empty_state = False
        layout.addWidget(self.horizontal, 1)
        self.horizontal.installEventFilter(self)

    def setup(self, controls, overview, detail, spectrum):
        self.panels = {
            "controls": controls,
            "overview": overview,
            "detail": detail,
            "spectrum": spectrum,
        }
        self.horizontal.addWidget(controls)
        self.horizontal.addWidget(self.vertical)
        self.vertical.addWidget(overview)
        self.vertical.addWidget(detail)
        self.vertical.addWidget(spectrum)

        controls.setMinimumSize(SIDEBAR_MIN_WIDTH, 120)
        overview.setMinimumSize(200, 90)
        detail.setMinimumSize(200, 90)
        spectrum.setMinimumSize(200, 90)

        self.horizontal.setStretchFactor(0, 1)
        self.horizontal.setStretchFactor(1, 5)
        self.vertical.setStretchFactor(0, 1)
        self.vertical.setStretchFactor(1, 1)
        self.vertical.setStretchFactor(2, 1)
        self.reset_layout()

    def set_welcome_widget(self, widget):
        self.welcome_widget = widget
        if widget is not None:
            widget.setParent(self)
            widget.setAutoFillBackground(True)
            widget.setGeometry(self.horizontal.geometry())
            widget.setVisible(self._empty_state)
            if self._empty_state:
                widget.raise_()

    def set_empty_state(self, empty: bool):
        self._empty_state = bool(empty)
        if self.welcome_widget is not None:
            self.welcome_widget.setGeometry(self.horizontal.geometry())
            self.welcome_widget.setVisible(self._empty_state)
            if self._empty_state:
                self.welcome_widget.raise_()

    def eventFilter(self, obj, event):
        if obj is self.horizontal and event.type() in (QEvent.Type.Resize, QEvent.Type.Move) and self.welcome_widget is not None:
            self.welcome_widget.setGeometry(self.horizontal.geometry())
        return super().eventFilter(obj, event)

    def set_dark_mode(self, dark: bool):
        style = SPLITTER_STYLE_DARK if dark else SPLITTER_STYLE
        for splitter in self.splitters:
            splitter.setStyleSheet(style)

    def retranslate(self):
        self.controls_button.setText(
            tr("toolbar.show_controls") if self.controls_hidden else tr("toolbar.hide_controls")
        )
        focused = self.controls_hidden and self.spectrum_hidden
        self.focus_button.setText(tr("toolbar.exit_focus") if focused else tr("toolbar.focus_signal"))
        self.focus_button.setToolTip(tr("toolbar.focus_tip"))
        self.spectrum_button.setText(
            tr("toolbar.show_spectrum") if self.spectrum_hidden else tr("toolbar.hide_spectrum")
        )
        self.spectrum_button.setToolTip(tr("toolbar.spectrum_tip"))
        self.reset_button.setText(tr("toolbar.reset_layout"))

    def states(self):
        return [bytes(s.saveState().toBase64()).decode("ascii") for s in self.splitters]

    def apply_states(self, states):
        if not isinstance(states, list) or len(states) != len(self.splitters):
            return
        for splitter, state in zip(self.splitters, states):
            if isinstance(state, str):
                splitter.restoreState(QByteArray.fromBase64(state.encode("ascii", errors="ignore")))

    def _stop_sidebar_animation(self):
        if self._sidebar_anim is not None:
            try:
                self._sidebar_anim.stop()
            except RuntimeError:
                pass
            self._sidebar_anim = None

    def toggle_controls(self):
        self._stop_sidebar_animation()
        controls = self.panels["controls"]
        if not self.controls_hidden:
            sizes = self.horizontal.sizes()
            if len(sizes) == 2 and sizes[0] > 0:
                self.expanded_horizontal = sizes
            self.controls_hidden = True
            self.retranslate()
            if not _motion_enabled() or not self.isVisible():
                controls.setVisible(False)
                return
            start_w = max(0, sizes[0])
            total_w = max(start_w, sum(sizes), self.horizontal.width())
            controls.setMinimumWidth(0)
            self.horizontal.setChildrenCollapsible(True)
            anim = QVariantAnimation(self)
            anim.setDuration(260)
            anim.setStartValue(start_w)
            anim.setEndValue(0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.valueChanged.connect(lambda val: self.horizontal.setSizes([int(val), max(0, total_w - int(val))]))

            def finish_collapse():
                controls.setVisible(False)
                controls.setMinimumWidth(SIDEBAR_MIN_WIDTH)
                self.horizontal.setChildrenCollapsible(False)
                self._sidebar_anim = None

            anim.finished.connect(finish_collapse)
            self._sidebar_anim = anim
            anim.start()
        else:
            self.controls_hidden = False
            self.retranslate()
            target_sizes = (
                [int(x) for x in self.expanded_horizontal]
                if isinstance(self.expanded_horizontal, list) and len(self.expanded_horizontal) == 2 and self.expanded_horizontal[0] > 0
                else [SIDEBAR_DEFAULT_WIDTH, max(400, self.horizontal.width() - SIDEBAR_DEFAULT_WIDTH)]
            )
            if not _motion_enabled() or not self.isVisible():
                controls.setMinimumWidth(SIDEBAR_MIN_WIDTH)
                controls.setVisible(True)
                self.horizontal.setSizes(target_sizes)
                return
            total_w = max(sum(self.horizontal.sizes()), self.horizontal.width(), sum(target_sizes))
            target_w = min(target_sizes[0], max(SIDEBAR_MIN_WIDTH, total_w - 220))
            controls.setMinimumWidth(0)
            self.horizontal.setChildrenCollapsible(True)
            controls.setVisible(True)
            self.horizontal.setSizes([0, total_w])
            anim = QVariantAnimation(self)
            anim.setDuration(260)
            anim.setStartValue(0)
            anim.setEndValue(target_w)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.valueChanged.connect(lambda val: self.horizontal.setSizes([int(val), max(0, total_w - int(val))]))

            def finish_expand():
                controls.setMinimumWidth(SIDEBAR_MIN_WIDTH)
                self.horizontal.setChildrenCollapsible(False)
                self.horizontal.setSizes([target_w, max(0, total_w - target_w)])
                self._sidebar_anim = None

            anim.finished.connect(finish_expand)
            self._sidebar_anim = anim
            anim.start()

    def toggle_spectrum(self):
        if not self.spectrum_hidden:
            self.expanded_vertical = self.vertical.sizes()
            self.spectrum_hidden = True
            self.panels["spectrum"].setVisible(False)
            total_h = max(200, sum(self.vertical.sizes()) or self.vertical.height())
            half = total_h // 2
            self.vertical.setSizes([half, total_h - half, 0])
        else:
            self.spectrum_hidden = False
            self.panels["spectrum"].setVisible(True)
            if isinstance(self.expanded_vertical, list) and len(self.expanded_vertical) == 3 and self.expanded_vertical[2] > 0:
                self.vertical.setSizes([int(x) for x in self.expanded_vertical])
            else:
                total_h = max(300, self.vertical.height())
                spec_h = max(140, int(total_h * 0.26))
                half = (total_h - spec_h) // 2
                self.vertical.setSizes([half, total_h - spec_h - half, spec_h])
            fade_in_widget(self.panels["spectrum"], 200)
        self.retranslate()

    def toggle_signal_focus(self):
        """One-click toggle between full-canvas 1:1 signal focus and workspace."""
        if self.controls_hidden and self.spectrum_hidden:
            self.toggle_controls()
        else:
            if not self.controls_hidden:
                self.toggle_controls()
            if not self.spectrum_hidden:
                self.toggle_spectrum()

    def _ideal_sidebar_width(self):
        controls = self.panels.get("controls")
        if controls is None:
            return SIDEBAR_DEFAULT_WIDTH
        hint = controls.sizeHint().width()
        # Add room for vertical scrollbar and card padding so no tab clips horizontally.
        return max(SIDEBAR_DEFAULT_WIDTH, min(480, hint + 22))

    def reset_layout(self):
        self._stop_sidebar_animation()
        self.controls_hidden = False
        self.spectrum_hidden = True
        self.expanded_horizontal = None
        self.expanded_vertical = None
        self.horizontal.show()
        self.vertical.show()
        self.panels["controls"].setMinimumWidth(SIDEBAR_MIN_WIDTH)
        self.panels["controls"].show()
        self.panels["overview"].show()
        self.panels["detail"].show()
        self.panels["spectrum"].hide()
        self.retranslate()
        sidebar_w = self._ideal_sidebar_width()
        total_w = max(self.horizontal.width(), 1480)
        self.horizontal.setSizes([sidebar_w, max(600, total_w - sidebar_w)])
        self.vertical.setSizes([450, 450, 0])

    def capture(self):
        return {
            "layout_version": 4,
            "states": self.states(),
            "controls_hidden": self.controls_hidden,
            "expanded_horizontal": self.expanded_horizontal,
            "spectrum_hidden": self.spectrum_hidden,
            "expanded_vertical": self.expanded_vertical,
        }

    def restore(self, settings):
        if not isinstance(settings, dict) or settings.get("layout_version") != 4:
            return
        self.apply_states(settings.get("states"))
        self.controls_hidden = bool(settings.get("controls_hidden", False))
        self.spectrum_hidden = bool(settings.get("spectrum_hidden", True))
        self.expanded_horizontal = (
            settings.get("expanded_horizontal")
            if isinstance(settings.get("expanded_horizontal"), list)
            else None
        )
        self.expanded_vertical = (
            settings.get("expanded_vertical")
            if isinstance(settings.get("expanded_vertical"), list)
            else None
        )
        self.panels["controls"].setVisible(not self.controls_hidden)
        self.panels["spectrum"].setVisible(not self.spectrum_hidden)
        self.retranslate()
