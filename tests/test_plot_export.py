import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pyqtgraph as pg
import pytest
from nptdms import ChannelObject, TdmsWriter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from tdms_fingerprint_viewer.main_window import MainWindow
from tdms_fingerprint_viewer.plot_export import figure_pixmap


def test_export_is_white_fixed_size_and_keeps_interactive_style(tmp_path, monkeypatch):
    monkeypatch.setenv("TDMS_VIEWER_DATA_DIR", str(tmp_path))
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.current_channel = SimpleNamespace(unit="nA")
    x = np.linspace(0, 90, 1000)
    window.detail_curve.setData(x, np.sin(x) * 0.001)
    window.detail_plot.setXRange(0, 90, padding=0)
    window.detail_plot.setYRange(-0.01, 0.03, padding=0)
    original = window.detail_plot.getViewBox().viewRange()
    pixmap = window.export_plot_pixmap("time")
    assert pixmap.width() == 2148
    assert pixmap.height() == 894
    assert pixmap.toImage().pixelColor(0, 0).name() == "#ffffff"
    assert window.detail_plot.getViewBox().viewRange() == original
    assert window.plot_theme["background"] == "#05070A"
    window.close(); app.processEvents()


def test_export_renders_thresholds_outside_live_y_range():
    app = QApplication.instance() or QApplication([])
    plot = pg.PlotWidget()
    plot.plot([0, 1], [-1, 1])
    plot.setRange(xRange=(0, 1), yRange=(-1, 1), padding=0)
    original = plot.viewRange()

    pixmap = figure_pixmap(plot, xlabel="Time", ylabel="Signal", threshold_lines=(
        (-3, "3× SNR", "#a64226"), (5, "5× SNR", "#286ca8"),
    ))

    assert plot.viewRange() == original
    for color in ((166, 66, 38), (40, 108, 168)):
        assert longest_colored_row(pixmap.toImage(), color) > pixmap.width() // 3
    plot.close()
    app.processEvents()


def longest_colored_row(image, color):
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    pixels = np.frombuffer(image.bits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
    return np.all(pixels[:, :, :3] == color, axis=2).sum(axis=1).max()


def test_snr_controls_follow_channel_and_reach_saved_and_current_images(tmp_path, monkeypatch):
    monkeypatch.setenv("TDMS_VIEWER_DATA_DIR", str(tmp_path / "state"))
    source = tmp_path / "data"
    source.mkdir()
    output = tmp_path / "images"
    output.mkdir()
    properties = {"wf_increment": 0.01, "unit_string": "pA"}
    signal = np.tile([-1.0, 0.0, 1.0, 0.0, 1.0, -1.0], 200)
    with TdmsWriter(source / "sample.tdms") as writer:
        writer.write_segment([
            ChannelObject("Current", "a", 20 + signal, properties=properties),
            ChannelObject("Current", "b", 40 + 2 * signal, properties=properties),
        ])
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        window.open_data_folder(source)
        assert window.thread_pool.waitForDone(5000)
        app.processEvents()
        assert window.current_channel.key == "Current/a"
        assert window.snr_lines == []

        window.snr_3_check.click()
        window.snr_5_check.click()
        window.snr_custom_check.click()
        window.snr_multiplier_spin.setValue(6.5)
        assert [line[1] for line in window.snr_lines] == ["3× SNR", "5× SNR", "6.5× SNR"]
        assert [line[0] for line in window.snr_lines] == pytest.approx(20 + 1.4826 * np.array([3, 5, 6.5]))
        window.snr_5_check.click()
        expected = 40 + 2 * 1.4826 * np.array([3, 6.5])
        window.channel_combo.setCurrentIndex(1)
        assert window.thread_pool.waitForDone(5000)
        app.processEvents()
        assert window.current_channel.key == "Current/b"
        assert [line[0] for line in window.snr_lines] == pytest.approx(expected)
        for plot in (window.overview_plot, window.detail_plot):
            assert [item.value() for owner, item in window.snr_plot_items if owner is plot] == pytest.approx(expected)
            assert plot.viewRange()[1][1] > expected[-1]
        window.region.setRegion((1.0, 2.0))
        assert [line[0] for line in window.snr_lines] == pytest.approx(expected)

        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(output))
        window.export_current_images()
        window.export_combined_image()
        color = (210, 138, 25)
        for kind in ("overview", "time", "combined", "spectrum"):
            image = QImage(str(next(output.glob(f"*_{kind}.png"))))
            assert not image.isNull()
            if kind == "spectrum":
                assert longest_colored_row(image, color) == 0
            else:
                assert longest_colored_row(image, color) > image.width() // 3

        window.add_current_region()
        saved = window.session["regions"][0]
        saved_image = Path(saved["time_snapshot"])
        window.snr_3_check.click()
        window.snr_custom_check.click()
        assert not window.snr_plot_items
        monkeypatch.setattr(QMessageBox, "information", lambda *_: None)
        batch = window._export_regions([saved], True, {"image_time": True}, output)
        exported = next((batch / "images").glob("*_time.png"))
        assert exported.read_bytes() == saved_image.read_bytes()
        assert longest_colored_row(QImage(str(exported)), color) > 2148 // 3
        assert window.session["processing"]["snr_multiplier"] == 6.5
    finally:
        window.fft_timer.stop()
        window.session_timer.stop()
        window.close()
        app.processEvents()
