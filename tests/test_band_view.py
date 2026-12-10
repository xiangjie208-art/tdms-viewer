import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import numpy as np
import pytest
from PySide6.QtWidgets import QApplication
from tdms_fingerprint_viewer.band_view import analyze_bands, band_component, BandViewDialog


def test_two_tones_power_and_reconstruction():
    t=np.arange(10000)/50000
    x=3*np.sin(2*np.pi*1500*t)+np.sin(2*np.pi*23500*t)+12
    a=analyze_bands(x,1/50000,'pA')
    assert a['fractions'].sum()==pytest.approx(1)
    assert a['fractions'][1]==pytest.approx(.9,abs=1e-4)
    assert a['fractions'][23]==pytest.approx(.1,abs=1e-4)
    np.testing.assert_allclose(band_component(a,23),np.sin(2*np.pi*23500*t),atol=1e-10)
    np.testing.assert_allclose(sum(band_component(a,i) for i in range(25)),x-x.mean(),atol=1e-10)
    b=analyze_bands(x/1000,1/50000,'Volts')
    np.testing.assert_allclose(a['psd'],b['psd'],atol=1e-12)


def test_nyquist_and_odd_length_reconstruction():
    a=analyze_bands((-1.)**np.arange(4096),1/50000,'pA')
    assert a['fractions'][24]==pytest.approx(1)
    np.testing.assert_allclose(band_component(a,24),a['signal'],atol=1e-12)
    a=analyze_bands(np.random.default_rng(4).normal(size=4097),1/50000,'pA')
    np.testing.assert_allclose(sum(band_component(a,i) for i in range(25)),a['signal'],atol=1e-12)


@pytest.mark.parametrize('x,dt,unit',[(np.ones(100),1/50000,'pA'),(np.ones(2048),1/50000,'pA'),
    (np.arange(2048),1/10000,'pA'),(np.arange(2048),1/50000,'unknown'),(np.full(2048,np.nan),1/50000,'pA')])
def test_invalid_input(x,dt,unit):
    with pytest.raises(ValueError): analyze_bands(x,dt,unit)


def test_dialog_selection_and_scale():
    app=QApplication.instance() or QApplication([])
    x=np.sin(2*np.pi*23500*np.arange(5000)/50000)
    dialog=BandViewDialog(x,1/50000,'pA','Test')
    dialog.show(); app.processEvents()
    dialog.band_combo.setCurrentIndex(23)
    assert '100.000%' in dialog.fraction_label.text()
    np.testing.assert_allclose(dialog.component_curve.yData,band_component(dialog.analysis,23))
    assert dialog.component_plot.getViewBox().viewRange()[1]==pytest.approx(dialog.common_y)
    dialog.zoom_check.setChecked(True)
    dialog.zoom_check.setChecked(False)
    assert dialog.component_plot.getViewBox().viewRange()[1]==pytest.approx(dialog.common_y)
    dialog.close()


def test_main_window_top_entry_opens_current_selection(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from tdms_fingerprint_viewer.main_window import MainWindow
    monkeypatch.setenv('TDMS_VIEWER_DATA_DIR',str(tmp_path/'state'))
    app=QApplication.instance() or QApplication([])
    window=MainWindow()
    window.show(); app.processEvents()
    assert window.tools_menu_button.isVisible()
    window.workspace.toggle_controls()
    assert window.tools_menu_button.isVisible()
    values=np.sin(2*np.pi*1500*np.arange(6000)/50000)
    window.current_values=values
    window.current_channel=SimpleNamespace(dt=1/50000,unit='pA')
    window.current_indices=(1000,5000)
    observed=[]
    def inspect_dialog(dialog):
        observed.append(dialog.analysis['signal'].copy())
        return 0
    monkeypatch.setattr(BandViewDialog,'exec',inspect_dialog)
    window.band_analysis_action.trigger()
    assert len(observed)==1
    np.testing.assert_allclose(observed[0],values[1000:5000]-values[1000:5000].mean())
    window.session_timer.stop(); window.fft_timer.stop(); window.session=None
    window.close()
