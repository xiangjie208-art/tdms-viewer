from __future__ import annotations

from collections import OrderedDict
import csv
from datetime import datetime
import html
import json
from pathlib import Path
import shutil
import traceback
import uuid

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QByteArray, QObject, QRect, QRectF, QRunnable, QSize, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter, QPixmap, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QColorDialog, QFileDialog,
    QDialog, QDialogButtonBox, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QScrollArea, QTabWidget, QTableWidget, QTableWidgetItem, QToolButton,
    QVBoxLayout, QWidget,
)

from .core import (
    common_log_reference, compute_spectrum, discover_tdms, display_spectrum,
    dominant_peaks, estimate_trace_noise, load_trace, minmax_envelope, trace_statistics,
)
from .exporting import (
    DEFAULT_EXPORT_OPTIONS, region_export_basename, unique_export_basename,
    write_feature_csv, write_individual_signal_csvs, write_it_raw_csv,
)
from .dataset_dialog import DatasetDialog
from .band_view import BandViewDialog
from .tdms_export import export_tdms_files
from .plot_export import figure_pixmap
from .cluster_panel import ClusterPanel
from .i18n import get_language, set_language, tr
from .instrument import InstrumentProfile, InstrumentProfileDialog
from .layout_workspace import LayoutWorkspace
from .session import (
    app_data_dir, load_session, load_session_file, normalize_session,
    save_session, save_session_file, snapshots_dir,
)
from .units import current_factor
from .welcome_view import WelcomeView
from .widgets import SegmentedControl
from .widgets import WheelSafeComboBox as QComboBox
from .widgets import WheelSafeDoubleSpinBox as QDoubleSpinBox
from .theme import (
    INK_2, Toast, animate_theme_transition, apply_app_theme, current_ui_mode,
    install_dialog_fade, make_tab_widget, set_variant, theme_tokens,
)


APP_NAME = "TDMS Viewer"
TAGS = ["未标记", "候选", "待复查", "无明显特征", "噪声过大", "排除"]
TAG_EN = {
    "未标记": "Unmarked", "候选": "Candidate", "待复查": "Review",
    "无明显特征": "No Feature", "噪声过大": "Too Noisy", "排除": "Excluded",
}
THEME_KEYS = ("深色高对比（推荐）", "浅色", "自定义")
THEME_EN = {
    "深色高对比（推荐）": "Dark (Recommended)",
    "浅色": "Light",
    "自定义": "Custom",
}
TAG_SYMBOLS = {"未标记": "○", "候选": "★", "待复查": "?", "无明显特征": "✓", "噪声过大": "!", "排除": "×"}
# Tuned for legibility on the light file list (the former tones were designed for dark surfaces).
TAG_COLORS = {
    "未标记": "#8A939E", "候选": "#B87400", "待复查": "#1F7FAE",
    "无明显特征": "#2F8A4A", "噪声过大": "#C8551F", "排除": "#C93A3A",
}


class AutoFitViewBox(pg.ViewBox):
    """ViewBox where double-clicking left button auto-fits the view (same as clicking 'A')."""

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.enableAutoRange()
            # Two passes ensure clipToView curves unclip X first, then fit Y to full data.
            self.autoRange()
            self.autoRange()
            return
        super().mouseDoubleClickEvent(event)


class SelectionViewBox(AutoFitViewBox):
    """Left-button axis selections with right-button panning and double-click auto-fit."""

    selectionFinished = Signal(object)
    zoomedOut = Signal(object)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.set_interaction_mode("time")

    def set_interaction_mode(self, mode):
        self.interaction_mode = mode
        self.setMouseMode(self.RectMode)
        self.rbScaleBox.hide()
        self.setCursor(Qt.CursorShape.CrossCursor)

    def wheelEvent(self, event, axis=None):
        previous = self.viewRange()
        outward = event.delta() * self.state["wheelScaleFactor"] > 0
        super().wheelEvent(event, axis=axis)
        if outward and axis is None and self.state["mouseEnabled"][1]:
            self.zoomedOut.emit(previous)

    def mouseDragEvent(self, event, axis=None):
        if event.button() == Qt.MouseButton.RightButton:
            event.accept()
            self.rbScaleBox.hide()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            delta = self.mapToView(event.lastPos()) - self.mapToView(event.pos())
            axes = list(self.state["mouseEnabled"])
            if axis is not None:
                axes[1 - axis] = False
            self.translateBy(x=delta.x() if axes[0] else None, y=delta.y() if axes[1] else None)
            self.sigRangeChangedManually.emit(axes)
            if event.isFinish():
                self.setCursor(Qt.CursorShape.CrossCursor)
            return
        selecting = axis is None and event.button() == Qt.MouseButton.LeftButton
        if not selecting:
            return super().mouseDragEvent(event, axis=axis)
        event.accept()
        rect = self.childGroup.mapRectFromParent(
            QRectF(event.buttonDownPos(event.button()), event.pos())
        ).normalized()
        visible = self.viewRect()
        rect.setLeft(max(visible.left(), min(visible.right(), rect.left())))
        rect.setRight(max(visible.left(), min(visible.right(), rect.right())))
        rect.setTop(max(visible.top(), min(visible.bottom(), rect.top())))
        rect.setBottom(max(visible.top(), min(visible.bottom(), rect.bottom())))
        if self.interaction_mode == "time":
            rect.setTop(visible.top())
            rect.setBottom(visible.bottom())
        elif self.interaction_mode == "y":
            rect.setLeft(visible.left())
            rect.setRight(visible.right())
        if event.isFinish():
            self.rbScaleBox.hide()
            if rect.width() > 0 and rect.height() > 0:
                self.selectionFinished.emit((
                    self.interaction_mode, rect.left(), rect.right(), rect.top(), rect.bottom(),
                ))
        else:
            self.updateScaleBox(
                self.childGroup.mapToParent(rect.topLeft()), self.childGroup.mapToParent(rect.bottomRight()),
            )
        # Do not call RectMode's default handler: it would zoom both axes.


def mode_icon(mode, color=INK_2):
    pixmap = QPixmap(24, 24); pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = pg.mkPen(color, width=1.7); painter.setPen(pen); painter.setBrush(Qt.BrushStyle.NoBrush)
    if mode == "time":
        painter.drawLine(4, 4, 20, 4); painter.drawLine(4, 20, 20, 20)
        painter.drawLine(4, 4, 4, 20); painter.drawLine(20, 4, 20, 20)
        painter.drawLine(7, 4, 7, 20); painter.drawLine(17, 4, 17, 20)
    elif mode == "y":
        painter.drawLine(4, 4, 20, 4); painter.drawLine(4, 20, 20, 20)
        painter.drawLine(4, 4, 4, 20); painter.drawLine(20, 4, 20, 20)
        painter.drawLine(4, 7, 20, 7); painter.drawLine(4, 17, 20, 17)
    else:
        painter.drawRect(4, 4, 16, 16)
    painter.end(); return QIcon(pixmap)
PLOT_THEMES = {
    "深色高对比（推荐）": {
        "background": "#0D1110", "foreground": "#E7ECEA", "time": "#F4F7F6",
        "spectrum": "#F4F7F6", "blank": "#5CC6B8", "region": "#F1C47C",
    },
    "浅色": {
        "background": "#FFFFFF", "foreground": "#111514", "time": "#111514",
        "spectrum": "#111514", "blank": "#5A6561", "region": "#D97706",
    },
}

EXPORT_OPTION_GROUPS = (
    ("图片", (
        ("image_overview", "全局图"), ("image_time", "局部图"),
        ("image_spectrum", "频谱图"), ("image_combined", "全局—局部组合图"),
    )),
    ("CSV 数据", (
        ("feature_summary", "特征汇总总表 feature.csv"),
        ("raw_summary", "原始 I–T 数据总表 I-T_raw_data.csv"),
        ("individual_csv", "每条筛选信号的独立 CSV 子表"),
    )),
    ("会话与报告", (
        ("session_json", "会话文件 analysis_session.json"),
        ("html_report", "HTML 汇总报告 report.html"),
    )),
)


class FrequencyRangeDialog(QDialog):
    def __init__(self, minimum, maximum, parent=None):
        super().__init__(parent)
        self.setWindowTitle("频率显示范围")
        self.setMinimumWidth(340)
        install_dialog_fade(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14); layout.setSpacing(10)
        hint = QLabel("仅改变显示范围，保留完整频谱数据。"); hint.setObjectName("Muted")
        layout.addWidget(hint)
        form = QFormLayout()
        self.minimum_spin = QDoubleSpinBox()
        self.maximum_spin = QDoubleSpinBox()
        for spin, value in ((self.minimum_spin, minimum), (self.maximum_spin, maximum)):
            spin.setDecimals(3); spin.setRange(0, 1e12); spin.setSuffix(" Hz"); spin.setValue(value)
        form.addRow("起始频率", self.minimum_spin)
        form.addRow("终止频率", self.maximum_spin)
        layout.addLayout(form)
        note = QLabel("对数频率坐标不显示 0 Hz。"); note.setObjectName("Hint")
        layout.addWidget(note)
        self.reset_button = QPushButton("恢复 0–1000 Hz")
        self.reset_button.clicked.connect(self.reset_range)
        layout.addWidget(self.reset_button)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("确定")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def reset_range(self):
        self.minimum_spin.setValue(0); self.maximum_spin.setValue(1000)

    def frequency_range(self):
        return self.minimum_spin.value(), self.maximum_spin.value()

    def accept(self):
        minimum, maximum = self.frequency_range()
        if minimum >= maximum:
            QMessageBox.warning(self, "频率范围无效", "终止频率必须大于起始频率。")
            return
        super().accept()


class ExportOptionsDialog(QDialog):
    def __init__(self, defaults, region_count, parent=None):
        super().__init__(parent)
        self.setWindowTitle("选择导出内容")
        self.setMinimumWidth(470)
        install_dialog_fade(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14); layout.setSpacing(8)
        layout.addWidget(QLabel(f"将导出 {region_count} 条已保存信号。请选择需要生成的内容："))
        self.option_checks = {}
        for title, options in EXPORT_OPTION_GROUPS:
            group = QGroupBox(title); group_layout = QVBoxLayout(group)
            for key, label in options:
                check = QCheckBox(label); check.setChecked(bool(defaults.get(key, True)))
                self.option_checks[key] = check; group_layout.addWidget(check)
            layout.addWidget(group)
        choice_row = QHBoxLayout(); select_all = QPushButton("全选"); clear_all = QPushButton("取消全选")
        select_all.clicked.connect(lambda: self.set_all_checked(True)); clear_all.clicked.connect(lambda: self.set_all_checked(False))
        choice_row.addWidget(select_all); choice_row.addWidget(clear_all); choice_row.addStretch(1); layout.addLayout(choice_row)
        self.remember_check = QCheckBox("记住本次导出选项"); self.remember_check.setChecked(True)
        layout.addWidget(self.remember_check)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)

    def set_all_checked(self, checked):
        for check in self.option_checks.values(): check.setChecked(checked)

    def options(self):
        return {key: check.isChecked() for key, check in self.option_checks.items()}

    def accept(self):
        if not any(self.options().values()):
            QMessageBox.information(self, "选择导出内容", "请至少选择一项导出内容。")
            return
        super().accept()


class WorkerSignals(QObject):
    result = Signal(object)
    error = Signal(object)
    progress = Signal(str)


def safe_emit(signal, value):
    try:
        signal.emit(value)
    except RuntimeError:
        pass


class LoadWorker(QRunnable):
    def __init__(self, token, path, channel_key=None):
        super().__init__()
        self.token, self.path, self.channel_key = token, Path(path), channel_key
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            values, selected, channels = load_trace(self.path, self.channel_key)
            try:
                trace_noise = estimate_trace_noise(values)
            except MemoryError:
                trace_noise = None
            safe_emit(self.signals.result, {
                "token": self.token, "path": self.path, "values": values,
                "selected": selected, "channels": channels,
                "trace_noise": trace_noise,
            })
        except Exception:
            safe_emit(self.signals.error, {
                "token": self.token, "path": self.path, "details": traceback.format_exc(),
            })


class SpectrumWorker(QRunnable):
    def __init__(self, token, values, dt, mode, window, unit, interval):
        super().__init__()
        self.token, self.values, self.dt = token, values, dt
        self.mode, self.window, self.unit, self.interval = mode, window, unit, interval
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            frequency, spectrum, _ = compute_spectrum(self.values, self.dt, self.mode, self.window)
            safe_emit(self.signals.result, {
                "token": self.token, "frequency": frequency, "spectrum": spectrum,
                "y_unit": f"{self.unit}²/Hz" if self.mode == "功率谱密度 (Welch)" else self.unit,
                "peaks": dominant_peaks(frequency, spectrum), "interval": self.interval,
                "resolution": float(frequency[1] - frequency[0]) if len(frequency) > 1 else float("nan"),
            })
        except Exception:
            safe_emit(self.signals.error, traceback.format_exc())


class TdmsExportWorker(QRunnable):
    def __init__(self, files, destination):
        super().__init__()
        self.files, self.destination = tuple(files), Path(destination)
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            summary = export_tdms_files(
                self.files, self.destination,
                progress=lambda completed, total, name: safe_emit(
                    self.signals.progress, f"正在导出 {completed} / {total}：{name}",
                ),
            )
            safe_emit(self.signals.result, {"summary": summary, "destination": self.destination})
        except Exception as exc:
            safe_emit(self.signals.error, str(exc))


class BlankWorker(QRunnable):
    def __init__(self, token, folder, mode, window, limit=10):
        super().__init__()
        self.token, self.folder, self.limit = token, Path(folder), limit
        self.mode, self.window = mode, window
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            all_files = discover_tdms(self.folder)
            if not all_files:
                raise ValueError("空白文件夹中没有 TDMS 文件")
            count = min(self.limit, len(all_files))
            indices = np.unique(np.round(np.linspace(0, len(all_files) - 1, count)).astype(int))
            files = [all_files[i] for i in indices]
            spectra, units = [], []
            for number, path in enumerate(files, 1):
                safe_emit(self.signals.progress, f"空白参考：正在计算 {number}/{len(files)} — {path.name}")
                values, channel, _ = load_trace(path)
                frequency, spectrum, _ = compute_spectrum(values, channel.dt, self.mode, self.window)
                spectra.append((frequency, spectrum))
                units.append(channel.unit)
            frequency, median, q25, q75 = common_log_reference(spectra)
            safe_emit(self.signals.result, {
                "token": self.token, "frequency": frequency, "median": median,
                "q25": q25, "q75": q75, "files": [path.name for path in files],
                "mode": self.mode, "window": self.window,
                "y_unit": f"{units[0]}²/Hz" if self.mode == "功率谱密度 (Welch)" else units[0],
            })
        except Exception:
            safe_emit(self.signals.error, traceback.format_exc())


def make_plot(title, left_label, bottom_label, view_box=None):
    plot = pg.PlotWidget(background="white", viewBox=view_box or AutoFitViewBox())
    plot.setFrameShape(QFrame.NoFrame)
    if title:
        plot.setTitle(title, color="#111514", size="10pt")
    else:
        plot.setTitle(None)
    tick_font = QFont("Arial", 9)
    label_style = {"font-size": "10pt", "font-family": "Arial, Microsoft YaHei UI, sans-serif"}
    plot.setLabel("bottom", bottom_label, **label_style)
    plot.setLabel("left", left_label, **label_style)
    # Full 4-sided publication-grade plot frame (inward ticks on left/bottom, crisp borders on top/right)
    for side in ("top", "right"):
        plot.showAxis(side, True)
        axis = plot.getAxis(side)
        axis.setStyle(showValues=False, tickLength=0)
        axis.setWidth(2) if side == "right" else axis.setHeight(2)
    for side in ("left", "bottom"):
        axis = plot.getAxis(side)
        axis.enableAutoSIPrefix(False)
        axis.setTickFont(tick_font)
        axis.setStyle(tickLength=-6, tickTextOffset=8)
    plot.showGrid(x=True, y=True, alpha=0.12)
    plot.getPlotItem().setDownsampling(auto=True, mode="peak")
    plot.getPlotItem().setClipToView(True)
    return plot


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1500, 900)
        self.thread_pool = QThreadPool.globalInstance()
        self._file_key_cache = {}
        self._stats_cache = None
        self.files = []
        self.data_folder = None
        self.blank_folder = None
        self.session = None
        self.active_session_file = None
        self.current_path = None
        self.current_values = None
        self.current_channel = None
        self.current_channels = []
        self.unreadable_files = {}
        self.current_stats = {}
        self.trace_noise = None
        self.snr_lines = []
        self.snr_plot_items = []
        self.current_indices = (0, 0)
        self.last_spectrum = None
        self.frequency_min_hz, self.frequency_max_hz = 0.0, 1000.0
        self.blank_reference = None
        self.cache = OrderedDict()
        self.load_token = self.spectrum_token = self.blank_token = 0
        self.pending_region = None
        self.workers = set()
        self.tdms_export_worker = None
        self.plot_theme = dict(PLOT_THEMES["深色高对比（推荐）"])
        self.settings_path = app_data_dir() / "settings.json"
        self.settings = self._load_settings()
        set_language(self.settings.get("language", "zh_CN"))
        self.instrument_profile = InstrumentProfile.from_dict(self.settings.get("instrument_profile"))
        self.instrument_profile.apply()
        self.setAcceptDrops(True)
        self.fft_timer = QTimer(self)
        self.fft_timer.setSingleShot(True)
        self.fft_timer.timeout.connect(self.start_spectrum)
        self.session_timer = QTimer(self)
        self.session_timer.setSingleShot(True)
        self.session_timer.timeout.connect(self.save_session_now)
        self._ui_labels = []
        self._build_ui()
        self._load_theme()
        self.apply_plot_theme()
        if get_language() != "zh_CN":
            self.apply_language()
        self._restore_settings()

    def _load_settings(self):
        try:
            return json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_settings(self):
        try:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            self.settings_path.write_text(json.dumps(self.settings, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _restore_settings(self):
        geometry = self.settings.get("geometry")
        if geometry:
            try: self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii")))
            except Exception: pass
        self.workspace.restore(self.settings.get("workspace_layout"))
        last_session = self.settings.get("last_session_file", "")
        last_folder = self.settings.get("last_data_folder", "")
        if last_session and Path(last_session).is_file():
            QTimer.singleShot(0, lambda: self.open_session_path(Path(last_session), startup=True))
        elif last_folder and Path(last_folder).is_dir():
            QTimer.singleShot(0, lambda: self.open_data_folder(Path(last_folder)))

    def file_key(self, path):
        # Cached: this runs for every file on each autosave/status refresh, and
        # Path.resolve() touches the file system on every call.
        cache_key = (str(path), str(self.data_folder) if self.data_folder else "")
        cached = self._file_key_cache.get(cache_key)
        if cached is not None:
            return cached
        resolved = Path(path).resolve()
        key = resolved.name
        if self.data_folder:
            try: key = resolved.relative_to(Path(self.data_folder).resolve()).as_posix()
            except ValueError: pass
        if len(self._file_key_cache) > 50_000:
            self._file_key_cache.clear()
        self._file_key_cache[cache_key] = key
        return key

    @property
    def current_stats(self):
        """Statistics of the current selection, computed only when needed."""
        if self._stats_cache is None and self.current_values is not None:
            i0, i1 = self.current_indices
            self._stats_cache = trace_statistics(self.current_values[i0:i1])
        return self._stats_cache if self._stats_cache is not None else {}

    @current_stats.setter
    def current_stats(self, value):
        self._stats_cache = value or None

    def notify(self, message, timeout=4000, toast=None, kind="success"):
        """Status-bar message plus a short animated confirmation."""
        self.statusBar().showMessage(message, timeout)
        if hasattr(self, "toast"):
            self.toast.show_message(toast or message, kind)

    def _panel(self):
        frame = QFrame(); frame.setObjectName("Panel")
        layout = QVBoxLayout(frame); layout.setContentsMargins(10, 8, 10, 8); layout.setSpacing(4)
        return frame, layout

    def _build_ui(self):
        self.workspace = LayoutWorkspace()
        self.setCentralWidget(self.workspace)

        self.controls = self._build_controls()
        sidebar_card = QFrame(); sidebar_card.setObjectName("SidebarCard")
        sidebar_layout = QVBoxLayout(sidebar_card); sidebar_layout.setContentsMargins(10, 8, 10, 10); sidebar_layout.setSpacing(0)
        sidebar_layout.addWidget(self.controls, 1)
        overview_box, overview_layout = self._panel()
        self.overview_plot = make_plot(None, "电流 (nA)", "时间 (s)")
        self.overview_curve = self.overview_plot.plot(pen=pg.mkPen("#FFFFFF", width=0.9))
        self.region = pg.LinearRegionItem(values=(0, 10), movable=True)
        self.region.setZValue(10); self.overview_plot.addItem(self.region)
        self.region.sigRegionChanged.connect(self.on_region_changed); overview_layout.addWidget(self.overview_plot, 1)

        detail_box, detail_layout = self._panel()
        self.detail_view_box = SelectionViewBox()
        self.detail_plot = make_plot(None, "电流 (nA)", "时间 (s)", self.detail_view_box)
        self.detail_curve = self.detail_plot.plot(pen=pg.mkPen("#FFFFFF", width=0.85))
        self.detail_view_box.sigRangeChangedManually.connect(self.on_detail_range_changed)
        self.detail_view_box.selectionFinished.connect(self.on_detail_selection_finished)
        self.detail_view_box.zoomedOut.connect(self.limit_detail_zoom_out)
        self.detail_plot.setToolTip(tr("plot.detail_tip"))
        detail_header = QHBoxLayout(); detail_header.setContentsMargins(2, 0, 2, 0); detail_header.setSpacing(2)
        detail_header.addStretch(1)
        self.detail_mode_buttons = {}
        for mode, tip_key in (("time", "plot.mode_time"), ("y", "plot.mode_y"), ("xy", "plot.mode_xy")):
            tooltip = tr(tip_key)
            button = QToolButton(); button.setObjectName("ModeButton")
            button.setCheckable(True); button.setAutoExclusive(True); button.setIcon(mode_icon(mode))
            button.setIconSize(QSize(17, 17)); button.setToolTip(tooltip); button.setAccessibleName(tooltip)
            button.setProperty("mode", mode); button.clicked.connect(lambda _=False, value=mode: self.set_detail_mode(value))
            self.detail_mode_buttons[mode] = button; detail_header.addWidget(button)
        self.set_detail_mode("time")
        detail_layout.addLayout(detail_header); detail_layout.addWidget(self.detail_plot, 1)

        spectrum_box, spectrum_layout = self._panel()
        self.spectrum_info_label = QLabel("")
        self.spectrum_info_label.setObjectName("Muted")
        self.spectrum_plot = make_plot(None, tr("plot.amp_axis"), tr("plot.freq_axis"))
        spectrum_header = QHBoxLayout(); spectrum_header.setContentsMargins(2, 0, 2, 0); spectrum_header.setSpacing(4)
        self.spectrum_info_label.setWordWrap(False)
        spectrum_header.addWidget(self.spectrum_info_label, 1)
        self.frequency_range_button = QPushButton(tr("plot.freq_range_btn"))
        set_variant(self.frequency_range_button, "ghost")
        self.frequency_range_button.clicked.connect(self.edit_frequency_range)
        spectrum_header.addWidget(self.frequency_range_button)
        spectrum_layout.addLayout(spectrum_header); spectrum_layout.addWidget(self.spectrum_plot, 1)
        self.workspace.setup(sidebar_card, overview_box, detail_box, spectrum_box)

        self.welcome_view = WelcomeView(self)
        self.welcome_view.openFolderRequested.connect(self.choose_data_folder)
        self.welcome_view.openSessionRequested.connect(self.open_session_dialog)
        self.welcome_view.recentFolderSelected.connect(lambda folder: self.open_data_folder(Path(folder)))
        self.welcome_view.set_recent_folders(self.settings.get("recent_folders", []))
        self.workspace.set_welcome_widget(self.welcome_view)
        self.workspace.set_empty_state(True)

        self.toolbar_prev_button = QPushButton("←")
        self.toolbar_prev_button.setFixedWidth(32)
        self.toolbar_prev_button.setToolTip(tr("data.prev_file"))
        set_variant(self.toolbar_prev_button, "ghost")
        self.toolbar_prev_button.clicked.connect(self.previous_file)

        self.toolbar_file_combo = QComboBox()
        self.toolbar_file_combo.setMinimumWidth(140)
        self.toolbar_file_combo.setMaximumWidth(220)
        self.toolbar_file_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.toolbar_file_combo.setPlaceholderText(tr("data.no_files"))
        self.toolbar_file_combo.activated.connect(self.file_list.setCurrentRow)

        self.toolbar_next_button = QPushButton("→")
        self.toolbar_next_button.setFixedWidth(32)
        self.toolbar_next_button.setToolTip(tr("data.next_file"))
        set_variant(self.toolbar_next_button, "ghost")
        self.toolbar_next_button.clicked.connect(self.next_file)

        self.toolbar_file_pos_label = QLabel("0 / 0")
        self.toolbar_file_pos_label.setObjectName("Muted")

        self.toolbar_valid_button = QPushButton(tr("cluster.valid"))
        self.toolbar_invalid_button = QPushButton(tr("cluster.invalid"))
        for button, value, color, background in (
            (self.toolbar_valid_button, "有效", "#256C46", "#E5F3EB"),
            (self.toolbar_invalid_button, "无效", "#A33232", "#FBE9E7"),
        ):
            button.setCheckable(True)
            button.setEnabled(False)
            button.setStyleSheet(
                f"QPushButton:checked {{ color: {color}; background: {background}; border: 1px solid {color}; font-weight: 600; }}"
            )
            button.clicked.connect(lambda _=False, status=value: self.set_current_file_validity(status))

        self.workspace.toolbar.insertWidget(1, self.toolbar_prev_button)
        self.workspace.toolbar.insertWidget(2, self.toolbar_file_combo)
        self.workspace.toolbar.insertWidget(3, self.toolbar_next_button)
        self.workspace.toolbar.insertWidget(4, self.toolbar_file_pos_label)
        self.workspace.toolbar.insertWidget(5, self.toolbar_valid_button)
        self.workspace.toolbar.insertWidget(6, self.toolbar_invalid_button)

        self.tools_menu = QMenu(self)
        self.band_analysis_action = self.tools_menu.addAction(tr("toolbar.band_analysis"))
        self.band_analysis_action.setToolTip(tr("toolbar.band_analysis_tip"))
        self.band_analysis_action.triggered.connect(self.open_band_analysis)
        self.instrument_action = self.tools_menu.addAction(tr("toolbar.instrument"))
        self.instrument_action.setToolTip(tr("toolbar.instrument_tip"))
        self.instrument_action.triggered.connect(self.open_instrument_dialog)

        self.tools_menu_button = QPushButton("⋯")
        self.tools_menu_button.setFixedWidth(32)
        set_variant(self.tools_menu_button, "ghost")
        self.tools_menu_button.setToolTip("更多工具（25频带分析、仪器配置）")
        self.tools_menu_button.setMenu(self.tools_menu)
        self.workspace.toolbar.addWidget(self.tools_menu_button)

        self.theme_icon_button = QPushButton("☀")
        self.theme_icon_button.setFixedWidth(32)
        set_variant(self.theme_icon_button, "ghost")
        self.theme_icon_button.setToolTip("切换深色 / 浅色主题")
        self.theme_icon_button.clicked.connect(self.toggle_theme_mode)
        self.workspace.toolbar.addWidget(self.theme_icon_button)

        self.language_button = QPushButton("EN" if get_language() == "zh_CN" else "中文")
        set_variant(self.language_button, "ghost")
        self.language_button.setToolTip(tr("toolbar.language_tip"))
        self.language_button.clicked.connect(self.toggle_language)
        self.workspace.toolbar.addWidget(self.language_button)
        self.file_list.currentRowChanged.connect(self._sync_toolbar_file_nav)
        self._sync_toolbar_file_nav(-1)

        self.progress = QProgressBar(); self.progress.setObjectName("BusyBar")
        self.progress.setRange(0, 1); self.progress.setValue(0); self.progress.setTextVisible(False)
        self.progress.setFixedWidth(150); self.progress.setVisible(False)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().addPermanentWidget(self.progress, 0); self.statusBar().showMessage(tr("status.no_folder"))
        self.toast = Toast(self)

    def _build_controls(self):
        tabs = make_tab_widget()
        tabs.addTab(self._scroll_page(self._build_data_tab()), "数据与频谱")
        tabs.addTab(self._scroll_page(self._build_screening_tab()), "筛选记录")
        self.cluster_panel = ClusterPanel(self)
        tabs.addTab(self._scroll_page(self.cluster_panel), "自动寻簇")
        return tabs

    def _scroll_page(self, widget):
        area = QScrollArea(); area.setWidgetResizable(True); area.setFrameShape(QFrame.NoFrame); area.setWidget(widget)
        widget.setAutoFillBackground(False)
        area.viewport().setAutoFillBackground(False)
        return area

    def _add_form_row(self, form, key, field):
        label = QLabel(tr(key))
        self._ui_labels.append((label, key))
        form.addRow(label, field)

    def _folder_row(self, button_text, callback):
        widget = QWidget(); layout = QHBoxLayout(widget); layout.setContentsMargins(0, 0, 0, 0)
        line = QLineEdit(); line.setReadOnly(True)
        button = QPushButton(button_text); button.clicked.connect(callback)
        layout.addWidget(line, 1); layout.addWidget(button); return widget, line, button

    def _build_data_tab(self):
        tab = QWidget(); layout = QVBoxLayout(tab); layout.setContentsMargins(2, 8, 6, 8); layout.setSpacing(8)
        self.data_group = QGroupBox(tr("data.source_group")); form = QFormLayout(self.data_group)
        row, self.data_folder_edit, self.data_folder_btn = self._folder_row(tr("data.choose"), self.choose_data_folder); self._add_form_row(form, "data.folder", row)
        row, self.blank_folder_edit, self.blank_folder_btn = self._folder_row(tr("data.choose"), self.choose_blank_folder); self._add_form_row(form, "data.blank_folder", row)
        layout.addWidget(self.data_group)
        self.file_count_label = QLabel(tr("data.no_files")); layout.addWidget(self.file_count_label)
        self.file_list = QListWidget(); self.file_list.setMinimumHeight(105); self.file_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.file_list.currentRowChanged.connect(self.on_file_row_changed); layout.addWidget(self.file_list, 1)
        nav = QHBoxLayout(); self.prev_button = QPushButton(tr("data.prev_file")); self.next_button = QPushButton(tr("data.next_file"))
        self.prev_button.clicked.connect(self.previous_file); self.next_button.clicked.connect(self.next_file)
        nav.addWidget(self.prev_button); nav.addWidget(self.next_button); layout.addLayout(nav)

        self.time_group = QGroupBox(tr("data.time_group")); time_form = QFormLayout(self.time_group)
        self.time_unit_combo = SegmentedControl(["秒 (s)", "毫秒 (ms)"], ["s", "ms"])
        self.time_unit_combo.currentIndexChanged.connect(self.on_time_unit_changed); self._add_form_row(time_form, "data.time_unit", self.time_unit_combo)
        self.time_unit_combo.currentIndexChanged.connect(self.schedule_session_save)
        self.start_time_spin = QDoubleSpinBox(); self.end_time_spin = QDoubleSpinBox(); self.duration_time_spin = QDoubleSpinBox()
        for spin in (self.start_time_spin, self.end_time_spin, self.duration_time_spin):
            spin.setDecimals(9); spin.setRange(0.0, 1_000_000_000.0); spin.setKeyboardTracking(False); spin.setGroupSeparatorShown(True)
        self.start_time_spin.setToolTip(tr("data.start_tip"))
        self.end_time_spin.setToolTip(tr("data.end_tip"))
        self.duration_time_spin.setToolTip(tr("data.duration_tip"))
        self.start_time_spin.editingFinished.connect(lambda: self.apply_time_input("start"))
        self.end_time_spin.editingFinished.connect(lambda: self.apply_time_input("end"))
        self.duration_time_spin.editingFinished.connect(lambda: self.apply_time_input("duration"))
        self._add_form_row(time_form, "data.start", self.start_time_spin)
        self._add_form_row(time_form, "data.end", self.end_time_spin)
        self._add_form_row(time_form, "data.duration", self.duration_time_spin)
        layout.addWidget(self.time_group)
        layout.addWidget(self._build_snr_controls())

        self.settings_group = QGroupBox(tr("data.spectrum_group")); settings_form = QFormLayout(self.settings_group)
        self.channel_combo = QComboBox(); self.channel_combo.currentIndexChanged.connect(self.on_channel_changed); self._add_form_row(settings_form, "data.channel", self.channel_combo)
        self.fft_scope_combo = SegmentedControl(["局部框选区间", "完整文件"], [tr("data.fft_local"), tr("data.fft_full")])
        self.fft_scope_combo.currentIndexChanged.connect(self.schedule_spectrum); self._add_form_row(settings_form, "data.fft_scope", self.fft_scope_combo)
        self.fft_scope_combo.currentIndexChanged.connect(self.schedule_session_save)
        self.spectrum_mode_combo = SegmentedControl(["FFT 幅度谱", "功率谱密度 (Welch)"], ["FFT", "Welch"])
        self.spectrum_mode_combo.currentIndexChanged.connect(self.on_spectrum_setting_changed); self._add_form_row(settings_form, "data.spectrum_mode", self.spectrum_mode_combo)
        self.spectrum_mode_combo.currentIndexChanged.connect(self.schedule_session_save)
        self.window_combo = QComboBox(); self.window_combo.addItems(["Hann", "Hamming", "Blackman", "矩形窗"])
        self.window_combo.currentIndexChanged.connect(self.on_spectrum_setting_changed); self._add_form_row(settings_form, "data.window", self.window_combo)
        self.window_combo.currentIndexChanged.connect(self.schedule_session_save)
        self.log_x_check = QCheckBox(tr("data.log_x")); self.log_x_check.setChecked(False)
        self.log_y_check = QCheckBox(tr("data.log_y")); self.log_y_check.setChecked(False)
        self.log_x_check.toggled.connect(self.redraw_spectrum); self.log_y_check.toggled.connect(self.redraw_spectrum)
        self.log_x_check.toggled.connect(self.schedule_session_save); self.log_y_check.toggled.connect(self.schedule_session_save)
        axes = QWidget(); axes_layout = QHBoxLayout(axes); axes_layout.setContentsMargins(0, 0, 0, 0)
        axes_layout.addWidget(self.log_x_check); axes_layout.addWidget(self.log_y_check); self._add_form_row(settings_form, "data.axes", axes)
        self.blank_overlay_check = QCheckBox(tr("data.blank_overlay")); self.blank_overlay_check.setChecked(True)
        self.blank_overlay_check.toggled.connect(self.on_blank_overlay_changed); self._add_form_row(settings_form, "data.blank_ref", self.blank_overlay_check)
        self.blank_overlay_check.toggled.connect(self.schedule_session_save)
        layout.addWidget(self.settings_group)

        self.theme_toggle_button = QPushButton(tr("data.theme_toggle_show"))
        set_variant(self.theme_toggle_button, "ghost")
        self.theme_toggle_button.setCheckable(True)
        self.theme_toggle_button.setChecked(False)
        self.theme_toggle_button.setStyleSheet("QPushButton { text-align: left; padding: 3px 4px; }")
        self.theme_group = QGroupBox(tr("data.theme_group")); theme_form = QFormLayout(self.theme_group)
        self.theme_combo = QComboBox()
        for key in THEME_KEYS:
            self.theme_combo.addItem(THEME_EN[key] if get_language() == "en_US" else key, key)
        self.theme_combo.currentIndexChanged.connect(lambda _i: self.on_theme_changed(self.theme_combo.currentData() or self.theme_combo.currentText()))
        self._add_form_row(theme_form, "data.theme_preset", self.theme_combo)
        color_box = QWidget(); color_grid = QGridLayout(color_box); color_grid.setContentsMargins(0, 0, 0, 0); self.color_buttons = {}
        for index, (key, i18n_key) in enumerate((("background", "data.color_bg"), ("time", "data.color_time"), ("spectrum", "data.color_spectrum"), ("blank", "data.color_blank"))):
            button = QPushButton(tr(i18n_key)); button.setObjectName("Swatch")
            button.clicked.connect(lambda _=False, k=key: self.choose_color(k)); self.color_buttons[key] = button
            color_grid.addWidget(button, index // 2, index % 2)
        self._add_form_row(theme_form, "data.theme_custom_colors", color_box)
        self.grid_check = QCheckBox(tr("data.theme_grid_check"))
        self.grid_check.setChecked(bool(self.settings.get("plot_grid", True)))
        self._add_form_row(theme_form, "data.theme_grid", self.grid_check)
        self.line_width_spin = QDoubleSpinBox()
        self.line_width_spin.setRange(0.2, 5.0); self.line_width_spin.setDecimals(2)
        self.line_width_spin.setSingleStep(0.1); self.line_width_spin.setSuffix(" pt")
        self.line_width_spin.setKeyboardTracking(False)
        try:
            width = float(self.settings.get("plot_line_width_pt", 1.0))
            if not np.isfinite(width): width = 1.0
        except (TypeError, ValueError):
            width = 1.0
        self.line_width_spin.setValue(width)
        self.line_width_spin.setToolTip("统一调整总览、局部波形和频谱曲线的线宽（磅）")
        self._add_form_row(theme_form, "data.theme_line_width", self.line_width_spin)
        self.grid_check.toggled.connect(self.on_plot_style_changed)
        self.line_width_spin.valueChanged.connect(self.on_plot_style_changed)
        self.theme_group.hide()
        self.theme_toggle_button.toggled.connect(self._toggle_theme_section)
        layout.addWidget(self.theme_toggle_button)
        layout.addWidget(self.theme_group)

        export_row = QHBoxLayout(); self.export_csv_button = QPushButton(tr("data.export_csv")); self.export_image_button = QPushButton(tr("data.export_image"))
        self.export_combined_button = QPushButton(tr("data.export_combined"))
        self.export_csv_button.clicked.connect(self.export_local_csv); self.export_image_button.clicked.connect(self.export_current_images)
        self.export_combined_button.clicked.connect(self.export_combined_image)
        export_row.addWidget(self.export_csv_button); export_row.addWidget(self.export_image_button); export_row.addWidget(self.export_combined_button); layout.addLayout(export_row)
        self.peaks_label = QLabel(tr("data.peaks_waiting")); self.peaks_label.setWordWrap(True); self.peaks_label.setObjectName("Muted"); self.peaks_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.peaks_label); return tab

    def _toggle_theme_section(self, expanded: bool):
        self.theme_group.setVisible(expanded)
        self.theme_toggle_button.setText(tr("data.theme_toggle_hide") if expanded else tr("data.theme_toggle_show"))

    def _build_snr_controls(self):
        self.snr_group = QGroupBox(tr("data.snr_group"))
        form = QFormLayout(self.snr_group)
        presets = QWidget()
        row = QHBoxLayout(presets)
        row.setContentsMargins(0, 0, 0, 0)
        self.snr_3_check = QCheckBox("3× SNR")
        self.snr_5_check = QCheckBox("5× SNR")
        row.addWidget(self.snr_3_check)
        row.addWidget(self.snr_5_check)
        row.addStretch(1)
        form.addRow(presets)
        self.snr_custom_check = QCheckBox(tr("data.snr_custom"))
        self.snr_multiplier_spin = QDoubleSpinBox()
        self.snr_multiplier_spin.setDecimals(2)
        self.snr_multiplier_spin.setRange(0.01, 1000.0)
        self.snr_multiplier_spin.setValue(7.0)
        self.snr_multiplier_spin.setSingleStep(0.5)
        self.snr_multiplier_spin.setSuffix("× SNR")
        self.snr_multiplier_spin.setAccessibleName("自定义信噪比倍率")
        self.snr_multiplier_spin.setKeyboardTracking(False)
        self.snr_multiplier_spin.setEnabled(False)
        form.addRow(self.snr_custom_check, self.snr_multiplier_spin)
        self.snr_info_label = QLabel()
        self.snr_info_label.setWordWrap(True)
        self.snr_info_label.hide()
        form.addRow(self.snr_info_label)
        self.snr_group.setToolTip("阈值 = 基线 + 倍率 × 噪声 σ。基线和 σ 由当前完整通道的有效样本估计。")
        for control in (self.snr_3_check, self.snr_5_check, self.snr_custom_check):
            control.toggled.connect(self.on_snr_controls_changed)
        self.snr_multiplier_spin.valueChanged.connect(self.on_snr_controls_changed)
        return self.snr_group

    def _build_screening_tab(self):
        tab = QWidget(); layout = QVBoxLayout(tab); layout.setContentsMargins(2, 8, 6, 8); layout.setSpacing(8)
        self.session_group = QGroupBox(tr("screening.session_group")); session_layout = QVBoxLayout(self.session_group)
        self.session_status_label = QLabel(tr("screening.no_session")); self.session_status_label.setWordWrap(True)
        session_buttons = QHBoxLayout()
        self.save_progress_button = QPushButton(tr("screening.save_progress")); self.save_session_as_button = QPushButton(tr("screening.save_as"))
        self.open_session_button = QPushButton(tr("screening.open_session"))
        self.save_progress_button.clicked.connect(self.save_progress)
        self.save_session_as_button.clicked.connect(self.save_session_as); self.open_session_button.clicked.connect(self.open_session_dialog)
        session_buttons.addWidget(self.save_progress_button); session_buttons.addWidget(self.save_session_as_button); session_buttons.addWidget(self.open_session_button)
        session_layout.addWidget(self.session_status_label); session_layout.addLayout(session_buttons); layout.addWidget(self.session_group)
        self.mark_group = QGroupBox(tr("screening.current_file")); form = QFormLayout(self.mark_group)
        self.tag_combo = QComboBox()
        for tag in TAGS:
            self.tag_combo.addItem(TAG_EN[tag] if get_language() == "en_US" else tag, tag)
        self._add_form_row(form, "screening.tag", self.tag_combo)
        self.note_edit = QPlainTextEdit(); self.note_edit.setPlaceholderText(tr("screening.note_placeholder")); self.note_edit.setMaximumHeight(90); self._add_form_row(form, "screening.note", self.note_edit)
        self.tag_combo.currentTextChanged.connect(self.on_current_mark_edited); self.note_edit.textChanged.connect(self.on_current_mark_edited)
        save_row = QWidget(); save_layout = QHBoxLayout(save_row); save_layout.setContentsMargins(0, 0, 0, 0)
        self.save_mark_button = QPushButton(tr("screening.save_mark")); self.add_region_button = QPushButton(tr("screening.save_region"))
        set_variant(self.add_region_button, "primary")
        self.save_mark_button.clicked.connect(self.save_current_mark); self.add_region_button.clicked.connect(self.add_current_region)
        save_layout.addWidget(self.save_mark_button); save_layout.addWidget(self.add_region_button); form.addRow(save_row); layout.addWidget(self.mark_group)
        self.regions_heading_label = QLabel(tr("screening.saved_regions"))
        layout.addWidget(self.regions_heading_label)
        self.region_table = QTableWidget(0, 5); self.region_table.setHorizontalHeaderLabels([
            tr("screening.col_file"), tr("screening.col_start"), tr("screening.col_end"),
            tr("screening.col_tag"), tr("screening.col_note"),
        ])
        self.region_table.setSelectionBehavior(QAbstractItemView.SelectRows); self.region_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.region_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.region_table.doubleClicked.connect(self.jump_to_region); self.region_table.horizontalHeader().setStretchLastSection(True); layout.addWidget(self.region_table, 1)
        row = QHBoxLayout(); self.delete_region_button = QPushButton("删除选中区间")
        self.export_selected_button = QPushButton("导出选中信号…"); self.export_results_button = QPushButton("导出全部结果…")
        self.delete_region_button.clicked.connect(self.delete_selected_region)
        self.export_selected_button.clicked.connect(self.export_selected_results); self.export_results_button.clicked.connect(self.export_results)
        row.addWidget(self.delete_region_button); row.addWidget(self.export_selected_button); row.addWidget(self.export_results_button); layout.addLayout(row)
        self.dataset_button = QPushButton("制作机器学习数据集…")
        self.dataset_button.clicked.connect(self.open_dataset_dialog)
        layout.addWidget(self.dataset_button)
        self.region_table.setToolTip(tr("screening.hint"))
        return tab

    def open_dataset_dialog(self):
        dialog = DatasetDialog(self)
        dialog.exec()

    def time_display_scale(self):
        return 1000.0 if self.time_unit_combo.currentIndex() == 1 else 1.0

    def configure_time_inputs(self):
        if self.current_values is None or self.current_channel is None: return
        scale = self.time_display_scale()
        duration = max(0.0, (len(self.current_values) - 1) * self.current_channel.dt)
        step = max(self.current_channel.dt * scale, 1e-9)
        decimals = 6 if scale == 1000.0 else 9
        for spin in (self.start_time_spin, self.end_time_spin, self.duration_time_spin):
            spin.setDecimals(decimals); spin.setSingleStep(step); spin.setRange(0.0, duration * scale)
        minimum_width = min(duration, self.current_channel.dt * 16) * scale
        self.duration_time_spin.setMinimum(minimum_width)
        self.sync_time_inputs()

    def sync_time_inputs(self, start=None, end=None):
        if self.current_values is None or self.current_channel is None: return
        if start is None or end is None: start, end = sorted(self.region.getRegion())
        scale = self.time_display_scale()
        for spin in (self.start_time_spin, self.end_time_spin, self.duration_time_spin): spin.blockSignals(True)
        self.start_time_spin.setValue(start * scale); self.end_time_spin.setValue(end * scale)
        self.duration_time_spin.setValue(max(0.0, end - start) * scale)
        for spin in (self.start_time_spin, self.end_time_spin, self.duration_time_spin): spin.blockSignals(False)

    def on_time_unit_changed(self, _index):
        self.configure_time_inputs()

    def apply_time_input(self, source):
        if self.current_values is None or self.current_channel is None: return
        scale = self.time_display_scale(); total = max(0.0, (len(self.current_values) - 1) * self.current_channel.dt)
        minimum_width = min(total, self.current_channel.dt * 16)
        start, end = sorted(self.region.getRegion())
        if source == "start":
            new_start = min(max(0.0, self.start_time_spin.value() / scale), max(0.0, total - minimum_width))
            new_end = min(total, max(end, new_start + minimum_width))
        elif source == "end":
            new_end = min(total, max(minimum_width, self.end_time_spin.value() / scale))
            new_start = max(0.0, min(start, new_end - minimum_width))
        else:
            width = min(total, max(minimum_width, self.duration_time_spin.value() / scale))
            new_start, new_end = start, start + width
            if new_end > total: new_start, new_end = max(0.0, total - width), total
        self.region.setRegion((new_start, new_end))
        self.statusBar().showMessage(f"局部时间窗口：{new_start:.6g}–{new_end:.6g} s，宽度 {new_end - new_start:.6g} s", 3500)

    def choose_data_folder(self):
        start = self.settings.get("last_data_folder", str(Path.home()))
        folder = QFileDialog.getExistingDirectory(self, "选择 TDMS 数据文件夹", start)
        if folder:
            self.open_data_folder(Path(folder))

    def open_session_dialog(self):
        start = str(self.active_session_file or self.data_folder or Path.home())
        path, _ = QFileDialog.getOpenFileName(
            self, "打开处理会话", start,
            "TDMS 会话 (*.tdms-session.json *.json);;所有文件 (*)",
        )
        if path:
            self.open_session_path(Path(path))

    def open_session_path(self, path: Path, startup=False):
        try:
            state = load_session_file(path)
        except (OSError, ValueError) as exc:
            if startup:
                self.settings.pop("last_session_file", None); self._save_settings()
                last_folder = self.settings.get("last_data_folder", "")
                if last_folder and Path(last_folder).is_dir(): self.open_data_folder(Path(last_folder))
            else:
                QMessageBox.critical(self, "无法打开会话", str(exc))
            return
        folder = Path(state.get("data_folder", ""))
        try:
            folder_available = folder.is_dir() and bool(discover_tdms(folder))
        except OSError:
            folder_available = False
        if not folder_available:
            if startup:
                self.settings.pop("last_session_file", None); self._save_settings()
                last_folder = self.settings.get("last_data_folder", "")
                if last_folder and Path(last_folder).is_dir(): self.open_data_folder(Path(last_folder))
                return
            QMessageBox.information(self, "重新定位数据", "原数据文件夹不可用，请选择当前 TDMS 数据文件夹。")
            selected = QFileDialog.getExistingDirectory(self, "重新定位 TDMS 数据文件夹", str(path.parent))
            if not selected: return
            folder = Path(selected).resolve()
            try:
                if not discover_tdms(folder):
                    raise ValueError("所选文件夹中没有 TDMS 文件")
            except (OSError, ValueError) as exc:
                QMessageBox.critical(self, "无法定位数据", str(exc)); return
            state = normalize_session(state, folder)
        active_file = path if path.name.lower().endswith(".tdms-session.json") else None
        self.open_data_folder(folder, session_override=state, session_file=active_file)

    def save_progress(self):
        if not self.session:
            QMessageBox.information(self, "保存进度", "请先选择 TDMS 数据文件夹。")
            return
        if self.save_session_now():
            self.notify("处理进度已保存", 4000)

    def save_session_as(self):
        if not self.session or not self.data_folder:
            QMessageBox.information(self, "另存会话", "请先选择 TDMS 数据文件夹。")
            return
        default = Path(self.data_folder) / f"{self.session.get('session_name') or Path(self.data_folder).name}.tdms-session.json"
        path, _ = QFileDialog.getSaveFileName(self, "另存处理会话", str(default), "TDMS 会话 (*.tdms-session.json)")
        if not path: return
        if not path.lower().endswith(".tdms-session.json"):
            path += ".tdms-session.json"
        self.active_session_file = Path(path).resolve()
        self.session["session_name"] = self.active_session_file.name.removesuffix(".tdms-session.json")
        self.settings["last_session_file"] = str(self.active_session_file); self._save_settings()
        if self.save_session_now():
            QMessageBox.information(self, "会话已保存", f"处理会话已保存到：\n{self.active_session_file}")

    def choose_blank_folder(self):
        start = str(self.blank_folder or self.data_folder or Path.home())
        folder = QFileDialog.getExistingDirectory(self, "选择空白 TDMS 文件夹", start)
        if folder:
            self.blank_folder = Path(folder).resolve(); self.blank_folder_edit.setText(str(self.blank_folder))
            if self.session is not None:
                self.session["blank_folder"] = str(self.blank_folder); save_session(self.session)
            self.blank_reference = None
            if self.blank_overlay_check.isChecked(): self.start_blank_reference()

    def _apply_processing_controls(self):
        processing = (self.session or {}).get("processing", {})
        controls = (
            (self.time_unit_combo, "time_unit_index", 0, True),
            (self.fft_scope_combo, "fft_scope", "局部框选区间", False),
            (self.spectrum_mode_combo, "spectrum_mode", "FFT 幅度谱", False),
            (self.window_combo, "window", "Hann", False),
        )
        for control, key, fallback, by_index in controls:
            control.blockSignals(True)
            if by_index:
                control.setCurrentIndex(int(processing.get(key, fallback)))
            else:
                value = str(processing.get(key, fallback))
                if control.findText(value) >= 0: control.setCurrentText(value)
            control.blockSignals(False)
        for control, key, fallback in (
            (self.log_x_check, "log_x", False), (self.log_y_check, "log_y", False),
            (self.blank_overlay_check, "blank_overlay", True),
            (self.snr_3_check, "snr_3", False), (self.snr_5_check, "snr_5", False),
            (self.snr_custom_check, "snr_custom", False),
        ):
            control.blockSignals(True); control.setChecked(bool(processing.get(key, fallback))); control.blockSignals(False)
        try:
            multiplier = float(processing.get("snr_multiplier", 7.0))
            if not np.isfinite(multiplier):
                multiplier = 7.0
        except (TypeError, ValueError):
            multiplier = 7.0
        self.snr_multiplier_spin.blockSignals(True)
        self.snr_multiplier_spin.setValue(multiplier)
        self.snr_multiplier_spin.blockSignals(False)
        self.snr_multiplier_spin.setEnabled(self.snr_custom_check.isChecked())
        try:
            minimum = float(processing.get("frequency_min_hz", 0))
            maximum = float(processing.get("frequency_max_hz", 1000))
            if not (np.isfinite(minimum) and np.isfinite(maximum) and 0 <= minimum < maximum <= 1e12):
                raise ValueError("Invalid frequency range")
        except (TypeError, ValueError):
            minimum, maximum = 0.0, 1000.0
        self.frequency_min_hz, self.frequency_max_hz = minimum, maximum
        self.redraw_spectrum()

    def open_data_folder(self, folder: Path, session_override=None, session_file=None):
        try:
            files = discover_tdms(folder)
        except OSError as exc:
            QMessageBox.critical(self, "无法读取文件夹", str(exc)); return
        if not files:
            QMessageBox.warning(self, "没有数据", "所选文件夹中没有 .tdms 文件。"); return
        self.save_session_now()
        self.data_folder, self.files = folder.resolve(), files
        self.session = normalize_session(session_override, self.data_folder) if session_override else load_session(str(self.data_folder))
        self.active_session_file = Path(session_file).resolve() if session_file else None
        saved_blank = self.session.get("blank_folder", "")
        self.blank_folder = Path(saved_blank) if saved_blank and Path(saved_blank).is_dir() else None
        self.data_folder_edit.setText(str(self.data_folder)); self.blank_folder_edit.setText(str(self.blank_folder or ""))
        self.settings["last_data_folder"] = str(self.data_folder)
        recent = [f for f in self.settings.get("recent_folders", []) if f != str(self.data_folder)]
        recent.insert(0, str(self.data_folder))
        self.settings["recent_folders"] = recent[:5]
        if hasattr(self, "welcome_view"):
            self.welcome_view.set_recent_folders(self.settings["recent_folders"])
        self.workspace.set_empty_state(False)
        if self.active_session_file: self.settings["last_session_file"] = str(self.active_session_file)
        else: self.settings.pop("last_session_file", None)
        self._save_settings(); self._apply_processing_controls()
        self.load_token += 1
        self.cache.clear(); self.blank_reference = None; self.unreadable_files = {}
        self.current_path = None; self.current_values = None; self.current_channel = None; self.current_channels = []
        self.trace_noise = None
        self.current_indices = (0, 0); self.current_stats = {}; self.last_spectrum = None
        self.overview_curve.setData([], []); self.detail_curve.setData([], [])
        self.update_snr_lines()
        self.spectrum_plot.getPlotItem().clear(); self.peaks_label.setText(tr("data.peaks_waiting"))
        self.file_list.blockSignals(True); self.file_list.clear()
        for path in files:
            item = QListWidgetItem(); item.setData(Qt.UserRole, str(path)); self.file_list.addItem(item); self.update_file_item(item, path)
        self.file_list.blockSignals(False); self.file_count_label.setText(tr("data.file_count", count=len(files)))
        self._refresh_toolbar_files()
        self.cluster_panel.refresh_files()
        self.refresh_region_table()
        current_file = self.session.get("processing", {}).get("current_file", "")
        target_row = next((index for index, path in enumerate(files) if self.file_key(path) == current_file or path.name == current_file), 0)
        self.file_list.setCurrentRow(target_row); self.update_session_status()
        if self.session.pop("_recovered_from_backup", False):
            QMessageBox.warning(self, "会话已恢复", "主会话文件无法读取，程序已从 .bak 备份恢复处理进度。")
        if self.blank_folder and self.blank_overlay_check.isChecked(): self.start_blank_reference()

    def update_file_item(self, item, path):
        en = get_language() == "en_US"
        failure = self.unreadable_files.get(str(path.resolve()))
        if failure:
            item.setText(f"⚠  {path.name} [{'Unreadable' if en else '无法读取'}]")
            item.setForeground(QColor("#EF5350"))
            item.setToolTip(f"{path}\n{failure}")
            return
        marks = (self.session or {}).get("file_marks", {})
        tag = marks.get(self.file_key(path), marks.get(path.name, "未标记"))
        validity = self.file_validity(path)
        val_disp = {"有效": tr("cluster.validity_valid"), "无效": tr("cluster.validity_invalid"), "未判断": tr("cluster.validity_unmarked")}.get(validity, validity)
        tag_disp = TAG_EN.get(tag, tag) if en else tag
        suffix = f" [{val_disp}]" if validity in ("有效", "无效") else ""
        item.setText(f"{TAG_SYMBOLS.get(tag, '○')}  {path.name}{suffix}")
        item.setForeground(QColor(TAG_COLORS.get(tag, "#AAB2BD")))
        item.setToolTip(f"{path}\n{'Tag' if en else '标记'}: {tag_disp}\n{'Status' if en else '文件判定'}: {val_disp}")

    def file_validity(self, path):
        value = (self.session or {}).get("file_validity", {}).get(self.file_key(path), "未判断")
        return value if value in ("有效", "无效") else "未判断"

    def set_current_file_validity(self, validity):
        row = self.file_list.currentRow()
        if (validity not in ("有效", "无效") or self.session is None or self.cluster_panel.loading
                or not 0 <= row < len(self.files) or self.current_values is None):
            return
        path = self.files[row]
        if self.current_path != path or str(path.resolve()) in self.unreadable_files:
            return
        self.session.setdefault("file_validity", {})[self.file_key(path)] = validity
        self.update_file_item(self.file_list.item(row), path)
        self.cluster_panel.update_file_entry(row)
        self.cluster_panel.refresh_file_screening()
        self._sync_toolbar_file_nav(row)
        self.schedule_session_save()
        self.notify(f"{path.name} 已标为{validity}", 2500, kind="success" if validity == "有效" else "info")

    def export_valid_tdms(self):
        if self.tdms_export_worker is not None: return
        files = [path for path in self.files if self.file_validity(path) == "有效"]
        if not files:
            QMessageBox.information(self, "导出有效 TDMS", "请先将需要保留的文件标为有效。")
            return
        folder = QFileDialog.getExistingDirectory(self, "选择有效 TDMS 导出文件夹", str(self.data_folder))
        if not folder: return
        worker = TdmsExportWorker(files, Path(folder))
        self.tdms_export_worker = worker
        self.cluster_panel.refresh_file_screening()
        self.cluster_panel.file_export_status.setText(f"准备导出 {len(files)} 个 TDMS 文件…")
        self.cluster_panel.file_export_status.setToolTip("")
        self.cluster_panel.file_export_status.show()
        self.track_worker(worker)
        worker.signals.progress.connect(self.cluster_panel.file_export_status.setText)
        worker.signals.result.connect(self.on_tdms_export_finished)
        worker.signals.error.connect(self.on_tdms_export_error)
        self.thread_pool.start(worker)

    def on_tdms_export_finished(self, payload):
        self.tdms_export_worker = None
        self.cluster_panel.refresh_file_screening()
        summary, destination = payload["summary"], payload["destination"]
        message = f"导出完成：成功 {len(summary.copied)}｜跳过 {len(summary.skipped)}｜失败 {len(summary.errors)}"
        self.cluster_panel.file_export_status.setText(message)
        details = [f"跳过：{name}（目标已存在）" for name in summary.skipped] + summary.errors
        self.cluster_panel.file_export_status.setToolTip("\n".join([str(destination), *details]))
        if summary.errors:
            QMessageBox.warning(self, "TDMS 导出结果", f"{message}\n{destination}\n\n" + "\n".join(summary.errors[:10]))
        else:
            QMessageBox.information(self, "TDMS 导出结果", f"{message}\n{destination}")

    def on_tdms_export_error(self, details):
        self.tdms_export_worker = None
        self.cluster_panel.refresh_file_screening()
        self.cluster_panel.file_export_status.setText("导出失败")
        self.cluster_panel.file_export_status.setToolTip(details)
        QMessageBox.warning(self, "TDMS 导出失败", details)

    def on_file_row_changed(self, row):
        if 0 <= row < len(self.files):
            path = self.files[row]; key = self.file_key(path)
            processing = (self.session or {}).setdefault("processing", {})
            channel_key = processing.get("current_channel") if processing.get("current_file") == key else None
            self.load_current_file(path, channel_key)

    def load_current_file(self, path, channel_key=None):
        self.cluster_panel.loading = True
        self.cluster_panel.invalidate()
        self.load_token += 1; token = self.load_token
        cache_key = (str(path), channel_key or "AUTO")
        if cache_key in self.cache:
            result = dict(self.cache[cache_key]); result["token"] = token; QTimer.singleShot(0, lambda: self.on_trace_loaded(result)); return
        self.set_busy(True, f"正在读取 {path.name}…")
        worker = LoadWorker(token, path, channel_key)
        self.track_worker(worker)
        worker.signals.result.connect(self.on_trace_loaded); worker.signals.error.connect(self.on_trace_load_error)
        self.thread_pool.start(worker)

    def on_trace_load_error(self, payload):
        if not isinstance(payload, dict) or payload.get("token") != self.load_token:
            return
        path = Path(payload["path"])
        details = str(payload.get("details", ""))
        reason = ("文件内容不完整或已损坏。" if "Segment does not start" in details
                  else "文件无法读取。")
        self.unreadable_files[str(path.resolve())] = reason
        try:
            row = self.files.index(path)
        except ValueError:
            row = self.file_list.currentRow()
        if 0 <= row < self.file_list.count():
            self.update_file_item(self.file_list.item(row), path)
            self.cluster_panel.update_file_entry(row)
        self.cluster_panel.loading = False
        self.cluster_panel.invalidate()
        candidates = list(range(row + 1, len(self.files))) + list(range(0, max(row, 0)))
        next_row = next((index for index in candidates
                         if str(self.files[index].resolve()) not in self.unreadable_files), None)
        if next_row is None:
            self.set_busy(False, "当前文件夹中没有可读取的 TDMS 文件")
            return
        self.set_busy(True, f"{path.name} 无法读取，正在尝试下一文件…")
        self.file_list.setCurrentRow(next_row)

    def track_worker(self, worker):
        self.workers.add(worker)
        worker.signals.result.connect(lambda _=None, w=worker: self.workers.discard(w))
        worker.signals.error.connect(lambda _=None, w=worker: self.workers.discard(w))

    def _refresh_toolbar_files(self):
        self.toolbar_file_combo.blockSignals(True)
        self.toolbar_file_combo.clear()
        for path in self.files:
            self.toolbar_file_combo.addItem(path.name)
        self.toolbar_file_combo.blockSignals(False)
        self._sync_toolbar_file_nav(self.file_list.currentRow())

    def _sync_toolbar_file_nav(self, row=None):
        if row is None:
            row = self.file_list.currentRow()
        count = len(self.files)
        valid = 0 <= row < count
        self.toolbar_file_combo.blockSignals(True)
        self.toolbar_file_combo.setCurrentIndex(row if valid else -1)
        self.toolbar_file_combo.setEnabled(count > 0)
        self.toolbar_file_combo.blockSignals(False)
        self.toolbar_prev_button.setEnabled(valid and row > 0)
        self.toolbar_next_button.setEnabled(valid and row < count - 1)
        self.toolbar_file_pos_label.setText(f"{row + 1 if valid else 0} / {count}")
        path = self.files[row] if valid else None
        validity = self.file_validity(path) if path else "未判断"
        ready = (
            path is not None and self.session is not None and not self.cluster_panel.loading
            and self.current_path == path and self.current_values is not None
            and str(path.resolve()) not in self.unreadable_files
        )
        self.toolbar_valid_button.setEnabled(ready)
        self.toolbar_invalid_button.setEnabled(ready)
        self.toolbar_valid_button.setChecked(validity == "有效")
        self.toolbar_invalid_button.setChecked(validity == "无效")

    def on_trace_loaded(self, result):
        if result["token"] != self.load_token: return
        self.current_path = Path(result["path"]); self.current_values = result["values"]
        self.current_channel = result["selected"]; self.current_channels = result["channels"]
        self.trace_noise = result.get("trace_noise")
        self.cluster_panel.loaded()
        if self.session is not None:
            processing = self.session.setdefault("processing", {})
            processing["current_file"] = self.file_key(self.current_path); processing["current_channel"] = self.current_channel.key
            self.schedule_session_save()
        self.last_spectrum = None; self.peaks_label.setText("Top peaks: computing…" if get_language() == "en_US" else "主要峰：正在计算…")
        plot_item = self.spectrum_plot.getPlotItem(); plot_item.clear()
        canonical = dict(result); canonical.pop("token", None)
        self.cache[(str(self.current_path), self.current_channel.key)] = canonical; self.cache[(str(self.current_path), "AUTO")] = canonical
        while len(self.cache) > 6: self.cache.popitem(last=False)
        self.channel_combo.blockSignals(True); self.channel_combo.clear()
        for channel in self.current_channels:
            label = channel.label.replace(" 点", " pts") if get_language() == "en_US" else channel.label
            self.channel_combo.addItem(label, channel.key)
        index = next((i for i, channel in enumerate(self.current_channels) if channel.key == self.current_channel.key), 0)
        self.channel_combo.setCurrentIndex(index); self.channel_combo.blockSignals(False)
        self._update_y_axis_unit()
        x, y = minmax_envelope(self.current_values, self.current_channel.dt); self.overview_curve.setData(x, y)
        duration = max(0.0, (len(self.current_values) - 1) * self.current_channel.dt)
        self.overview_plot.setXRange(0, max(duration, 0.01), padding=0)
        self.region.setBounds((0.0, duration))
        self.configure_time_inputs()
        saved = self.session.get("view_ranges", {}).get(self.file_key(self.current_path))
        if self.pending_region is not None:
            region = self.pending_region; self.pending_region = None
        elif isinstance(saved, list) and len(saved) == 2:
            region = saved
        else:
            region = [0.0, min(10.0, duration)]
        self.region.setRegion((max(0, region[0]), min(duration, region[1])))
        self.load_current_mark()
        self.overview_plot.setXRange(0, duration, padding=0)
        msg = (
            f"Loaded {self.current_path.name} — {len(self.current_values):,} pts"
            if get_language() == "en_US"
            else f"已载入 {self.current_path.name} — {len(self.current_values):,} 点"
        )
        self.set_busy(False, msg)
        self.on_region_changed()
        self.update_snr_lines()
        self.workspace.set_empty_state(False)
        self._sync_toolbar_file_nav(self.file_list.currentRow())

    def on_channel_changed(self, index):
        if index >= 0 and self.current_path and self.current_channel:
            key = self.channel_combo.currentData()
            if key and key != self.current_channel.key: self.load_current_file(self.current_path, key)

    def on_snr_controls_changed(self, _value):
        self.snr_multiplier_spin.setEnabled(self.snr_custom_check.isChecked())
        self.update_snr_lines()
        self.schedule_session_save()

    def update_snr_lines(self):
        choices = (
            (self.snr_3_check, 3.0, "#D28A19"),
            (self.snr_5_check, 5.0, "#11968D"),
            (self.snr_custom_check, self.snr_multiplier_spin.value(), "#A56BD0"),
        )
        enabled = {}
        for control, multiplier, color in choices:
            if control.isChecked():
                enabled.setdefault(multiplier, color)
        for plot, item in self.snr_plot_items:
            plot.removeItem(item)
        self.snr_plot_items.clear()
        self.snr_lines.clear()
        self.snr_info_label.setVisible(bool(enabled))
        if not enabled:
            return
        en = get_language() == "en_US"
        if self.current_values is None:
            self.snr_info_label.setText("Waiting for signal" if en else "等待载入信号")
            return
        if self.trace_noise is None:
            self.snr_info_label.setText("Cannot estimate noise for this channel" if en else "当前通道无法估计有效噪声")
            return

        baseline, sigma = self.trace_noise
        unit = self.current_channel.unit
        self.snr_info_label.setText(
            f"Baseline {baseline:.6g} {unit}\nNoise σ {sigma:.6g} {unit}"
            if en else f"基线 {baseline:.6g} {unit}\n噪声 σ {sigma:.6g} {unit}"
        )
        for multiplier, color in sorted(enabled.items()):
            level = baseline + multiplier * sigma
            if np.isfinite(level):
                self.snr_lines.append((level, f"{multiplier:g}× SNR", color))
        if not self.snr_lines:
            self.snr_info_label.setText("阈值超出有效数值范围")
            return

        for plot in (self.overview_plot, self.detail_plot):
            for index, (level, label, color) in enumerate(self.snr_lines):
                line = pg.InfiniteLine(
                    pos=level, angle=0, pen=pg.mkPen(color, width=1.35, style=Qt.DashLine),
                    label=label, labelOpts={"position": (index + 1) / (len(self.snr_lines) + 1), "color": color},
                )
                line.setToolTip(f"{label} = {level:.6g} {unit}")
                line.setZValue(5)
                plot.addItem(line)
                self.snr_plot_items.append((plot, line))
            view = plot.getViewBox()
            if view.autoRangeEnabled()[1]:
                view.updateAutoRange()
            else:
                low, high = view.viewRange()[1]
                first_level, last_level = self.snr_lines[0][0], self.snr_lines[-1][0]
                if first_level <= low or last_level >= high:
                    padding = (max(high, last_level) - min(low, first_level)) * 0.05
                    bottom = first_level - padding if first_level <= low else low
                    top = last_level + padding if last_level >= high else high
                    plot.setYRange(bottom, top, padding=0)

    def set_detail_mode(self, mode):
        self.detail_view_box.set_interaction_mode(mode)
        for name, button in self.detail_mode_buttons.items():
            button.blockSignals(True); button.setChecked(name == mode); button.blockSignals(False)

    def on_detail_selection_finished(self, selection):
        if self.current_values is None or self.current_channel is None:
            return
        mode, left, right, top, bottom = selection
        current_y = self.detail_view_box.viewRange()[1]
        if mode in ("time", "xy"):
            duration = max(0.0, (len(self.current_values) - 1) * self.current_channel.dt)
            if duration <= 0:
                return
            start, end = sorted((float(left), float(right)))
            width = min(duration, max(16 * self.current_channel.dt, end - start))
            start = min(max(0.0, (start + end - width) / 2), duration - width)
            # Freeze the untouched axis before replacing the curve's data;
            # otherwise automatic Y scaling can change a time-only selection.
            if mode == "time":
                self.detail_plot.setYRange(*current_y, padding=0)
            self.region.setRegion((start, start + width))
        if mode in ("y", "xy") and bottom > top:
            self.detail_plot.setYRange(float(top), float(bottom), padding=0)

    def detail_amplitude_bounds(self, time_range):
        if self.current_values is None or self.current_channel is None:
            return None
        dt = self.current_channel.dt
        start, end = time_range
        first = max(0, int(np.floor(start / dt)))
        last = min(len(self.current_values), int(np.floor(end / dt)) + 1)
        values = self.current_values[first:last]
        values = values[np.isfinite(values)]
        if not len(values):
            return None
        low, high = float(values.min()), float(values.max())
        if self.snr_lines:
            low = min(low, self.snr_lines[0][0])
            high = max(high, self.snr_lines[-1][0])
        span = high - low
        # Flat traces still need a finite, useful display range, including zero signals.
        if span == 0:
            span = max(abs(low) * 0.01, 1e-12)
        return low - span * 0.2, high + span * 0.2

    def limit_detail_zoom_out(self, previous):
        view = self.detail_view_box
        bounds = self.detail_amplitude_bounds(view.viewRange()[0])
        if bounds is None:
            return
        low, high = bounds
        old_bounds = self.detail_amplitude_bounds(previous[0])
        old_width = previous[1][1] - previous[1][0]
        was_fitted = old_bounds is not None and old_width >= (old_bounds[1] - old_bounds[0]) * (1 - 1e-9)
        bottom, top = view.viewRange()[1]
        width = top - bottom
        if was_fitted or width >= high - low:
            bottom, top = low, high
        else:
            # Keep gradual zoom-out for an intentionally magnified vertical selection.
            bottom = min(max(bottom, low), high - width)
            top = bottom + width
        view.setYRange(bottom, top, padding=0)

    def on_detail_range_changed(self, axes):
        if not axes[0] or self.current_values is None or self.current_channel is None:
            return
        dt = self.current_channel.dt
        duration = (len(self.current_values) - 1) * dt
        if duration <= 0:
            return
        start, end = self.detail_plot.getViewBox().viewRange()[0]
        width = min(duration, max(min(duration, 16 * dt), end - start))
        start = min(max(0.0, (start + end - width) / 2), duration - width)
        end = start + width
        # Only manual view changes flow back to the overview. Programmatic
        # range updates in on_region_changed must not create a feedback loop.
        if not np.allclose(self.region.getRegion(), (start, end), rtol=0, atol=dt * 1e-7):
            self.region.setRegion((start, end))
        self.detail_plot.setXRange(start, end, padding=0)

    def on_region_changed(self):
        if self.current_values is None or self.current_channel is None: return
        start, end = sorted(self.region.getRegion()); dt = self.current_channel.dt
        i0 = max(0, min(len(self.current_values) - 1, int(np.floor(round(start / dt, 9)))))
        i1 = max(i0 + 1, min(len(self.current_values), int(np.ceil(round(end / dt, 9)))))
        if end >= (len(self.current_values) - 1) * dt:
            i1 = len(self.current_values)
        self.current_indices = (i0, i1); selected = self.current_values[i0:i1]
        self.sync_time_inputs(start, end)
        x, y = minmax_envelope(selected, dt, start_index=i0, max_bins=8000); self.detail_curve.setData(x, y)
        # Match the selection exactly so each drag keeps its width instead of
        # repeatedly adding plot padding or subtracting a sample interval.
        self.detail_plot.setXRange(start, max(start + dt, end), padding=0)
        # Statistics are only needed when a region is saved; compute them lazily
        # instead of on every drag event.
        self._stats_cache = None
        if self.session is not None and self.current_path:
            self.session.setdefault("view_ranges", {})[self.file_key(self.current_path)] = [float(start), float(end)]
            self.schedule_session_save()
        self.schedule_spectrum()

    def open_band_analysis(self):
        if self.current_values is None or self.current_channel is None:
            QMessageBox.information(self, "25频带分析", "请先加载数据并选择一个片段。")
            return
        i0, i1 = self.current_indices
        dt = self.current_channel.dt
        description = f"{self.current_path} | {i0*dt:.6f}–{i1*dt:.6f} s | {i1-i0:,} 点"
        try:
            dialog = BandViewDialog(self.current_values[i0:i1], dt, self.current_channel.unit, description, self)
        except ValueError as exc:
            QMessageBox.warning(self, "25频带分析", str(exc))
            return
        dialog.exec()
        dialog.deleteLater()

    def schedule_spectrum(self):
        if self.current_values is not None: self.fft_timer.start(350)

    def start_spectrum(self):
        if self.current_values is None or self.current_channel is None: return
        if self.fft_scope_combo.currentText() == "完整文件":
            values = self.current_values; interval = (0.0, (len(values) - 1) * self.current_channel.dt)
        else:
            i0, i1 = self.current_indices; values = self.current_values[i0:i1]
            interval = (i0 * self.current_channel.dt, (i1 - 1) * self.current_channel.dt)
        if len(values) < 16:
            self.spectrum_info_label.setText(
                "Selection has fewer than 16 samples." if get_language() == "en_US" else "选中区间少于 16 个点，请扩大时间范围。"
            )
            return
        self.spectrum_token += 1; token = self.spectrum_token
        self.spectrum_info_label.setText(
            "Computing spectrum…" if get_language() == "en_US" else f"正在计算 {self.fft_scope_combo.currentText()}频谱…"
        )
        worker = SpectrumWorker(token, values, self.current_channel.dt, self.spectrum_mode_combo.currentText(), self.window_combo.currentText(), self.current_channel.unit, interval)
        self.track_worker(worker)
        worker.signals.result.connect(self.on_spectrum_result); worker.signals.error.connect(self.on_worker_error); self.thread_pool.start(worker)

    def on_spectrum_result(self, result):
        if result["token"] != self.spectrum_token: return
        self.last_spectrum = result
        start, end = result["interval"]
        self.spectrum_info_label.setText(f"Δf {result['resolution']:.4g} Hz")
        self.spectrum_info_label.setToolTip(
            f"{self.fft_scope_combo.currentText()}：{start:.5f}–{end:.5f} s\n"
            f"频率分辨率 {result['resolution']:.5g} Hz｜奈奎斯特频率 {result['frequency'][-1]:.5g} Hz"
        )
        self.update_peak_summary(); self.redraw_spectrum()

    def update_peak_summary(self):
        en = get_language() == "en_US"
        if not self.last_spectrum:
            self.peaks_label.setText(tr("data.peaks_waiting")); return
        reference = self.blank_reference if self.blank_overlay_check.isChecked() else None
        parts = []
        for frequency, amplitude in self.last_spectrum["peaks"][:6]:
            text = f"{frequency:.4g} Hz ({amplitude:.3g})"
            if reference and reference["frequency"][0] <= frequency <= reference["frequency"][-1]:
                baseline = float(np.exp(np.interp(np.log(frequency), np.log(reference["frequency"]), np.log(reference["median"]))))
                if baseline > 0:
                    text += f", blank×{amplitude / baseline:.2g}" if en else f"，空白×{amplitude / baseline:.2g}"
            if abs(frequency / 50 - round(frequency / 50)) < 0.015:
                text += " [50 Hz?]" if en else " [疑似工频]"
            parts.append(text)
        prefix = "Top peaks: " if en else "主要峰："
        sep = "; " if en else "；"
        empty = "None" if en else "未找到"
        self.peaks_label.setText(prefix + (sep.join(parts) or empty))

    def edit_frequency_range(self):
        dialog = FrequencyRangeDialog(self.frequency_min_hz, self.frequency_max_hz, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.frequency_min_hz, self.frequency_max_hz = dialog.frequency_range()
            self.redraw_spectrum()
            self.schedule_session_save()

    def redraw_spectrum(self, *_):
        item = self.spectrum_plot.getPlotItem(); item.clear()
        if item.legend is not None:
            item.legend.scene().removeItem(item.legend); item.legend = None
        show_blank = bool(self.blank_overlay_check.isChecked() and self.blank_reference)
        if show_blank:
            self.spectrum_plot.addLegend(offset=(10, 10), labelTextColor=self.plot_theme["foreground"])
        log_x, log_y = self.log_x_check.isChecked(), self.log_y_check.isChecked()
        self.spectrum_plot.setLogMode(x=log_x, y=log_y)
        minimum, maximum = self.frequency_min_hz, self.frequency_max_hz
        self.frequency_range_button.setToolTip(f"当前范围：{minimum:g}–{maximum:g} Hz")

        def range_mask(frequency):
            return np.isfinite(frequency) & (frequency >= minimum) & (frequency <= maximum) & ((frequency > 0) if log_x else True)

        label_style = {"font-size": "10pt", "font-family": "Arial, Microsoft YaHei UI, sans-serif"}
        if self.last_spectrum:
            mask = range_mask(self.last_spectrum["frequency"])
            f, y = display_spectrum(self.last_spectrum["frequency"][mask], self.last_spectrum["spectrum"][mask], log_x=log_x, log_y=log_y)
            self.spectrum_plot.plot(
                f, y,
                pen=pg.mkPen(self.plot_theme["spectrum"], width=self.plot_line_width()),
                name=("当前" if show_blank else None),
            )
            y_kind = "PSD" if "Welch" in self.spectrum_mode_combo.currentText() else ("Amplitude" if get_language() == "en_US" else "幅值")
            y_unit = self.last_spectrum.get("y_unit", "")
            self.spectrum_plot.setLabel("left", f"{y_kind} ({y_unit})" if y_unit else y_kind, **label_style)
        if show_blank:
            ref = self.blank_reference; color = QColor(self.plot_theme["blank"])
            mask = range_mask(ref["frequency"])
            low = self.spectrum_plot.plot(ref["frequency"][mask], ref["q25"][mask], pen=pg.mkPen(color, width=self.plot_line_width()))
            high = self.spectrum_plot.plot(ref["frequency"][mask], ref["q75"][mask], pen=pg.mkPen(color, width=self.plot_line_width()))
            fill = QColor(color); fill.setAlpha(42); self.spectrum_plot.addItem(pg.FillBetweenItem(low, high, brush=fill))
            self.spectrum_plot.plot(ref["frequency"][mask], ref["median"][mask], pen=pg.mkPen(color, width=self.plot_line_width()), name="空白中位数")
        if log_x:
            # Zero has no logarithm; use a positive display floor without changing the saved range.
            minimum = minimum if minimum > 0 else maximum / 1000
            minimum, maximum = np.log10(minimum), np.log10(maximum)
        self.spectrum_plot.setXRange(minimum, maximum, padding=0)
        self.spectrum_plot.enableAutoRange(axis="y", enable=True)

    def on_spectrum_setting_changed(self):
        self.last_spectrum = None; self.blank_reference = None; self.schedule_spectrum()
        if self.blank_overlay_check.isChecked() and self.blank_folder: self.start_blank_reference()

    def on_blank_overlay_changed(self, checked):
        if checked and self.blank_folder and self.blank_reference is None: self.start_blank_reference()
        else: self.update_peak_summary(); self.redraw_spectrum()

    def start_blank_reference(self):
        if not self.blank_folder: return
        self.blank_token += 1; worker = BlankWorker(self.blank_token, self.blank_folder, self.spectrum_mode_combo.currentText(), self.window_combo.currentText(), limit=10)
        self.track_worker(worker)
        worker.signals.progress.connect(lambda message: self.statusBar().showMessage(message))
        worker.signals.result.connect(self.on_blank_result); worker.signals.error.connect(self.on_worker_error); self.thread_pool.start(worker)

    def on_blank_result(self, result):
        if result["token"] != self.blank_token: return
        self.blank_reference = result; self.progress.setRange(0, 1); self.progress.setValue(1)
        self.statusBar().showMessage(f"空白参考已完成：均匀抽取 {len(result['files'])} 个文件", 7000)
        self.update_peak_summary(); self.redraw_spectrum()

    def _current_tag_key(self):
        return self.tag_combo.currentData() or self.tag_combo.currentText()

    def _set_tag_key(self, tag):
        idx = self.tag_combo.findData(tag)
        if idx >= 0:
            self.tag_combo.setCurrentIndex(idx)
        else:
            self.tag_combo.setCurrentText(tag)

    def load_current_mark(self):
        if not self.session or not self.current_path: return
        key = self.file_key(self.current_path)
        self.tag_combo.blockSignals(True); self.note_edit.blockSignals(True)
        self._set_tag_key(self.session.get("file_marks", {}).get(key, self.session.get("file_marks", {}).get(self.current_path.name, "未标记")))
        self.note_edit.setPlainText(self.session.get("file_notes", {}).get(key, self.session.get("file_notes", {}).get(self.current_path.name, "")))
        self.tag_combo.blockSignals(False); self.note_edit.blockSignals(False)

    def on_current_mark_edited(self, *_):
        if not self.session or not self.current_path: return
        key = self.file_key(self.current_path)
        self.session.setdefault("file_marks", {})[key] = self._current_tag_key()
        self.session.setdefault("file_notes", {})[key] = self.note_edit.toPlainText().strip()
        row = self.file_list.currentRow()
        if 0 <= row < len(self.files): self.update_file_item(self.file_list.item(row), self.current_path)
        self.schedule_session_save(); self.update_session_status(pending=True)

    def save_current_mark(self, silent=False):
        if not self.session or not self.current_path: return
        self.on_current_mark_edited()
        self.save_session_now()
        if not silent:
            msg = (
                f"Saved: {self.current_path.name} → {self.tag_combo.currentText()}"
                if get_language() == "en_US"
                else f"已保存：{self.current_path.name} → {self.tag_combo.currentText()}"
            )
            self.notify(msg, 3500)

    def quick_tag(self, tag):
        self._set_tag_key(tag); self.save_current_mark()

    def add_current_region(self):
        if not self.session or not self.current_path or self.current_values is None: return
        i0, i1 = self.current_indices; tag = self._current_tag_key()
        if tag == "未标记": tag = "候选"; self._set_tag_key(tag)
        self.save_current_mark(silent=True)
        region_id = uuid.uuid4().hex[:12]
        snapshot_folder = snapshots_dir(str(self.data_folder))
        overview_path = snapshot_folder / f"{region_id}_overview.png"
        detail_path = snapshot_folder / f"{region_id}_time.png"; spectrum_path = snapshot_folder / f"{region_id}_spectrum.png"
        combined_path = snapshot_folder / f"{region_id}_combined.png"
        record = {
            "id": region_id, "file": self.file_key(self.current_path), "file_name": self.current_path.name,
            "channel": self.current_channel.key, "start_s": float(i0 * self.current_channel.dt),
            "end_s": float((i1 - 1) * self.current_channel.dt), "tag": tag,
            "start_index": i0, "end_index_exclusive": i1, "current_unit": self.current_channel.unit,
            "note": self.note_edit.toPlainText().strip(), "statistics": self.current_stats,
            "peaks": self.last_spectrum["peaks"] if self.last_spectrum else [],
            "spectrum_mode": self.spectrum_mode_combo.currentText(), "window": self.window_combo.currentText(),
            "overview_snapshot": str(overview_path), "time_snapshot": str(detail_path),
            "spectrum_snapshot": str(spectrum_path), "combined_snapshot": str(combined_path),
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        if self.cluster_panel.result is not None:
            result = self.cluster_panel.result
            record["cluster_detection"] = {
                "parameters": dict(result["parameters"]), "baseline": result["baseline"],
                "kernel": dict(result["kernel"]), "analysis_start_index": result["offset"],
                "analysis_end_index_exclusive": result["end_index_exclusive"],
                "manually_reviewed": True,
            }
        self.export_plot_pixmap("overview").save(str(overview_path), "PNG")
        self.export_plot_pixmap("time").save(str(detail_path), "PNG"); self.export_plot_pixmap("spectrum").save(str(spectrum_path), "PNG")
        self.combined_plot_pixmap(record).save(str(combined_path), "PNG")
        self.session.setdefault("regions", []).append(record)
        self.save_session_now(); self.refresh_region_table()
        self.notify(f"已保存候选区间：{record['start_s']:.4f}–{record['end_s']:.4f} s", 5000)

    def refresh_region_table(self):
        regions = (self.session or {}).get("regions", []); self.region_table.setRowCount(len(regions))
        for row, region in enumerate(regions):
            values = (region.get("file_name", Path(region.get("file", "")).name), f"{region.get('start_s', 0):.5f}", f"{region.get('end_s', 0):.5f}", region.get("tag", ""), region.get("note", ""))
            for col, value in enumerate(values):
                item = QTableWidgetItem(str(value)); item.setData(Qt.UserRole, region.get("id")); self.region_table.setItem(row, col, item)
        self.region_table.resizeColumnsToContents()

    def jump_to_region(self, index):
        row = index.row() if hasattr(index, "row") else int(index)
        item = self.region_table.item(row, 0)
        if not item or not self.session: return
        region = next((r for r in self.session.get("regions", []) if r.get("id") == item.data(Qt.UserRole)), None)
        if not region: return
        file_index = next((i for i, path in enumerate(self.files) if self.file_key(path) == region.get("file") or path.name == region.get("file_name")), -1)
        if file_index < 0: return
        selected = (float(region["start_s"]), float(region["end_s"]))
        if file_index == self.file_list.currentRow() and self.current_path == self.files[file_index]:
            self.region.setRegion(selected)
        else:
            self.pending_region = selected
            if file_index == self.file_list.currentRow(): self.load_current_file(self.files[file_index])
            else: self.file_list.setCurrentRow(file_index)

    def selected_region_ids(self):
        if not self.region_table.selectionModel(): return []
        rows = sorted({index.row() for index in self.region_table.selectionModel().selectedRows()})
        return [
            self.region_table.item(row, 0).data(Qt.UserRole)
            for row in rows if self.region_table.item(row, 0)
        ]

    def delete_selected_region(self):
        if not self.session: return
        region_ids = set(self.selected_region_ids())
        if not region_ids:
            QMessageBox.information(self, "删除区间", "请先在区间表中选择一条或多条记录。")
            return
        prompt = f"确定删除选中的 {len(region_ids)} 条筛选记录吗？原始 TDMS 不会受影响。"
        if QMessageBox.question(self, "批量删除区间", prompt) != QMessageBox.Yes: return
        self.session["regions"] = [region for region in self.session.get("regions", []) if region.get("id") not in region_ids]
        self.save_session_now(); self.refresh_region_table()

    def export_local_csv(self):
        if self.current_values is None or self.current_path is None: return
        default = str(self.current_path.with_name(f"{self.current_path.stem}_selected.csv"))
        path, _ = QFileDialog.getSaveFileName(self, "导出局部数据", default, "CSV 文件 (*.csv)")
        if not path: return
        i0, i1 = self.current_indices; values = self.current_values[i0:i1]
        with open(path, "w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle); writer.writerow(["time_s", f"signal_{self.current_channel.unit}"])
            # Same values as the former per-row loop, written by csv's C loop.
            times = (np.arange(i0, i0 + len(values), dtype=np.float64) * self.current_channel.dt).tolist()
            writer.writerows(zip(times, np.asarray(values, dtype=np.float64).tolist()))
        self.notify(f"已导出 {len(values):,} 点：{path}", 6000, toast=f"已导出 {len(values):,} 点 CSV")

    def export_plot_pixmap(self, kind):
        if kind == "spectrum":
            unit = self.last_spectrum.get("y_unit", "") if self.last_spectrum else ""
            label = "PSD" if "Welch" in self.spectrum_mode_combo.currentText() else "Amplitude"
            return figure_pixmap(self.spectrum_plot, xlabel="Frequency (Hz)",
                                 ylabel=f"{label} ({unit})" if unit else label,
                                 log_x=self.log_x_check.isChecked(), log_y=self.log_y_check.isChecked())
        unit = getattr(self.current_channel, "unit", "")
        label = "Current"
        return figure_pixmap(self.overview_plot if kind == "overview" else self.detail_plot,
                             xlabel="Time (s)", ylabel=f"{label} ({unit})" if unit else label,
                             threshold_lines=self.snr_lines)

    def combined_plot_pixmap(self, region=None):
        if region is None:
            i0, i1 = self.current_indices
            region = {
                "file_name": self.current_path.name if self.current_path else "signal.tdms",
                "channel": self.current_channel.key if self.current_channel else "",
                "start_s": i0 * self.current_channel.dt if self.current_channel else 0.0,
                "end_s": (i1 - 1) * self.current_channel.dt if self.current_channel and i1 else 0.0,
                "note": self.note_edit.toPlainText().strip(),
            }
        overview = self.export_plot_pixmap("overview"); detail = self.export_plot_pixmap("time")
        target_width = max(900, overview.width(), detail.width())
        content_width = target_width - 48
        overview = overview.scaledToWidth(content_width, Qt.SmoothTransformation)
        detail = detail.scaledToWidth(content_width, Qt.SmoothTransformation)
        title_height, panel_height, gap, padding = 82, 34, 18, 24
        total_height = title_height + panel_height + overview.height() + gap + panel_height + detail.height() + padding
        canvas = QPixmap(target_width, total_height); canvas.fill(QColor("white"))
        painter = QPainter(canvas); foreground = QColor("black"); accent = QColor("black")
        painter.setPen(foreground); painter.setFont(QFont("Microsoft YaHei UI", 16, QFont.DemiBold))
        painter.drawText(QRect(padding, 8, content_width, 30), Qt.AlignCenter, "I–T 信号全局—局部组合图")
        metadata = (
            f"{region.get('file_name', '')}  ·  {region.get('channel', '')}  ·  "
            f"选区 {float(region.get('start_s', 0)):.5f}–{float(region.get('end_s', 0)):.5f} s  ·  "
            f"备注：{region.get('note') or '无备注'}"
        )
        painter.setFont(QFont("Microsoft YaHei UI", 9)); metadata = painter.fontMetrics().elidedText(metadata, Qt.ElideRight, content_width)
        painter.drawText(QRect(padding, 42, content_width, 25), Qt.AlignCenter, metadata)
        y = title_height; painter.setPen(accent); painter.setFont(QFont("Microsoft YaHei UI", 11, QFont.DemiBold))
        painter.drawText(QRect(padding, y, content_width, panel_height), Qt.AlignLeft | Qt.AlignVCenter, "A  全局 I–T 信号")
        y += panel_height; painter.drawPixmap(padding, y, overview); y += overview.height() + gap
        painter.drawText(QRect(padding, y, content_width, panel_height), Qt.AlignLeft | Qt.AlignVCenter, "B  选区局部放大")
        y += panel_height; painter.drawPixmap(padding, y, detail); painter.end()
        return canvas

    def export_combined_image(self):
        if self.current_path is None or self.current_channel is None: return
        folder = QFileDialog.getExistingDirectory(self, "选择组合图导出文件夹", str(self.data_folder))
        if not folder: return
        i0, i1 = self.current_indices
        region = {
            "file_name": self.current_path.name, "channel": self.current_channel.key,
            "start_s": i0 * self.current_channel.dt, "end_s": (i1 - 1) * self.current_channel.dt,
            "note": self.note_edit.toPlainText().strip(),
        }
        output = Path(folder); basename = unique_export_basename(output, region_export_basename(region), ("combined",))
        path = output / f"{basename}_combined.png"
        self.combined_plot_pixmap(region).save(str(path), "PNG")
        self.notify(f"全局—局部组合图已导出：{path}", 6000, toast="组合图已导出")

    def export_current_images(self):
        if self.current_path is None: return
        folder = QFileDialog.getExistingDirectory(self, "选择图像导出文件夹", str(self.data_folder))
        if not folder: return
        i0, i1 = self.current_indices
        output = Path(folder)
        export_region = {
            "file_name": self.current_path.name,
            "channel": self.current_channel.key,
            "start_s": i0 * self.current_channel.dt,
            "end_s": (i1 - 1) * self.current_channel.dt,
            "note": self.note_edit.toPlainText().strip(),
        }
        basename = unique_export_basename(
            output, region_export_basename(export_region), ("overview", "time", "spectrum", "combined")
        )
        self.export_plot_pixmap("overview").save(str(output / f"{basename}_overview.png"), "PNG")
        self.export_plot_pixmap("time").save(str(output / f"{basename}_time.png"), "PNG")
        self.export_plot_pixmap("spectrum").save(str(output / f"{basename}_spectrum.png"), "PNG")
        self.combined_plot_pixmap(export_region).save(str(output / f"{basename}_combined.png"), "PNG")
        self.notify(f"当前图像及组合图已导出到 {output}", 6000, toast="当前图像及组合图已导出")

    def export_results(self):
        regions = list((self.session or {}).get("regions", []))
        self._export_regions(regions, selected_only=False)

    def export_selected_results(self):
        if not self.session: return
        region_ids = set(self.selected_region_ids())
        if not region_ids:
            QMessageBox.information(self, "导出选中信号", "请先在区间表中选择一条或多条记录。")
            return
        regions = [region for region in self.session.get("regions", []) if region.get("id") in region_ids]
        self._export_regions(regions, selected_only=True)

    def _export_session_state(self, regions, selected_only):
        state = dict(self.session)
        state["regions"] = regions
        if not selected_only:
            return state
        file_keys = {region.get("file") for region in regions}
        file_names = {region.get("file_name") for region in regions}
        for key in ("file_marks", "file_validity", "file_notes"):
            state[key] = {
                file_name: value for file_name, value in self.session.get(key, {}).items()
                if file_name in file_keys or Path(file_name).name in file_names
            }
        return state

    def _snapshot_source(self, region, key):
        source = Path(region.get(key, ""))
        if not source.is_file() and source.name:
            portable_source = snapshots_dir(str(self.data_folder)) / source.name
            if portable_source.is_file():
                source = portable_source
            else:
                source = next(
                    (path for path in (app_data_dir() / "snapshots").glob(f"*/{source.name}") if path.is_file()),
                    source,
                )
        return source if source.is_file() else None

    def _unique_result_folder(self, parent, prefix):
        base = parent / f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}"
        candidate = base
        number = 2
        while candidate.exists():
            candidate = parent / f"{base.name}_{number}"
            number += 1
        return candidate

    def _choose_export_options(self, region_count):
        defaults = dict(DEFAULT_EXPORT_OPTIONS)
        saved = self.settings.get("export_options", {})
        if isinstance(saved, dict): defaults.update(saved)
        dialog = ExportOptionsDialog(defaults, region_count, self)
        if dialog.exec() != QDialog.Accepted: return None
        options = dialog.options()
        if dialog.remember_check.isChecked():
            self.settings["export_options"] = options; self._save_settings()
        return options

    def _write_html_report(self, path, regions, title):
        rows = []
        for region in regions:
            peaks = ", ".join(f"{f:.5g} Hz" for f, _ in region.get("peaks", [])[:5])
            rows.append(f"<tr><td>{html.escape(region.get('file_name', ''))}</td><td>{region.get('start_s', 0):.5f}–{region.get('end_s', 0):.5f}</td><td>{html.escape(region.get('tag', ''))}</td><td>{html.escape(peaks)}</td><td>{html.escape(region.get('note', ''))}</td></tr>")
        report = f"""<!doctype html><meta charset='utf-8'><title>TDMS 筛选结果</title>
<style>body{{font-family:Segoe UI,Microsoft YaHei,sans-serif;margin:32px;color:#263238}}table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #ccd3d8;padding:7px;text-align:left}}th{{background:#eef2f5}}</style>
<h1>TDMS {title}</h1><p>数据文件夹：{html.escape(str(self.data_folder))}</p><p>导出时间：{datetime.now():%Y-%m-%d %H:%M:%S}</p>
<table><tr><th>文件</th><th>区间 (s)</th><th>标签</th><th>主要峰</th><th>备注</th></tr>{''.join(rows)}</table>"""
        path.write_text(report, encoding="utf-8")

    def _export_regions(self, regions, selected_only, options=None, destination_parent=None):
        if not self.session or not self.data_folder: return
        if not regions:
            QMessageBox.information(self, "导出筛选结果", "当前没有可导出的已保存区间。")
            return
        title = "选中信号" if selected_only else "全部筛选结果"
        if options is None:
            options = self._choose_export_options(len(regions))
            if options is None: return
        options = {key: bool(options.get(key, False)) for key in DEFAULT_EXPORT_OPTIONS}
        if not any(options.values()):
            QMessageBox.information(self, "导出筛选结果", "请至少选择一项导出内容。")
            return
        folder = destination_parent or QFileDialog.getExistingDirectory(
            self, f"选择{title}导出文件夹", str(self.data_folder)
        )
        if not folder: return
        prefix = "TDMS选中信号" if selected_only else "TDMS筛选结果"
        out = self._unique_result_folder(Path(folder), prefix)
        out.mkdir(parents=True)
        warnings = []
        raw_rows = child_rows = child_files = 0
        self.set_busy(True, f"正在导出{title}…")
        QApplication.processEvents()
        try:
            if options["feature_summary"] or options["raw_summary"]:
                summary_out = out / "summary"; summary_out.mkdir()
                if options["feature_summary"]:
                    write_feature_csv(summary_out / "feature.csv", regions)
                if options["raw_summary"]:
                    raw_rows, raw_warnings = write_it_raw_csv(
                        summary_out / "I-T_raw_data.csv", regions, Path(self.data_folder)
                    )
                    warnings.extend(raw_warnings)
            if options["individual_csv"]:
                child_files, child_rows, child_warnings = write_individual_signal_csvs(
                    out / "signals", regions, Path(self.data_folder)
                )
                warnings.extend(child_warnings)
            requested_images = [
                ("overview_snapshot", "overview") if options["image_overview"] else None,
                ("time_snapshot", "time") if options["image_time"] else None,
                ("spectrum_snapshot", "spectrum") if options["image_spectrum"] else None,
                ("combined_snapshot", "combined") if options["image_combined"] else None,
            ]
            requested_images = [spec for spec in requested_images if spec]
            if requested_images:
                image_out = out / "images"; image_out.mkdir()
                for region in regions:
                    basename = unique_export_basename(
                        image_out, region_export_basename(region), tuple(spec[1] for spec in requested_images)
                    )
                    for key, image_type in requested_images:
                        source = self._snapshot_source(region, key)
                        if source:
                            shutil.copy2(source, image_out / f"{basename}_{image_type}.png")
                        else:
                            warnings.append(f"找不到快照：{region.get('file_name', '')} / {image_type}")
            if options["session_json"]:
                export_state = self._export_session_state(regions, selected_only)
                (out / "analysis_session.json").write_text(
                    json.dumps(export_state, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            if options["html_report"]:
                self._write_html_report(out / "report.html", regions, title)
        except Exception as exc:
            self.set_busy(False, "导出失败")
            QMessageBox.critical(self, "导出失败", f"导出过程中发生错误：\n{exc}\n\n已创建的目录：\n{out}")
            return
        message = f"已导出 {len(regions)} 条筛选信号：\n{out}"
        if options["raw_summary"]: message += f"\nI–T 总表：{raw_rows:,} 个数据点"
        if options["individual_csv"]: message += f"\nCSV 子表：{child_files} 个文件，{child_rows:,} 个数据点"
        if warnings:
            warnings = list(dict.fromkeys(warnings))
            preview = "\n".join(f"• {warning}" for warning in warnings[:5])
            remainder = f"\n另有 {len(warnings) - 5} 条警告。" if len(warnings) > 5 else ""
            message += f"\n\n导出完成，但有以下警告：\n{preview}{remainder}"
        self.set_busy(False, f"{title}已导出：{out}")
        QMessageBox.information(self, "导出完成", message)
        return out

    def move_region(self, direction, fraction=0.25):
        if self.current_values is None: return
        start, end = sorted(self.region.getRegion()); width = end - start
        duration = (len(self.current_values) - 1) * self.current_channel.dt; shift = direction * max(width * fraction, self.current_channel.dt)
        new_start, new_end = start + shift, end + shift
        if new_start < 0: new_start, new_end = 0.0, min(duration, width)
        elif new_end > duration: new_end, new_start = duration, max(0.0, duration - width)
        self.region.setRegion((new_start, new_end))

    def resize_region(self, wider):
        if self.current_values is None: return
        start, end = sorted(self.region.getRegion()); width = end - start; duration = (len(self.current_values) - 1) * self.current_channel.dt
        new_width = min(duration, max(min(duration, self.current_channel.dt * 16), width * (1.25 if wider else 0.8)))
        center = (start + end) / 2; new_start, new_end = center - new_width / 2, center + new_width / 2
        if new_start < 0: new_start, new_end = 0.0, new_width
        elif new_end > duration: new_start, new_end = duration - new_width, duration
        self.region.setRegion((new_start, new_end))

    def previous_file(self):
        if self.file_list.currentRow() > 0: self.file_list.setCurrentRow(self.file_list.currentRow() - 1)

    def next_file(self):
        if 0 <= self.file_list.currentRow() < self.file_list.count() - 1: self.file_list.setCurrentRow(self.file_list.currentRow() + 1)

    def toggle_fft_scope(self):
        self.fft_scope_combo.setCurrentIndex(1 - self.fft_scope_combo.currentIndex())

    def _load_theme(self):
        name = self.settings.get("theme_name", "深色高对比（推荐）")
        if name in PLOT_THEMES: self.plot_theme = dict(PLOT_THEMES[name])
        else:
            name = "自定义"; self.plot_theme.update(self.settings.get("custom_theme", {}))
        self.theme_combo.blockSignals(True)
        idx = self.theme_combo.findData(name)
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)
        else:
            self.theme_combo.setCurrentText(name)
        self.theme_combo.blockSignals(False)

    def on_theme_changed(self, name):
        canonical = name if name in PLOT_THEMES else next((k for k, v in THEME_EN.items() if v == name), name)
        if canonical in PLOT_THEMES:
            self.plot_theme = dict(PLOT_THEMES[canonical]); self.settings["theme_name"] = canonical; self._save_settings(); self.apply_plot_theme()

    def choose_color(self, key):
        color = QColorDialog.getColor(QColor(self.plot_theme[key]), self, f"选择{self.color_buttons[key].text()}颜色")
        if not color.isValid(): return
        self.plot_theme[key] = color.name()
        if key == "background": self.plot_theme["foreground"] = "#F4F7FA" if color.lightness() < 145 else "#263238"
        self.theme_combo.blockSignals(True)
        idx = self.theme_combo.findData("自定义")
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)
        self.theme_combo.blockSignals(False)
        self.settings["theme_name"] = "自定义"; self.settings["custom_theme"] = self.plot_theme; self._save_settings(); self.apply_plot_theme()

    def plot_line_width(self):
        return self.line_width_spin.value() * self.logicalDpiX() / 72.0

    def on_plot_style_changed(self, *_):
        self.settings["plot_grid"] = self.grid_check.isChecked()
        self.settings["plot_line_width_pt"] = self.line_width_spin.value()
        self._save_settings()
        self.apply_plot_theme()

    def toggle_theme_mode(self):
        is_dark = QColor(self.plot_theme["background"]).lightness() < 128
        target = "浅色" if is_dark else "深色高对比（推荐）"
        def _switch():
            idx = self.theme_combo.findData(target)
            if idx >= 0:
                self.theme_combo.setCurrentIndex(idx)
            else:
                self.theme_combo.setCurrentText(target)
        animate_theme_transition(
            self,
            self.theme_icon_button,
            _switch,
        )

    def apply_plot_theme(self):
        theme = self.plot_theme
        is_dark = QColor(theme["background"]).lightness() < 128
        target_mode = "dark" if is_dark else "light"
        app = QApplication.instance()
        if app is not None and current_ui_mode() != target_mode:
            apply_app_theme(app, target_mode)
        if hasattr(self, "theme_icon_button"):
            self.theme_icon_button.setText("☀" if is_dark else "☾")
        self.workspace.set_dark_mode(is_dark)
        icon_color = theme_tokens(target_mode)["ink_2"]
        for mode, button in self.detail_mode_buttons.items():
            button.setIcon(mode_icon(mode, icon_color))
        grid_alpha = 0.10 if is_dark else 0.12
        frame_color = "#B4C2BE" if is_dark else "#111514"
        frame_pen = pg.mkPen(frame_color, width=1.4)
        tick_pen = pg.mkPen(theme["foreground"], width=1.0)
        viewport_bg = "#090D0C" if is_dark else "#FAFBFA"
        for plot in (self.overview_plot, self.detail_plot, self.spectrum_plot):
            plot.setTitle(None)
            plot.setBackground(theme["background"])
            plot.getViewBox().setBackgroundColor(viewport_bg)
            plot.showGrid(x=self.grid_check.isChecked(), y=self.grid_check.isChecked(), alpha=grid_alpha)
            for axis_name in ("left", "bottom"):
                axis = plot.getAxis(axis_name)
                axis.setTextPen(tick_pen)
                axis.setPen(frame_pen)
                axis.setTickPen(frame_pen)
                axis.label.setDefaultTextColor(QColor(theme["foreground"]))
            for axis_name in ("top", "right"):
                plot.getAxis(axis_name).setPen(frame_pen)
        self.overview_curve.setPen(pg.mkPen(theme["time"], width=self.plot_line_width())); self.detail_curve.setPen(pg.mkPen(theme["time"], width=self.plot_line_width()))
        region = QColor(theme["region"]); fill = QColor(region); fill.setAlpha(48)
        for line in self.region.lines: line.setPen(pg.mkPen(region, width=1.3)); line.setHoverPen(pg.mkPen(region.lighter(135), width=2))
        self.region.setBrush(fill)
        for key, button in self.color_buttons.items():
            color = QColor(theme[key]); text = "#000000" if color.lightness() > 145 else "#FFFFFF"
            button.setStyleSheet(f"QPushButton#Swatch {{ background:{color.name()}; color:{text}; }}")
        self.redraw_spectrum()

    def _update_y_axis_unit(self):
        unit = self.current_channel.unit if self.current_channel is not None else ""
        factor_pa = current_factor(unit) if unit else None
        scale_to_na = (factor_pa / 1000.0) if factor_pa is not None else None
        use_na = scale_to_na is not None and 1e-4 <= scale_to_na <= 1e4
        axis_title = "Current" if get_language() == "en_US" else "电流"
        unit_label = "nA" if use_na else (unit or "nA")
        scale = scale_to_na if use_na else 1.0
        label_style = {"font-size": "10pt", "font-family": "Arial, Microsoft YaHei UI, sans-serif"}
        for plot in (self.overview_plot, self.detail_plot):
            plot.getAxis("left").setScale(scale)
            plot.setLabel("left", f"{axis_title} ({unit_label})", **label_style)

    def open_instrument_dialog(self):
        dialog = InstrumentProfileDialog(self.instrument_profile, self)
        if dialog.exec() != QDialog.Accepted:
            return
        self.instrument_profile = dialog.profile()
        self.instrument_profile.apply()
        self.settings["instrument_profile"] = self.instrument_profile.to_dict()
        self._save_settings()
        summary = tr("instrument.summary", name=self.instrument_profile.name, gain=self.instrument_profile.voltage_to_pa)
        self.instrument_action.setToolTip(summary)
        self._update_y_axis_unit()
        self.cluster_panel.refresh_calibration()
        self.notify(summary, toast=summary)

    def toggle_language(self):
        new_lang = "en_US" if get_language() == "zh_CN" else "zh_CN"
        set_language(new_lang)
        self.settings["language"] = new_lang
        self._save_settings()
        self.apply_language()

    def apply_language(self):
        self.setWindowTitle(tr("app.title"))
        self.language_button.setText("EN" if get_language() == "zh_CN" else "中文")
        self.language_button.setToolTip(tr("toolbar.language_tip"))
        self.tools_menu_button.setToolTip(tr("toolbar.tools_tip"))
        self.theme_icon_button.setToolTip(tr("toolbar.theme_tip"))
        self.workspace.retranslate()
        self.band_analysis_action.setText(tr("toolbar.band_analysis"))
        self.band_analysis_action.setToolTip(tr("toolbar.band_analysis_tip"))
        self.instrument_action.setText(tr("toolbar.instrument"))
        self.instrument_action.setToolTip(tr("toolbar.instrument_tip"))
        self.toolbar_prev_button.setToolTip(tr("data.prev_file"))
        self.toolbar_next_button.setToolTip(tr("data.next_file"))
        self.toolbar_file_combo.setPlaceholderText(tr("data.no_files"))
        self.toolbar_valid_button.setText(tr("cluster.valid"))
        self.toolbar_invalid_button.setText(tr("cluster.invalid"))
        self.controls.setTabText(0, tr("tabs.data"))
        self.controls.setTabText(1, tr("tabs.screening"))
        self.controls.setTabText(2, tr("tabs.cluster"))
        self.detail_plot.setToolTip(tr("plot.detail_tip"))
        for mode, tip_key in (("time", "plot.mode_time"), ("y", "plot.mode_y"), ("xy", "plot.mode_xy")):
            self.detail_mode_buttons[mode].setToolTip(tr(tip_key))
        self.frequency_range_button.setText(tr("plot.freq_range_btn"))

        # Data tab groups, labels, buttons, checkboxes, segmented controls
        self.data_group.setTitle(tr("data.source_group"))
        self.data_folder_btn.setText(tr("data.choose"))
        self.blank_folder_btn.setText(tr("data.choose"))
        self.file_count_label.setText(
            tr("data.file_count", count=len(self.files)) if self.files else tr("data.no_files")
        )
        self.prev_button.setText(tr("data.prev_file"))
        self.next_button.setText(tr("data.next_file"))
        self.time_group.setTitle(tr("data.time_group"))
        self.start_time_spin.setToolTip(tr("data.start_tip"))
        self.end_time_spin.setToolTip(tr("data.end_tip"))
        self.duration_time_spin.setToolTip(tr("data.duration_tip"))
        self.snr_group.setTitle(tr("data.snr_group"))
        self.snr_custom_check.setText(tr("data.snr_custom"))
        self.settings_group.setTitle(tr("data.spectrum_group"))
        self.fft_scope_combo.set_display_labels([tr("data.fft_local"), tr("data.fft_full")])
        self.window_combo.setItemText(3, "Rectangular" if get_language() == "en_US" else "矩形窗")
        for i, key in enumerate(THEME_KEYS):
            self.theme_combo.setItemText(i, THEME_EN[key] if get_language() == "en_US" else key)
        for i, tag in enumerate(TAGS):
            self.tag_combo.setItemText(i, TAG_EN[tag] if get_language() == "en_US" else tag)
        for i, channel in enumerate(self.current_channels):
            if i < self.channel_combo.count():
                label = channel.label.replace(" 点", " pts") if get_language() == "en_US" else channel.label
                self.channel_combo.setItemText(i, label)
        for row, path in enumerate(self.files):
            if row < self.file_list.count():
                self.update_file_item(self.file_list.item(row), path)
        self.update_peak_summary()
        self.update_snr_lines()
        self.log_x_check.setText(tr("data.log_x"))
        self.log_y_check.setText(tr("data.log_y"))
        self.blank_overlay_check.setText(tr("data.blank_overlay"))
        self.grid_check.setText(tr("data.theme_grid_check"))
        self.export_csv_button.setText(tr("data.export_csv"))
        self.export_image_button.setText(tr("data.export_image"))
        self.export_combined_button.setText(tr("data.export_combined"))
        self.theme_group.setTitle(tr("data.theme_group"))
        self.theme_toggle_button.setText(
            tr("data.theme_toggle_hide") if self.theme_toggle_button.isChecked() else tr("data.theme_toggle_show")
        )
        for key, i18n_key in (("background", "data.color_bg"), ("time", "data.color_time"), ("spectrum", "data.color_spectrum"), ("blank", "data.color_blank")):
            if key in self.color_buttons:
                self.color_buttons[key].setText(tr(i18n_key))
        if not self.last_spectrum:
            self.peaks_label.setText(tr("data.peaks_waiting"))

        # Screening tab
        self.session_group.setTitle(tr("screening.session_group"))
        self.mark_group.setTitle(tr("screening.current_file"))
        self.note_edit.setPlaceholderText(tr("screening.note_placeholder"))
        self.save_progress_button.setText(tr("screening.save_progress"))
        self.save_session_as_button.setText(tr("screening.save_as"))
        self.open_session_button.setText(tr("screening.open_session"))
        self.save_mark_button.setText(tr("screening.save_mark"))
        self.add_region_button.setText(tr("screening.save_region"))
        self.regions_heading_label.setText(tr("screening.saved_regions"))
        self.region_table.setHorizontalHeaderLabels([
            tr("screening.col_file"), tr("screening.col_start"), tr("screening.col_end"),
            tr("screening.col_tag"), tr("screening.col_note"),
        ])
        self.region_table.setToolTip(tr("screening.hint"))
        self.delete_region_button.setText(tr("screening.delete_region"))
        self.export_selected_button.setText(tr("screening.export_selected"))
        self.export_results_button.setText(tr("screening.export_all"))
        self.dataset_button.setText(tr("screening.dataset_btn"))
        if self.session is None:
            self.session_status_label.setText(tr("screening.no_session"))
        else:
            self.update_session_status()

        for label, key in self._ui_labels:
            label.setText(tr(key))

        # Plot axes
        label_style = {"font-size": "10pt", "font-family": "Arial, Microsoft YaHei UI, sans-serif"}
        self.overview_plot.setLabel("bottom", tr("plot.time_axis"), **label_style)
        self.detail_plot.setLabel("bottom", tr("plot.time_axis"), **label_style)
        self.spectrum_plot.setLabel("bottom", tr("plot.freq_axis"), **label_style)
        if not self.last_spectrum:
            self.spectrum_plot.setLabel("left", tr("plot.amp_axis"), **label_style)
        if not self.files:
            self.statusBar().showMessage(tr("status.no_folder"))

        self.welcome_view.retranslate()
        self.cluster_panel.retranslate()
        self._update_y_axis_unit()
        self.apply_plot_theme()

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    path = Path(url.toLocalFile())
                    if path.is_dir() or path.suffix.lower() in (".tdms", ".json"):
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.is_dir():
                self.open_data_folder(path)
                event.acceptProposedAction()
                return
            if path.suffix.lower() == ".json" and path.is_file():
                self.open_session_path(path)
                event.acceptProposedAction()
                return
            if path.suffix.lower() == ".tdms" and path.is_file():
                self.open_data_folder(path.parent)
                resolved = path.resolve()
                for row, candidate in enumerate(self.files):
                    if candidate.resolve() == resolved:
                        self.file_list.setCurrentRow(row)
                        break
                event.acceptProposedAction()
                return
        event.ignore()

    def capture_processing_state(self):
        if self.session is None: return
        processing = self.session.setdefault("processing", {})
        row = self.file_list.currentRow()
        selected_path = self.files[row] if 0 <= row < len(self.files) else self.current_path
        if selected_path: processing["current_file"] = self.file_key(selected_path)
        if self.current_channel and self.current_path and selected_path and Path(self.current_path).resolve() == Path(selected_path).resolve():
            processing["current_channel"] = self.current_channel.key
        processing.update({
            "time_unit_index": self.time_unit_combo.currentIndex(),
            "fft_scope": self.fft_scope_combo.currentText(),
            "spectrum_mode": self.spectrum_mode_combo.currentText(),
            "window": self.window_combo.currentText(),
            "log_x": self.log_x_check.isChecked(), "log_y": self.log_y_check.isChecked(),
            "frequency_min_hz": self.frequency_min_hz, "frequency_max_hz": self.frequency_max_hz,
            "blank_overlay": self.blank_overlay_check.isChecked(),
            "snr_3": self.snr_3_check.isChecked(), "snr_5": self.snr_5_check.isChecked(),
            "snr_custom": self.snr_custom_check.isChecked(), "snr_multiplier": self.snr_multiplier_spin.value(),
        })

    def processed_file_count(self):
        if not self.session: return 0
        processed = {
            key for key, tag in self.session.get("file_marks", {}).items()
            if tag and tag != "未标记"
        }
        processed.update(key for key, note in self.session.get("file_notes", {}).items() if str(note).strip())
        processed.update(key for key, value in self.session.get("file_validity", {}).items() if value in ("有效", "无效"))
        processed.update(region.get("file") for region in self.session.get("regions", []) if region.get("file"))
        available = {self.file_key(path) for path in self.files}
        return len(processed & available)

    def update_session_status(self, pending=False):
        if not hasattr(self, "session_status_label") or not self.session:
            return
        name = self.session.get("session_name") or (self.data_folder.name if self.data_folder else "Default")
        updated = self.session.get("updated_at", "")
        saved_text = tr("screening.pending_save") if pending else (updated.replace("T", " ") if updated else tr("screening.not_saved"))
        self.session_status_label.setText(
            tr(
                "screening.session_fmt",
                name=name,
                done=self.processed_file_count(),
                total=len(self.files),
                saved=saved_text,
            )
        )

    def schedule_session_save(self, *_):
        if self.session is None: return
        self.capture_processing_state(); self.update_session_status(pending=True)
        self.session_timer.start(700)

    def save_session_now(self):
        if self.session is None: return False
        self.capture_processing_state()
        try:
            save_session(self.session)
            if self.active_session_file: save_session_file(self.session, self.active_session_file)
            self.update_session_status()
            return True
        except OSError as exc:
            self.statusBar().showMessage(f"筛选进度保存失败：{exc}", 8000)
            return False

    def set_busy(self, busy, message):
        self.progress.setRange(0, 0 if busy else 1)
        self.progress.setValue(0)
        self.progress.setVisible(bool(busy))
        self.statusBar().showMessage(message)

    def on_worker_error(self, details):
        self.set_busy(False, "操作失败"); short = details.strip().splitlines()[-1] if details.strip() else "未知错误"
        QMessageBox.critical(self, "操作失败", short)

    def keyPressEvent(self, event: QKeyEvent):
        key, modifiers = event.key(), event.modifiers()
        if key in (Qt.Key_Left, Qt.Key_Right):
            if modifiers & Qt.ControlModifier: self.resize_region(key == Qt.Key_Right)
            else: self.move_region(-1 if key == Qt.Key_Left else 1, 0.05 if modifiers & Qt.ShiftModifier else 0.25)
            return
        actions = {
            Qt.Key_Up: self.previous_file, Qt.Key_Down: self.next_file,
            Qt.Key_A: lambda: self.quick_tag("候选"), Qt.Key_R: lambda: self.quick_tag("待复查"),
            Qt.Key_X: lambda: self.quick_tag("排除"), Qt.Key_S: self.add_current_region,
            Qt.Key_F: self.toggle_fft_scope, Qt.Key_Space: self.blank_overlay_check.toggle,
        }
        if modifiers == Qt.NoModifier and key in actions: actions[key](); return
        if modifiers & Qt.ControlModifier and key == Qt.Key_E: self.export_results(); return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        self.cluster_panel.cancel_batch()
        self.settings["workspace_layout"] = self.workspace.capture()
        self.save_session_now()
        self.settings["geometry"] = bytes(self.saveGeometry().toBase64()).decode("ascii")
        self._save_settings(); event.accept()
