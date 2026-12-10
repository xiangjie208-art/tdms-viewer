"""Small, read-only viewer matching the project's 25 Welch band features."""
from __future__ import annotations

import numpy as np
from scipy.signal import welch
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout

from .theme import ACCENT, INK, INK_2, LINE_STRONG, install_dialog_fade
from .units import current_factor


def analyze_bands(values, dt, unit):
    values = np.asarray(values, dtype=float)
    if values.ndim != 1 or len(values) < 2048:
        raise ValueError("请选择至少 2048 点（50 kHz 下为 40.96 ms）的片段。")
    if len(values) > 2_000_000:
        raise ValueError("第一版支持最多 200 万点，请缩小选区后分析。")
    if not np.isfinite(dt) or dt <= 0 or not np.isclose(1 / dt, 50000, rtol=1e-6):
        raise ValueError("此分析预设用于 50 kHz 采样，其他采样率暂不支持。")
    factor = current_factor(unit)
    if factor is None:
        raise ValueError(f"无法将单位 {unit!r} 换算为 pA。")
    if not np.isfinite(values).all():
        raise ValueError("选区含非有限数值，请换一个片段。")
    signal = values * factor
    signal = signal - signal.mean()
    freq, psd = welch(signal, fs=1/dt, window='hann', nperseg=2048,
                      noverlap=1024, detrend='constant', scaling='density')
    freq, psd = freq[1:], psd[1:]
    total = psd.sum()
    if total <= 0:
        raise ValueError("选区没有非直流功率，无法计算占比。")
    fractions = np.array([psd[(freq >= k*1000) &
                        ((freq < (k+1)*1000) if k < 24 else (freq <= 25000))].sum()/total
                          for k in range(25)])
    return dict(signal=signal, dt=dt, frequency=freq, psd=psd, fractions=fractions,
                fft=np.fft.rfft(signal), fft_frequency=np.fft.rfftfreq(len(signal), dt))


def band_component(analysis, index):
    if not 0 <= index < 25:
        raise ValueError("频带索引必须在 0–24 之间。")
    f = analysis['fft_frequency']
    mask = (f > 0) & (f >= index*1000) & ((f < (index+1)*1000) if index < 24 else (f <= 25000))
    return np.fft.irfft(np.where(mask, analysis['fft'], 0), n=len(analysis['signal']))


class BandViewDialog(QDialog):
    def __init__(self, values, dt, unit, description='', parent=None):
        analysis = analyze_bands(values, dt, unit)
        super().__init__(parent)
        self.analysis = analysis
        self.setWindowTitle('25频带分析 · 当前选区')
        self.resize(1100, 800)
        install_dialog_fade(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14); layout.setSpacing(8)
        title = QLabel(description)
        title.setWordWrap(True)
        layout.addWidget(title)
        info = QLabel('固定参数：50 kHz；Welch 2048 点 Hann 窗，重叠 1024 点；占比以全部非直流功率为分母。')
        info.setWordWrap(True); info.setObjectName('Muted')
        layout.addWidget(info)
        controls = QHBoxLayout()
        controls.addWidget(QLabel('频带（也可点击柱图）：'))
        self.band_combo = QComboBox()
        self.band_combo.addItems([f'{k}–{k+1} kHz' for k in range(25)])
        controls.addWidget(self.band_combo)
        self.zoom_check = QCheckBox('放大所选分量（独立纵轴）')
        controls.addWidget(self.zoom_check)
        self.fraction_label = QLabel()
        controls.addWidget(self.fraction_label)
        controls.addStretch()
        layout.addLayout(controls)
        grid = QGridLayout()
        layout.addLayout(grid, 1)
        self.raw_plot = self.plot('原始选区（去均值）', '电流', 'pA', '时间', 'ms')
        self.psd_plot = self.plot('功率谱密度', 'PSD', 'pA²/Hz', '频率', 'kHz')
        self.band_plot = self.plot('25个频带功率占比 · 点击选择', '占比', '%', '频率', 'kHz')
        self.component_plot = self.plot('所选频带时域分量', '电流', 'pA', '时间', 'ms')
        for p, pos in zip([self.raw_plot,self.psd_plot,self.band_plot,self.component_plot],[(0,0),(0,1),(1,0),(1,1)]):
            grid.addWidget(p,*pos)
        self.time_ms = np.arange(len(analysis['signal'])) * dt * 1000
        self.raw_plot.plot(self.time_ms,analysis['signal'],pen=pg.mkPen(INK,width=1),autoDownsample=True)
        self.psd_plot.plot(analysis['frequency']/1000,analysis['psd'],pen=pg.mkPen(INK,width=1))
        self.component_curve = self.component_plot.plot(pen=pg.mkPen(ACCENT,width=1),autoDownsample=True)
        self.component_plot.setXLink(self.raw_plot)
        span = max(float(np.ptp(analysis['signal'])), 1e-9)
        self.common_y = (float(analysis['signal'].min())-.05*span,float(analysis['signal'].max())+.05*span)
        self.raw_plot.setYRange(*self.common_y,padding=0)
        self.raw_plot.setXRange(0,self.time_ms[-1],padding=0)
        self.band_plot.setXRange(0,25,padding=0)
        self.psd_plot.setXRange(0,25,padding=0)
        self.highlight = pg.LinearRegionItem([0,1],movable=False,brush=(227,154,11,40))
        self.psd_plot.addItem(self.highlight)
        self.bars = pg.BarGraphItem(x=np.arange(25)+.5,height=analysis['fractions']*100,width=.85)
        self.band_plot.addItem(self.bars)
        self.band_plot.scene().sigMouseClicked.connect(self.on_bar_click)
        self.band_combo.currentIndexChanged.connect(self.update_band)
        self.zoom_check.toggled.connect(self.update_band)
        note = QLabel('时域分量由选区 FFT 保留所选频带后重建；硬频带边界和选区端点可引起振荡。'
                      '该分量不是一组独立的峰，其振幅不直接等于 Welch 功率占比。窗口显示打开时的选区快照。')
        note.setWordWrap(True); note.setObjectName('Hint')
        layout.addWidget(note)
        self.update_band()

    @staticmethod
    def plot(title, ylabel, yunit, xlabel, xunit):
        p = pg.PlotWidget(background='w')
        p.setFrameShape(QFrame.NoFrame)
        p.setTitle(title,color=INK,size='10pt')
        p.setLabel('left',ylabel,units=yunit)
        p.setLabel('bottom',xlabel,units=xunit)
        for axis in ('left','bottom'):
            p.getAxis(axis).setTextPen(INK_2)
            p.getAxis(axis).setPen(LINE_STRONG)
            p.getAxis(axis).enableAutoSIPrefix(False)
        return p

    def on_bar_click(self,event):
        view=self.band_plot.getViewBox()
        if event.button()!=Qt.MouseButton.LeftButton or not view.sceneBoundingRect().contains(event.scenePos()):
            return
        index=int(np.floor(view.mapSceneToView(event.scenePos()).x()))
        if 0<=index<25:
            self.band_combo.setCurrentIndex(index)

    def update_band(self,*_):
        index=self.band_combo.currentIndex()
        self.component_curve.setData(self.time_ms,band_component(self.analysis,index))
        self.fraction_label.setText(f'所选功率占比：{self.analysis["fractions"][index]*100:.3f}%')
        self.highlight.setRegion([index,index+1])
        self.bars.setOpts(brushes=[pg.mkBrush(ACCENT if k==index else '#AEB6C1') for k in range(25)])
        if self.zoom_check.isChecked():
            self.component_plot.enableAutoRange(axis='y',enable=True)
        else:
            self.component_plot.setYRange(*self.common_y,padding=0)

