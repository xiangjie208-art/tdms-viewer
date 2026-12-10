"""Instrument calibration profiles (voltage-to-current gain, presets, JSON I/O)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path

from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit,
    QMessageBox, QPushButton, QVBoxLayout,
)

from .i18n import tr
from .theme import install_dialog_fade, set_variant
from .units import VOLTAGE_TO_PA, set_voltage_to_pa
from .widgets import WheelSafeComboBox as QComboBox
from .widgets import WheelSafeDoubleSpinBox as QDoubleSpinBox


@dataclass
class InstrumentProfile:
    name: str = "STM 默认标定"
    voltage_to_pa: float = VOLTAGE_TO_PA
    notes: str = "1 V = 1000 pA (1 nA/V)"
    unit_overrides: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "InstrumentProfile":
        if not isinstance(data, dict):
            return cls()
        name = str(data.get("name") or "STM 默认标定").strip() or "STM 默认标定"
        try:
            gain = float(data.get("voltage_to_pa", VOLTAGE_TO_PA))
            if gain <= 0 or gain != gain or gain == float("inf"):
                gain = VOLTAGE_TO_PA
        except (TypeError, ValueError):
            gain = VOLTAGE_TO_PA
        notes = str(data.get("notes") or "")
        raw_overrides = data.get("unit_overrides")
        overrides: dict[str, float] = {}
        if isinstance(raw_overrides, dict):
            for key, value in raw_overrides.items():
                try:
                    num = float(value)
                    if str(key).strip() and num > 0 and num == num and num != float("inf"):
                        overrides[str(key).strip()] = num
                except (TypeError, ValueError):
                    pass
        return cls(name=name, voltage_to_pa=gain, notes=notes, unit_overrides=overrides)

    def apply(self) -> None:
        set_voltage_to_pa(self.voltage_to_pa, self.unit_overrides)

    def save_json(self, path: Path) -> None:
        Path(path).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def load_json(cls, path: Path) -> "InstrumentProfile":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or "voltage_to_pa" not in payload:
            raise ValueError("Invalid instrument profile JSON (missing voltage_to_pa).")
        return cls.from_dict(payload)


BUILTIN_PROFILES: tuple[InstrumentProfile, ...] = (
    InstrumentProfile("STM 默认标定 (1 nA/V)", 1000.0, "1 V = 1000 pA"),
    InstrumentProfile("高增益放大器 (100 pA/V)", 100.0, "1 V = 100 pA"),
    InstrumentProfile("超高增益放大器 (10 pA/V)", 10.0, "1 V = 10 pA"),
    InstrumentProfile("低增益放大器 (10 nA/V)", 10000.0, "1 V = 10000 pA"),
)


class InstrumentProfileDialog(QDialog):
    """Dialog to choose, edit, import, or export an instrument calibration profile."""

    def __init__(self, current: InstrumentProfile, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("instrument.title"))
        self.setMinimumWidth(420)
        install_dialog_fade(self)
        self._overrides = dict(current.unit_overrides)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.preset_combo = QComboBox()
        for preset in BUILTIN_PROFILES:
            self.preset_combo.addItem(preset.name)
        self.preset_combo.addItem("Custom / 自定义")
        self.preset_combo.currentIndexChanged.connect(self._on_preset_selected)
        form.addRow(tr("instrument.preset"), self.preset_combo)

        self.name_edit = QLineEdit(current.name)
        form.addRow(tr("instrument.name"), self.name_edit)

        self.gain_spin = QDoubleSpinBox()
        self.gain_spin.setRange(1e-6, 1e12)
        self.gain_spin.setDecimals(4)
        self.gain_spin.setSingleStep(100.0)
        self.gain_spin.setSuffix(" pA/V")
        self.gain_spin.setValue(current.voltage_to_pa)
        self.gain_spin.setKeyboardTracking(False)
        form.addRow(tr("instrument.gain"), self.gain_spin)

        self.notes_edit = QLineEdit(current.notes)
        form.addRow(tr("instrument.notes"), self.notes_edit)
        layout.addLayout(form)

        # Select matching preset if any
        matched = -1
        for i, preset in enumerate(BUILTIN_PROFILES):
            if abs(preset.voltage_to_pa - current.voltage_to_pa) < 1e-9 and preset.name == current.name:
                matched = i
                break
        self.preset_combo.blockSignals(True)
        self.preset_combo.setCurrentIndex(matched if matched >= 0 else len(BUILTIN_PROFILES))
        self.preset_combo.blockSignals(False)

        io_row = QHBoxLayout()
        self.import_button = QPushButton(tr("instrument.import"))
        self.export_button = QPushButton(tr("instrument.export"))
        self.import_button.clicked.connect(self._import_profile)
        self.export_button.clicked.connect(self._export_profile)
        io_row.addWidget(self.import_button)
        io_row.addWidget(self.export_button)
        io_row.addStretch(1)
        layout.addLayout(io_row)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_btn = QPushButton(tr("instrument.cancel"))
        apply_btn = QPushButton(tr("instrument.apply"))
        set_variant(apply_btn, "primary")
        cancel_btn.clicked.connect(self.reject)
        apply_btn.clicked.connect(self.accept)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(apply_btn)
        layout.addLayout(buttons)

    def _on_preset_selected(self, index: int) -> None:
        if 0 <= index < len(BUILTIN_PROFILES):
            preset = BUILTIN_PROFILES[index]
            self.name_edit.setText(preset.name)
            self.gain_spin.setValue(preset.voltage_to_pa)
            self.notes_edit.setText(preset.notes)
            self._overrides = dict(preset.unit_overrides)

    def profile(self) -> InstrumentProfile:
        return InstrumentProfile(
            name=self.name_edit.text().strip() or "Custom",
            voltage_to_pa=float(self.gain_spin.value()),
            notes=self.notes_edit.text().strip(),
            unit_overrides=dict(self._overrides),
        )

    def _import_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("instrument.import"), "", "JSON (*.json)"
        )
        if not path:
            return
        try:
            loaded = InstrumentProfile.load_json(Path(path))
        except Exception as exc:
            QMessageBox.warning(self, tr("instrument.title"), str(exc))
            return
        self.preset_combo.blockSignals(True)
        self.preset_combo.setCurrentIndex(len(BUILTIN_PROFILES))
        self.preset_combo.blockSignals(False)
        self.name_edit.setText(loaded.name)
        self.gain_spin.setValue(loaded.voltage_to_pa)
        self.notes_edit.setText(loaded.notes)
        self._overrides = dict(loaded.unit_overrides)

    def _export_profile(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, tr("instrument.export"), "instrument_profile.json", "JSON (*.json)"
        )
        if not path:
            return
        try:
            self.profile().save_json(Path(path))
        except OSError as exc:
            QMessageBox.warning(self, tr("instrument.title"), str(exc))
