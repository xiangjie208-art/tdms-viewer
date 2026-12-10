import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication
from tdms_fingerprint_viewer.main_window import MainWindow


def test_splitter_resize_and_controls_are_reversible(tmp_path, monkeypatch):
    monkeypatch.setenv("TDMS_VIEWER_DATA_DIR", str(tmp_path))
    app = QApplication.instance() or QApplication([])
    w = MainWindow(); w.show(); app.processEvents()
    layout = w.workspace

    # Default: spectrum hidden, overview and detail split 1:1
    assert layout.spectrum_hidden is True
    assert not layout.panels["spectrum"].isVisible()
    v_sizes = layout.vertical.sizes()
    assert v_sizes[0] == pytest.approx(v_sizes[1], abs=4)

    layout.horizontal.moveSplitter(420, 1)
    layout.vertical.moveSplitter(320, 1)
    app.processEvents()
    before_h = layout.horizontal.sizes()
    bounds = w.detail_view_box.viewRange()
    assert w.detail_view_box.viewRange() == bounds

    # Toggle full-height left sidebar
    layout.controls_button.click(); app.processEvents()
    assert not w.controls.isVisible()
    assert layout.panels["overview"].isVisible()
    assert layout.panels["detail"].isVisible()
    layout.controls_button.click(); app.processEvents()
    assert layout.horizontal.sizes() == pytest.approx(before_h, abs=2)

    # Toggle bottom spectrum panel open then hidden
    layout.spectrum_button.click(); app.processEvents()
    assert layout.panels["spectrum"].isVisible()
    before_v = layout.vertical.sizes()
    layout.spectrum_button.click(); app.processEvents()
    assert not layout.panels["spectrum"].isVisible()
    layout.spectrum_button.click(); app.processEvents()
    assert layout.vertical.sizes() == pytest.approx(before_v, abs=2)

    # Reset restores default (sidebar visible, spectrum hidden, 1:1 overview/detail)
    layout.reset_button.click(); app.processEvents()
    assert w.controls.isVisible()
    assert not layout.panels["spectrum"].isVisible()

    # Signal Focus mode hides sidebar & spectrum, keeps prev/next file buttons visible
    layout.focus_button.click(); app.processEvents()
    assert not w.controls.isVisible()
    assert not layout.panels["spectrum"].isVisible()
    assert w.toolbar_prev_button.isVisible()
    assert w.toolbar_next_button.isVisible()
    layout.focus_button.click(); app.processEvents()
    assert w.controls.isVisible()
    w.close(); app.processEvents()


def test_layout_remembers_splitters_and_hidden_controls_across_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("TDMS_VIEWER_DATA_DIR", str(tmp_path))
    app = QApplication.instance() or QApplication([])
    w = MainWindow(); w.show(); app.processEvents()
    w.workspace.spectrum_button.click(); app.processEvents()
    w.workspace.horizontal.moveSplitter(500, 1)
    w.workspace.vertical.moveSplitter(220, 1)
    app.processEvents()
    horiz = w.workspace.horizontal.sizes()
    vert = w.workspace.vertical.sizes()
    w.workspace.controls_button.click()
    w.workspace.spectrum_button.click()
    app.processEvents()
    w.close(); app.processEvents()

    restored = MainWindow(); restored.show(); app.processEvents()
    assert restored.workspace.controls_hidden
    assert restored.workspace.spectrum_hidden
    assert not restored.controls.isVisible()
    assert not restored.workspace.panels["spectrum"].isVisible()

    restored.workspace.controls_button.click(); app.processEvents()
    actual_h = restored.workspace.horizontal.sizes()
    assert actual_h[0] / sum(actual_h) == pytest.approx(horiz[0] / sum(horiz), abs=0.02)

    restored.workspace.spectrum_button.click(); app.processEvents()
    actual_v = restored.workspace.vertical.sizes()
    assert actual_v[0] / sum(actual_v) == pytest.approx(vert[0] / sum(vert), abs=0.02)
    restored.close(); app.processEvents()
