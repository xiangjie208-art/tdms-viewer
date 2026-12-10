"""Shared current-unit conversion for analysis workflows."""
from __future__ import annotations

CURRENT_TO_PA = {
    "A": 1e12,
    "mA": 1e9,
    "uA": 1e6,
    "µA": 1e6,
    "μA": 1e6,
    "nA": 1e3,
    "pA": 1.0,
}

# Default instrument-specific calibration (1 V = 1000 pA).
# Can be overridden at runtime via set_voltage_to_pa() / InstrumentProfile.
VOLTAGE_TO_PA = 1000.0
VOLTAGE_UNITS = {"v", "volt", "volts"}

_active_voltage_to_pa: float = VOLTAGE_TO_PA
_active_unit_overrides: dict[str, float] = {}


def get_voltage_to_pa() -> float:
    """Return the active voltage-to-pA calibration factor."""
    return _active_voltage_to_pa


def set_voltage_to_pa(factor: float, unit_overrides: dict[str, float] | None = None) -> float:
    """Set the active voltage-to-pA calibration factor (must be finite and > 0)."""
    global _active_voltage_to_pa, _active_unit_overrides
    value = float(factor)
    if value <= 0 or value != value or value == float("inf"):
        raise ValueError("Voltage calibration factor must be a positive finite number.")
    _active_voltage_to_pa = value
    if unit_overrides is not None:
        cleaned: dict[str, float] = {}
        for key, scale in unit_overrides.items():
            num = float(scale)
            if str(key).strip() and num > 0 and num == num and num != float("inf"):
                cleaned[str(key).strip()] = num
        _active_unit_overrides = cleaned
    return _active_voltage_to_pa


def reset_calibration() -> None:
    """Restore default calibration (1 V = 1000 pA, no custom overrides)."""
    global _active_voltage_to_pa, _active_unit_overrides
    _active_voltage_to_pa = VOLTAGE_TO_PA
    _active_unit_overrides = {}


def current_factor(unit: str, voltage_to_pa: float | None = None) -> float | None:
    """Return the multiplier that converts a supported native unit to pA."""
    text = str(unit).strip()
    if text in _active_unit_overrides:
        return _active_unit_overrides[text]
    if text.casefold() in VOLTAGE_UNITS:
        return float(voltage_to_pa) if voltage_to_pa is not None else _active_voltage_to_pa
    return CURRENT_TO_PA.get(text)
