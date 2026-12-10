"""Tests for P0/P1 productization & UX upgrades."""
import os
from pathlib import Path
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from nptdms import ChannelObject, TdmsWriter
import pytest
from PySide6.QtWidgets import QApplication

from tdms_fingerprint_viewer.i18n import get_language, set_language
from tdms_fingerprint_viewer.instrument import InstrumentProfile
from tdms_fingerprint_viewer.main_window import APP_NAME, MainWindow
from tdms_fingerprint_viewer.theme import current_ui_mode
from tdms_fingerprint_viewer.units import current_factor, reset_calibration


def wait_until(app, predicate, timeout=4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


@pytest.fixture(autouse=True)
def _restore_global_state():
    yield
    reset_calibration()
    set_language("zh_CN")


def test_brand_name_empty_state_and_hidden_idle_progress(tmp_path, monkeypatch):
    monkeypatch.setenv("TDMS_VIEWER_DATA_DIR", str(tmp_path / "state"))
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        assert APP_NAME == "TDMS Viewer"
        assert window.windowTitle() == "TDMS Viewer"
        assert window.acceptDrops() is True
        assert window.progress.isHidden() is True
        assert window.welcome_view.isHidden() is False

        window.set_busy(True, "Loading...")
        assert window.progress.isHidden() is False
        window.set_busy(False, "Ready")
        assert window.progress.isHidden() is True
    finally:
        window.session = None
        window.close()
        app.processEvents()


def test_instrument_profile_calibration_and_json_roundtrip(tmp_path):
    profile = InstrumentProfile(name="Custom 200 pA/V", voltage_to_pa=200.0, notes="Lab B amp")
    json_path = tmp_path / "profile.json"
    profile.save_json(json_path)
    loaded = InstrumentProfile.load_json(json_path)
    assert loaded.name == "Custom 200 pA/V"
    assert loaded.voltage_to_pa == pytest.approx(200.0)
    assert loaded.notes == "Lab B amp"

    loaded.apply()
    assert current_factor("V") == pytest.approx(200.0)
    assert current_factor("Volts") == pytest.approx(200.0)
    assert current_factor("nA") == pytest.approx(1000.0)

    reset_calibration()
    assert current_factor("V") == pytest.approx(1000.0)


def test_folder_open_populates_live_draggable_threshold(tmp_path, monkeypatch):
    monkeypatch.setenv("TDMS_VIEWER_DATA_DIR", str(tmp_path / "state"))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    with TdmsWriter(data_dir / "trace_01.tdms") as writer:
        writer.write_segment([
            ChannelObject(
                "Current", "ai0", np.full(2000, 5.0, dtype=np.float64),
                properties={"wf_increment": 0.001, "unit_string": "pA"},
            )
        ])

    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        window.open_data_folder(data_dir)
        assert window.welcome_view.isHidden() is True
        assert wait_until(app, lambda: window.current_values is not None and not window.cluster_panel.loading)
        assert len(window.settings.get("recent_folders", [])) >= 1
        assert window.fft_scope_combo.currentText() == "局部框选区间"
        window.fft_scope_combo.setCurrentIndex(1)
        assert window.fft_scope_combo.currentText() == "完整文件"

        # Advanced parameters are collapsed by default and can be expanded
        panel = window.cluster_panel
        assert panel.advanced_box.isHidden() is True
        panel.advanced_toggle.setChecked(True)
        assert panel.advanced_box.isHidden() is False
    finally:
        window.session = None
        window.close()
        app.processEvents()


def test_unified_dark_and_light_theme_sync(tmp_path, monkeypatch):
    monkeypatch.setenv("TDMS_VIEWER_DATA_DIR", str(tmp_path / "state"))
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        assert current_ui_mode() == "dark"
        assert window.theme_icon_button.text() == "☀"
        window.theme_icon_button.click()
        assert current_ui_mode() == "light"
        assert window.theme_icon_button.text() == "☾"
        assert window.plot_theme["time"] == "#111514"
        window.theme_icon_button.click()
        assert current_ui_mode() == "dark"
        assert window.theme_icon_button.text() == "☀"
    finally:
        window.session = None
        window.close()
        app.processEvents()


def test_bilingual_language_toggle(tmp_path, monkeypatch):
    monkeypatch.setenv("TDMS_VIEWER_DATA_DIR", str(tmp_path / "state"))
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        assert get_language() == "zh_CN"
        assert window.controls.tabText(0) == "数据与频谱"
        assert window.dataset_button.text() == "制作机器学习数据集…"

        window.toggle_language()
        assert get_language() == "en_US"
        assert window.controls.tabText(0) == "Data & Spectrum"
        assert window.controls.tabText(1) == "Screening"
        assert window.controls.tabText(2) == "Auto Cluster"
        assert window.dataset_button.text() == "Build ML Dataset…"
        assert window.welcome_view.open_folder_button.text() == "Open Data Folder…"
        assert window.data_group.title() == "Data Source"
        assert window.time_group.title() == "Local Time Window"
        assert window.snr_group.title() == "SNR Threshold Lines"
        assert window.settings_group.title() == "View & Spectrum"
        assert window.session_group.title() == "Session"
        assert window.mark_group.title() == "Current File"
        assert window.log_x_check.text() == "Log Frequency"
        assert window.region_table.horizontalHeaderItem(0).text() == "File"
        assert window.cluster_panel.table.horizontalHeaderItem(0).text() == "#"
        assert window.cluster_panel.scope.itemText(0) == "Full file"
        assert window.cluster_panel.file_validity_label.text() == "File status: Unmarked"
        assert window.window_combo.itemText(3) == "Rectangular"

        window.toggle_language()
        assert get_language() == "zh_CN"
        assert window.controls.tabText(0) == "数据与频谱"
        assert window.dataset_button.text() == "制作机器学习数据集…"
        assert window.data_group.title() == "数据来源"
        assert window.cluster_panel.file_validity_label.text() == "文件判定：未判断"
    finally:
        window.session = None
        window.close()
        app.processEvents()


def test_double_click_plot_auto_fits_view(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import Qt

    monkeypatch.setenv("TDMS_VIEWER_DATA_DIR", str(tmp_path / "state"))
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        window.overview_curve.setData([0.0, 1.0, 2.0], [10.0, 20.0, 30.0])
        window.detail_curve.setData([0.0, 1.0, 2.0], [10.0, 20.0, 30.0])
        for plot in (window.overview_plot, window.detail_plot):
            vb = plot.getViewBox()
            vb.setXRange(0.5, 0.6, padding=0)
            vb.setYRange(14.0, 16.0, padding=0)
            accepted = []
            event = SimpleNamespace(button=lambda: Qt.MouseButton.LeftButton, accept=lambda: accepted.append(True))
            vb.mouseDoubleClickEvent(event)
            assert accepted == [True]
            x_range, y_range = vb.viewRange()
            assert x_range[0] <= 0.0 and x_range[1] >= 2.0
            assert y_range[0] <= 10.0 and y_range[1] >= 30.0
    finally:
        window.session = None
        window.close()
        app.processEvents()
