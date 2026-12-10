"""Manual review of transient Gaussian cluster candidates."""
from threading import Event
import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QObject, QRunnable, Signal, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QFormLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QAbstractItemView, QHeaderView, QProgressBar, QButtonGroup, QStyle,
)
from .clustering import automatic_maximum_amplitude, event_candidates, find_clusters
from .core import minmax_envelope, load_trace
from .i18n import get_language, tr
from .units import CURRENT_TO_PA, VOLTAGE_TO_PA, VOLTAGE_UNITS, current_factor, get_voltage_to_pa
from .widgets import WheelSafeComboBox as QComboBox
from .widgets import WheelSafeDoubleSpinBox as QDoubleSpinBox
from .widgets import WheelSafeSpinBox as QSpinBox
from .theme import set_variant


def file_stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


class BatchSignals(QObject):
    item = Signal(object)
    done = Signal(object)


class BatchClusterWorker(QRunnable):
    """Load one file at a time; retain candidates, never the batch's raw traces."""
    def __init__(self, files, channel_key, parameters):
        super().__init__()
        self.files, self.channel_key, self.parameters = files, channel_key, parameters
        self.cancelled = Event()
        self.signals = BatchSignals()

    def run(self):
        success = failed = 0
        preflight = {}
        folder_maximum_pa = None
        folder_peak_count = 0
        if self.parameters.get("max_amplitude_auto", False):
            amplitudes_pa = []
            for path in self.files:
                if self.cancelled.is_set(): break
                try:
                    stamp = file_stamp(path)
                    values, channel, _ = load_trace(path, self.channel_key)
                    if channel.key != self.channel_key:
                        raise ValueError(f"缺少通道 {self.channel_key}")
                    factor = current_factor(channel.unit)
                    if factor is None:
                        raise ValueError(f"无法换算单位 {channel.unit} 为 pA")
                    baseline = (float(np.median(values)) if self.parameters["baseline_auto"]
                                else self.parameters["baseline"] / factor)
                    _, amplitudes = event_candidates(values, baseline, self.parameters["amplitude"] / factor)
                    amplitudes_pa.extend((amplitudes * factor).tolist())
                    preflight[path] = {"stamp": stamp}
                except Exception as exc:
                    preflight[path] = {"error": str(exc)}
            if self.cancelled.is_set():
                self.signals.done.emit({"success": 0, "failed": 0, "cancelled": True})
                return
            folder_peak_count = len(amplitudes_pa)
            folder_maximum_pa = automatic_maximum_amplitude(amplitudes_pa)
            if folder_maximum_pa is None:
                folder_maximum_pa = float(self.parameters["max_amplitude"])
        for index, path in enumerate(self.files):
            if self.cancelled.is_set(): break
            payload = {"path": path, "index": index + 1}
            try:
                prior = preflight.get(path, {})
                if "error" in prior:
                    raise ValueError(prior["error"])
                stamp = file_stamp(path)
                if prior and stamp != prior["stamp"]:
                    raise ValueError("自动上限统计后文件发生变化，请重新运行")
                values, channel, _ = load_trace(path, self.channel_key)
                if channel.key != self.channel_key:
                    raise ValueError(f"缺少通道 {self.channel_key}")
                factor = current_factor(channel.unit)
                if factor is None:
                    raise ValueError(f"无法换算单位 {channel.unit} 为 pA")
                if self.cancelled.is_set(): break
                parameters = dict(self.parameters, unit=channel.unit, native_to_pa_factor=factor, scope=0)
                parameters["baseline"] /= factor
                parameters["amplitude"] /= factor
                if "max_amplitude" in parameters:
                    parameters["max_amplitude"] /= factor
                if folder_maximum_pa is not None:
                    parameters["auto_max_amplitude"] = folder_maximum_pa / factor
                    parameters["auto_maximum_source"] = ("folder_auto" if folder_peak_count >= 20
                                                          else "manual_fallback")
                    parameters["auto_maximum_peak_count"] = folder_peak_count
                result = find_clusters(values, channel.dt, parameters)
                if file_stamp(path) != stamp:
                    raise ValueError("分析期间文件发生变化，请重新运行")
                payload.update(result=result, stamp=stamp, channel=channel.key)
                success += 1
            except Exception as exc:
                payload["error"] = str(exc); failed += 1
            if self.cancelled.is_set(): break
            self.signals.item.emit(payload)
        self.signals.done.emit({"success": success, "failed": failed, "cancelled": self.cancelled.is_set()})


class Signals(QObject):
    done = Signal(object)
    failed = Signal(object)


class ClusterWorker(QRunnable):
    def __init__(self, token, values, dt, parameters, offset):
        super().__init__()
        self.signals = Signals()
        self.args = values, dt, parameters, offset
        self.token = token

    def run(self):
        try:
            result = find_clusters(*self.args)
            self.signals.done.emit((self.token, result))
        except Exception as exc:
            self.signals.failed.emit((self.token, str(exc)))


class ClusterPanel(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.token = 0
        self.result = None
        self.workers = set()
        self.overlays = []
        self.unit = None
        self.to_pa = None
        self.loading = False
        self.batch_worker = None
        self.batch_cache = {}
        self.file_annotations = {}
        self.restoring_parameters = False
        layout = QVBoxLayout(self); layout.setContentsMargins(2, 4, 4, 4); layout.setSpacing(5)
        file_row = QHBoxLayout(); layout.addLayout(file_row)
        self.previous_file_button = QPushButton(tr("cluster.prev_file"))
        self.file_combo = QComboBox()
        self.file_combo.setMinimumWidth(0)
        self.file_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.file_combo.setMinimumContentsLength(8)
        self.file_combo.setPlaceholderText(tr("cluster.no_folder"))
        self.file_combo.setAccessibleName("选择 TDMS 文件")
        self.next_file_button = QPushButton(tr("cluster.next_file"))
        self.file_position_label = QLabel("0 / 0")
        file_row.addWidget(self.previous_file_button)
        file_row.addWidget(self.file_combo, 1)
        file_row.addWidget(self.next_file_button)
        file_row.addWidget(self.file_position_label)
        self.previous_file_button.clicked.connect(window.previous_file)
        self.next_file_button.clicked.connect(window.next_file)
        self.file_combo.activated.connect(window.file_list.setCurrentRow)
        window.file_list.currentRowChanged.connect(self.sync_file_selection)
        review_row = QHBoxLayout(); layout.addLayout(review_row)
        self.file_validity_label = QLabel("文件判定：未判断")
        review_row.addWidget(self.file_validity_label, 1)
        self.validity_group = QButtonGroup(self)
        self.valid_file_button = QPushButton(tr("cluster.valid"))
        self.invalid_file_button = QPushButton(tr("cluster.invalid"))
        for button, value, color, background in (
            (self.valid_file_button, "有效", "#256C46", "#E5F3EB"),
            (self.invalid_file_button, "无效", "#A33232", "#FBE9E7"),
        ):
            button.setCheckable(True)
            button.setAccessibleName(f"将当前完整文件标为{value}")
            button.setStyleSheet(
                f"QPushButton:checked {{ color: {color}; background: {background}; border: 1px solid {color}; font-weight: 600; }}"
            )
            button.clicked.connect(lambda _=False, status=value: window.set_current_file_validity(status))
            self.validity_group.addButton(button)
            review_row.addWidget(button)
        export_row = QHBoxLayout(); layout.addLayout(export_row)
        self.file_screening_summary = QLabel("有效 0｜无效 0｜未判断 0")
        self.file_screening_summary.setWordWrap(True)
        self.export_valid_button = QPushButton(tr("cluster.export_valid"))
        self.export_valid_button.clicked.connect(window.export_valid_tdms)
        export_row.addWidget(self.file_screening_summary, 1)
        export_row.addWidget(self.export_valid_button)
        self.file_export_status = QLabel("")
        self.file_export_status.setWordWrap(True)
        self.file_export_status.hide()
        layout.addWidget(self.file_export_status)
        self.refresh_files()

        # Basic parameters (always visible)
        form = QFormLayout(); layout.addLayout(form)
        self._form_labels = {}
        self.unit_label = QLabel("未载入通道")
        self._add_form_row(form, "cluster.unit_row", self.unit_label)
        self.scope = QComboBox(); self.scope.addItems(["当前完整文件", "当前框选区间"])
        self._add_form_row(form, "cluster.scope_row", self.scope)
        self.baseline_mode = QComboBox(); self.baseline_mode.addItems(["自动（分析范围中位数）", "手动固定基线"])
        self._add_form_row(form, "cluster.baseline_mode_row", self.baseline_mode)
        self.baseline = self.spin(-1e12, 1e12, 0, 2, step=1.0)
        self.baseline.setEnabled(False)
        self._add_form_row(form, "cluster.baseline_row", self.baseline)
        self.amplitude = self.spin(1e-4, 1e12, 15, 2, step=1.0)
        self._add_form_row(form, "cluster.amplitude_row", self.amplitude)

        # Collapsible advanced parameters
        self.advanced_toggle = QPushButton(tr("cluster.advanced_show"))
        set_variant(self.advanced_toggle, "ghost")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setChecked(False)
        self.advanced_toggle.setStyleSheet("QPushButton { text-align: left; padding: 3px 4px; }")
        self.advanced_toggle.toggled.connect(self._toggle_advanced)
        layout.addWidget(self.advanced_toggle)

        self.advanced_box = QWidget()
        adv_form = QFormLayout(self.advanced_box)
        adv_form.setContentsMargins(6, 2, 0, 2)
        self.maximum_mode = QComboBox()
        self.maximum_mode.addItems(["自动（极端离群值）", "手动设置"])
        self.maximum_mode.setToolTip("自动模式在峰幅值的对数尺度上使用 Q3 + 3×IQR 识别极端离群峰。")
        self._add_form_row(adv_form, "cluster.max_mode_row", self.maximum_mode)
        self.max_amplitude = self.spin(1e-4, 1e12, 1000, 2, step=10.0)
        self.max_amplitude.setEnabled(False)
        self.max_amplitude.setToolTip("自动统计少于 20 个候选峰时采用此上限。")
        self._add_form_row(adv_form, "cluster.max_amp_row", self.max_amplitude)
        self.width = self.spin(0.001, 10000, 40, 2, step=5.0); self.width.setSuffix(" ms")
        self._add_form_row(adv_form, "cluster.fwhm_row", self.width)
        self.threshold = self.spin(0.001, 0.999, 0.1, 3, step=0.05)
        self._add_form_row(adv_form, "cluster.threshold_row", self.threshold)
        self.min_peaks = QSpinBox(); self.min_peaks.setRange(1, 1_000_000); self.min_peaks.setValue(1)
        self.min_peaks.setKeyboardTracking(False)
        self.min_peaks.setToolTip("峰数达到此值的簇进入候选列表。")
        self._add_form_row(adv_form, "cluster.min_peaks_row", self.min_peaks)
        self.window_label = QLabel()
        self._add_form_row(adv_form, "cluster.samples_row", self.window_label)
        self.advanced_box.hide()
        layout.addWidget(self.advanced_box)

        self.run_button = QPushButton(tr("cluster.preview"))
        set_variant(self.run_button, "primary")
        self.run_button.setEnabled(False)
        self.run_button.clicked.connect(self.start); layout.addWidget(self.run_button)
        batch_row = QHBoxLayout(); layout.addLayout(batch_row)
        self.batch_button = QPushButton(tr("cluster.batch"))
        self.batch_button.setToolTip("按当前参数分析文件夹内全部 TDMS 完整记录。")
        self.batch_button.setEnabled(False); self.batch_button.clicked.connect(self.start_batch)
        self.cancel_batch_button = QPushButton(tr("cluster.stop"))
        self.cancel_batch_button.setEnabled(False); self.cancel_batch_button.clicked.connect(self.cancel_batch)
        batch_row.addWidget(self.batch_button, 1); batch_row.addWidget(self.cancel_batch_button)
        self.batch_progress = QProgressBar(); self.batch_progress.setVisible(False); layout.addWidget(self.batch_progress)
        self.batch_status = QLabel(""); self.batch_status.setWordWrap(True); layout.addWidget(self.batch_status)
        self.batch_errors = []
        self.status = QLabel("参数就绪。")
        self.status.setWordWrap(True); layout.addWidget(self.status)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["簇", "起点 / s", "终点 / s", "时长 / ms", "峰数"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.currentCellChanged.connect(self.select)
        self.table.cellClicked.connect(self.select)
        layout.addWidget(self.table)
        buttons = QHBoxLayout(); layout.addLayout(buttons)
        self.prev_cluster_button = QPushButton(tr("cluster.prev_cluster"))
        self.prev_cluster_button.clicked.connect(lambda: self.navigate(-1))
        self.next_cluster_button = QPushButton(tr("cluster.next_cluster"))
        self.next_cluster_button.clicked.connect(lambda: self.navigate(1))
        self.save_cluster_button = QPushButton(tr("cluster.save_segment"))
        set_variant(self.save_cluster_button, "primary")
        self.save_cluster_button.clicked.connect(self.save)
        buttons.addWidget(self.prev_cluster_button)
        buttons.addWidget(self.next_cluster_button)
        buttons.addWidget(self.save_cluster_button)
        self.table.setToolTip(tr("cluster.note"))
        self.baseline_mode.currentIndexChanged.connect(lambda index: self.baseline.setEnabled(index == 1))
        self.maximum_mode.currentIndexChanged.connect(lambda index: self.max_amplitude.setEnabled(index == 1))
        for control in (self.scope, self.baseline_mode, self.maximum_mode):
            control.currentIndexChanged.connect(self.parameters_changed)
        for control in (self.baseline, self.amplitude, self.max_amplitude, self.width, self.threshold, self.min_peaks):
            control.valueChanged.connect(self.parameters_changed)

    def _add_form_row(self, form, key, field):
        label = QLabel(tr(key))
        self._form_labels[key] = label
        form.addRow(label, field)

    def _toggle_advanced(self, expanded: bool):
        self.advanced_box.setVisible(expanded)
        self.advanced_toggle.setText(tr("cluster.advanced_hide") if expanded else tr("cluster.advanced_show"))

    def retranslate(self):
        self.previous_file_button.setText(tr("cluster.prev_file"))
        self.next_file_button.setText(tr("cluster.next_file"))
        self.file_combo.setPlaceholderText(tr("cluster.no_folder"))
        self.valid_file_button.setText(tr("cluster.valid"))
        self.invalid_file_button.setText(tr("cluster.invalid"))
        self.export_valid_button.setText(tr("cluster.export_valid"))
        self.advanced_toggle.setText(
            tr("cluster.advanced_hide") if self.advanced_toggle.isChecked() else tr("cluster.advanced_show")
        )
        self.scope.setItemText(0, tr("cluster.scope_full"))
        self.scope.setItemText(1, tr("cluster.scope_selection"))
        self.baseline_mode.setItemText(0, tr("cluster.base_auto"))
        self.baseline_mode.setItemText(1, tr("cluster.base_manual"))
        self.maximum_mode.setItemText(0, tr("cluster.max_auto"))
        self.maximum_mode.setItemText(1, tr("cluster.max_manual"))
        self.table.setHorizontalHeaderLabels([
            tr("cluster.col_id"), tr("cluster.col_start"), tr("cluster.col_end"),
            tr("cluster.col_dur"), tr("cluster.col_peaks"),
        ])
        self.run_button.setText(tr("cluster.preview"))
        self.batch_button.setText(tr("cluster.batch"))
        self.cancel_batch_button.setText(tr("cluster.stop"))
        self.prev_cluster_button.setText(tr("cluster.prev_cluster"))
        self.next_cluster_button.setText(tr("cluster.next_cluster"))
        self.save_cluster_button.setText(tr("cluster.save_segment"))
        self.table.setToolTip(tr("cluster.note"))
        for key, label in self._form_labels.items():
            label.setText(tr(key))
        if self.window.current_channel is None:
            self.unit_label.setText(tr("cluster.unit_none"))
        else:
            self.refresh_calibration()
        if self.result is None:
            self.status.setText(tr("cluster.status_ready"))
        self.update_samples()
        self.refresh_file_screening()

    @staticmethod
    def spin(low, high, value, decimals, step=None):
        spin = QDoubleSpinBox(); spin.setDecimals(decimals); spin.setRange(low, high)
        if step is not None:
            spin.setSingleStep(step)
        spin.setValue(value); spin.setKeyboardTracking(False)
        return spin

    def refresh_files(self):
        if self.batch_worker is not None: self.batch_worker.cancelled.set()
        self.batch_cache.clear()
        self.file_annotations.clear()
        self.file_combo.blockSignals(True)
        self.file_combo.clear()
        for path in self.window.files:
            self.file_combo.addItem(path.name)
            self.update_file_entry(self.file_combo.count()-1)
        self.file_combo.blockSignals(False)
        self.sync_file_selection(self.window.file_list.currentRow())

    def sync_file_selection(self, row):
        count = self.file_combo.count()
        valid = 0 <= row < count
        self.file_combo.setCurrentIndex(row if valid else -1)
        self.file_combo.setEnabled(count > 0)
        self.previous_file_button.setEnabled(valid and row > 0)
        self.next_file_button.setEnabled(valid and row < count-1)
        self.file_position_label.setText(f"{row+1 if valid else 0} / {count}")
        self.file_combo.setToolTip(str(self.window.files[row]) if valid else "未载入数据文件夹")
        self.refresh_file_screening()

    def update_file_entry(self, row):
        if not 0 <= row < min(len(self.window.files), self.file_combo.count()): return
        path = self.window.files[row]
        validity = self.window.file_validity(path)
        name = path.name
        if validity in ("有效", "无效"):
            name = f"{name} [{validity}]"
            icon = QStyle.SP_DialogApplyButton if validity == "有效" else QStyle.SP_DialogCancelButton
            self.file_combo.setItemIcon(row, self.style().standardIcon(icon))
        else:
            self.file_combo.setItemIcon(row, QIcon())
        suffix, details = self.file_annotations.get(path, ("", ""))
        failure = self.window.unreadable_files.get(str(path.resolve()))
        if failure:
            suffix, details = "[无法读取]", failure
        self.file_combo.setItemText(row, f"{name} {suffix}".rstrip())
        tooltip = f"{path}\n文件判定：{validity}"
        self.file_combo.setItemData(row, f"{tooltip}\n{details}".rstrip(), Qt.ToolTipRole)

    def refresh_file_screening(self):
        w = self.window
        row = w.file_list.currentRow()
        path = w.files[row] if 0 <= row < len(w.files) else None
        validity = w.file_validity(path) if path else "未判断"
        ready = (path is not None and w.session is not None and not self.loading
                 and w.current_path == path and w.current_values is not None
                 and str(path.resolve()) not in w.unreadable_files)
        validity_display = {
            "有效": tr("cluster.validity_valid"),
            "无效": tr("cluster.validity_invalid"),
            "未判断": tr("cluster.validity_unmarked"),
        }.get(validity, validity)
        self.file_validity_label.setText(tr("cluster.validity_label", status=validity_display))
        self.validity_group.setExclusive(False)
        for button, value in ((self.valid_file_button, "有效"), (self.invalid_file_button, "无效")):
            button.setChecked(validity == value)
            button.setEnabled(ready)
        self.validity_group.setExclusive(True)
        valid_count = invalid_count = 0
        for candidate in w.files:
            status = w.file_validity(candidate)
            valid_count += status == "有效"
            invalid_count += status == "无效"
        self.file_screening_summary.setText(
            tr(
                "cluster.summary_fmt",
                valid=valid_count,
                invalid=invalid_count,
                unmarked=len(w.files) - valid_count - invalid_count,
            )
        )
        self.export_valid_button.setEnabled(valid_count > 0 and w.tdms_export_worker is None)

    def parameters(self):
        if self.to_pa is None:
            raise ValueError("未配置通道单位到 pA 的换算。")
        return {"baseline_auto": self.baseline_mode.currentIndex() == 0, "baseline": self.baseline.value() / self.to_pa,
                "amplitude": self.amplitude.value() / self.to_pa, "fwhm_ms": self.width.value(),
                "max_amplitude_auto": self.maximum_mode.currentIndex() == 0,
                "max_amplitude": self.max_amplitude.value() / self.to_pa,
                "threshold": self.threshold.value(), "min_peaks": self.min_peaks.value(),
                "unit": self.unit, "scope": self.scope.currentIndex(),
                "input_unit": "pA", "native_to_pa_factor": self.to_pa}

    def parameters_changed(self, *_):
        if self.restoring_parameters: return
        self.batch_cache.clear()
        self.reset_file_names()
        self.invalidate()
        self.update_samples()

    def update_samples(self):
        channel = self.window.current_channel
        self.window_label.setText(tr("cluster.samples_fmt", n=self.width.value() / (1000 * channel.dt)) if channel else "—")

    def invalidate(self):
        self.token += 1; self.result = None
        self.table.setRowCount(0)
        self.clear_overlays()
        self.update_buttons()
        self.status.setText(tr("cluster.status_cleared"))

    def clear_overlays(self):
        for plot, item in self.overlays: plot.removeItem(item)
        self.overlays.clear()

    def refresh_calibration(self):
        """Re-apply active instrument profile calibration to the currently loaded channel."""
        if self.window.current_channel is None:
            return
        unit = self.window.current_channel.unit
        self.to_pa = current_factor(unit)
        en = get_language() == "en_US"
        if unit.strip().casefold() in VOLTAGE_UNITS:
            self.to_pa = get_voltage_to_pa()
            self.unit_label.setText(
                f"pA input; raw channel: {unit}; calibration: 1 V = {self.to_pa:g} pA"
                if en else f"pA 输入；原始通道：{unit}；标定：1 V = {self.to_pa:g} pA"
            )
        else:
            if self.to_pa is not None:
                self.unit_label.setText(f"pA input; raw channel: {unit}" if en else f"输入使用 pA；原始通道：{unit}")
            else:
                self.unit_label.setText(
                    f"Raw channel: {unit or 'unknown'}; no pA conversion."
                    if en else f"原始通道：{unit or '未知单位'}；未配置 pA 换算。"
                )
        self.update_buttons()

    def loaded(self):
        self.loading = False
        self.invalidate()
        unit = self.window.current_channel.unit
        self.refresh_calibration()
        self.unit_label.setWordWrap(True)
        self.restoring_parameters = True
        if unit != self.unit:
            self.unit = unit
            self.amplitude.setValue(15)
            self.maximum_mode.setCurrentIndex(0)
            self.max_amplitude.setValue(1000)
            self.baseline.setValue(0)
            self.min_peaks.setValue(1)
            saved = self.window.settings.get("cluster_parameters", {}).get(unit, {})
            for key, control in (("amplitude", self.amplitude), ("baseline", self.baseline),
                                 ("max_amplitude", self.max_amplitude),
                                 ("fwhm_ms", self.width), ("threshold", self.threshold),
                                 ("min_peaks", self.min_peaks)):
                value = saved.get(key)
                if isinstance(value, (int, float)) and self.to_pa is not None:
                    if key in ("amplitude", "baseline", "max_amplitude"): value *= self.to_pa
                    control.setValue(value)
            self.baseline_mode.setCurrentIndex(0 if saved.get("baseline_auto", True) else 1)
            self.maximum_mode.setCurrentIndex(0 if saved.get("max_amplitude_auto", True) else 1)
        self.restoring_parameters = False
        self.update_samples()
        self.update_buttons()
        self.restore_batch_result()
        if self.batch_worker: self.set_batch_controls(True)

    def start(self):
        w = self.window
        if w.current_values is None or w.current_channel is None or self.workers or self.batch_worker or self.loading or self.to_pa is None: return
        self.invalidate()
        first, last = (0, len(w.current_values)) if self.scope.currentIndex() == 0 else w.current_indices
        w.settings.setdefault("cluster_parameters", {})[self.unit] = self.parameters()
        w._save_settings()
        worker = ClusterWorker(self.token, w.current_values[first:last], w.current_channel.dt, self.parameters(), first)
        self.workers.add(worker)
        self.update_buttons()
        worker.signals.done.connect(lambda payload: self.finished(worker, payload))
        worker.signals.failed.connect(lambda payload: self.finished(worker, payload, failed=True))
        self.run_button.setEnabled(False); self.status.setText("正在后台寻簇…")
        w.thread_pool.start(worker)

    def finished(self, worker, payload, failed=False):
        self.workers.discard(worker); self.update_buttons()
        token, result = payload
        if token != self.token: return
        if failed:
            self.status.setText(f"未完成：{result}"); return
        self.result = result
        dt = self.window.current_channel.dt
        self.table.setRowCount(len(result["rows"]))
        for i, row in enumerate(result["rows"]):
            a, b = row["start_index"], row["end_index_exclusive"]
            values = [f"{i + 1}{'*' if row['left_censored'] or row['right_censored'] else ''}",
                      f"{a * dt:.6f}", f"{b * dt:.6f}", f"{(b-a)*dt*1000:.3f}", str(row["n_seeds"])]
            for j, value in enumerate(values): self.table.setItem(i, j, QTableWidgetItem(value))
        baseline_pa = result['baseline'] * self.to_pa
        threshold_pa = (result['baseline'] + result['parameters']['amplitude']) * self.to_pa
        maximum_pa = result['parameters']['effective_max_amplitude'] * self.to_pa
        source = {"auto": "自动上限", "folder_auto": "文件夹自动上限",
                  "manual_fallback": "候选峰不足，采用手动上限", "manual": "手动上限"}.get(
                      result['parameters']['maximum_source'], "最大峰上限")
        if self.baseline_mode.currentIndex() == 0:
            self.baseline.blockSignals(True); self.baseline.setValue(baseline_pa); self.baseline.blockSignals(False)
        self.status.setText(f"找到 {len(result['rows'])} 个候选簇；每簇至少 {result['parameters']['min_peaks']} 峰；"
                            f"基线 {baseline_pa:.6g} pA；检测线 {threshold_pa:.6g} pA；"
                            f"{source} {maximum_pa:.6g} pA；排除 {result['rejected_clusters']} 个含极大值的簇。")
        self.draw_overlays()

    def update_buttons(self):
        self.refresh_file_screening()
        ready = not self.workers and not self.loading and self.to_pa is not None and self.batch_worker is None
        self.run_button.setEnabled(ready)
        if hasattr(self, "batch_button"):
            self.batch_button.setEnabled(ready and bool(self.window.files))

    def reset_file_names(self):
        self.file_annotations.clear()
        for i, path in enumerate(self.window.files):
            if i < self.file_combo.count():
                self.update_file_entry(i)

    def set_batch_controls(self, running):
        for control in (self.scope, self.baseline_mode, self.amplitude, self.maximum_mode,
                        self.max_amplitude, self.width, self.threshold, self.min_peaks):
            control.setEnabled(not running)
        self.baseline.setEnabled(not running and self.baseline_mode.currentIndex() == 1)
        self.max_amplitude.setEnabled(not running and self.maximum_mode.currentIndex() == 1)
        self.cancel_batch_button.setEnabled(running)
        self.update_buttons()

    def start_batch(self):
        w = self.window
        if self.batch_worker or self.workers or self.loading or self.to_pa is None or not w.files or w.current_channel is None: return
        self.scope.setCurrentIndex(0)
        self.invalidate(); self.batch_cache.clear(); self.reset_file_names(); self.batch_errors = []
        parameters = self.parameters()
        w.settings.setdefault("cluster_parameters", {})[self.unit] = parameters; w._save_settings()
        parameters = dict(parameters, amplitude=self.amplitude.value(), baseline=self.baseline.value(),
                          max_amplitude=self.max_amplitude.value())
        worker = BatchClusterWorker(list(w.files), w.current_channel.key, parameters)
        self.batch_worker = worker
        self.batch_folder = w.data_folder
        self.batch_progress.setRange(0, len(w.files)); self.batch_progress.setValue(0); self.batch_progress.show()
        self.batch_status.setText(f"正在分析 {len(w.files)} 个文件的完整记录…")
        self.batch_status.setToolTip("")
        self.set_batch_controls(True)
        worker.signals.item.connect(lambda result: self.batch_item(worker, result))
        worker.signals.done.connect(lambda result: self.batch_done(worker, result))
        w.thread_pool.start(worker)

    def cancel_batch(self):
        if self.batch_worker:
            self.batch_worker.cancelled.set()
            self.cancel_batch_button.setEnabled(False)
            self.batch_status.setText("正在停止；已完成文件的候选会保留。")

    def batch_item(self, worker, payload):
        if worker is not self.batch_worker or self.window.data_folder != self.batch_folder or worker.cancelled.is_set(): return
        path = payload["path"]
        self.batch_progress.setValue(payload["index"])
        index = payload["index"] - 1
        if "error" in payload:
            self.batch_errors.append(f"{path.name}：{payload['error']}")
            self.file_annotations[path] = ("[失败]", self.batch_errors[-1])
        else:
            self.batch_cache[(str(path.resolve()), payload["channel"])] = payload
            count = len(payload["result"]["rows"])
            self.file_annotations[path] = (f"[{count} 簇]", "")
            if not self.loading and path == self.window.current_path: self.restore_batch_result()
        self.update_file_entry(index)
        self.batch_status.setText(f"已处理 {payload['index']} / {len(worker.files)}：{path.name}；失败 {len(self.batch_errors)}")
        self.batch_status.setToolTip("\n".join(self.batch_errors))

    def batch_done(self, worker, result):
        if worker is not self.batch_worker: return
        self.batch_worker = None; self.set_batch_controls(False)
        if self.window.data_folder != self.batch_folder:
            self.batch_status.setText("已切换文件夹，原批量任务已停止。")
            return
        completed = len(self.batch_cache)
        self.batch_status.setText(f"{'已停止' if result['cancelled'] else '寻簇完成'}：成功 {completed} 个文件，失败 {len(self.batch_errors)} 个。切换文件即可查看候选。"
                                 + (f"\n最近错误：{self.batch_errors[-1]}" if self.batch_errors else ""))

    def restore_batch_result(self):
        w = self.window
        if w.current_path is None or w.current_channel is None: return
        key = (str(w.current_path.resolve()), w.current_channel.key)
        entry = self.batch_cache.get(key)
        if entry is None: return
        try:
            if file_stamp(w.current_path) != entry["stamp"]:
                self.batch_cache.pop(key, None)
                self.file_annotations.pop(w.current_path, None)
                row = w.file_list.currentRow()
                if row >= 0: self.update_file_entry(row)
                self.status.setText("文件已更新，请重新寻簇。")
                return
        except OSError:
            return
        result = entry["result"]; parameters = result["parameters"]
        self.restoring_parameters = True
        self.scope.setCurrentIndex(0)
        self.baseline_mode.setCurrentIndex(0 if parameters["baseline_auto"] else 1)
        self.amplitude.setValue(parameters["amplitude"] * self.to_pa)
        self.maximum_mode.setCurrentIndex(0 if parameters.get("max_amplitude_auto", True) else 1)
        self.max_amplitude.setValue(parameters.get("max_amplitude", 1000 / self.to_pa) * self.to_pa)
        self.baseline.setValue(parameters["baseline"] * self.to_pa)
        self.width.setValue(parameters["fwhm_ms"]); self.threshold.setValue(parameters["threshold"])
        self.min_peaks.setValue(parameters.get("min_peaks", 1))
        self.restoring_parameters = False
        self.clear_overlays()
        self.finished(None, (self.token, result))
        if self.batch_worker: self.set_batch_controls(True)

    def draw_overlays(self):
        self.clear_overlays()
        if not self.result: return
        w = self.window; dt = w.current_channel.dt
        # Draw intervals in one graphics item per plot, keeping large candidate sets responsive.
        for plot in (w.overview_plot, w.detail_plot):
            item = ClusterBands(self.result["rows"], dt, self.choose_row)
            plot.addItem(item, ignoreBounds=True); self.overlays.append((plot, item))
            line = pg.InfiniteLine(pos=self.result["baseline"] + self.result["parameters"]["amplitude"],
                                   angle=0, pen=pg.mkPen("#E5A93D", style=Qt.DashLine))
            plot.addItem(line, ignoreBounds=True); self.overlays.append((plot, line))

    def select(self, row, *_):
        if not self.result or not 0 <= row < len(self.result["rows"]): return
        record = self.result["rows"][row]; w = self.window; dt = w.current_channel.dt
        start, end = record["start_index"] * dt, record["end_index_exclusive"] * dt
        w.region.setRegion((start, min(end, (len(w.current_values)-1)*dt)))
        w.on_region_changed()
        # Context is display-only; the overview region and saved indices remain the candidate.
        margin = max((end-start)*0.2, dt*4)
        left, right = max(0, start-margin), min((len(w.current_values)-1)*dt, end+margin)
        first, last = max(0, int(left/dt)), min(len(w.current_values), int(right/dt)+1)
        x, y = minmax_envelope(w.current_values[first:last], dt, start_index=first, max_bins=8000)
        w.detail_curve.setData(x, y)
        w.detail_plot.setXRange(left, right, padding=0)
        bounds = w.detail_amplitude_bounds(w.detail_view_box.viewRange()[0])
        if bounds: w.detail_plot.setYRange(*bounds, padding=0)

    def navigate(self, direction):
        if self.table.rowCount(): self.table.selectRow(max(0, min(self.table.rowCount()-1, self.table.currentRow()+direction)))

    def choose_row(self, row):
        if self.table.currentRow() == row: self.select(row)
        else: self.table.selectRow(row)

    def save(self):
        if self.result is None or self.table.currentRow() < 0: return
        self.window.add_current_region()


class ClusterBands(pg.GraphicsObject):
    def __init__(self, rows, dt, select):
        super().__init__()
        self.intervals = [(r["start_index"]*dt, r["end_index_exclusive"]*dt) for r in rows]
        self.select = select
        self.setZValue(-5)

    def boundingRect(self):
        from PySide6.QtCore import QRectF
        return QRectF(self.viewRect()) if self.getViewBox() else QRectF()

    def paint(self, painter, *_):
        from PySide6.QtCore import QRectF
        rect = self.viewRect()
        painter.setPen(Qt.NoPen); painter.setBrush(pg.mkBrush(65, 165, 180, 45))
        for a, b in self.intervals:
            if b >= rect.left() and a <= rect.right():
                painter.drawRect(QRectF(max(a, rect.left()), rect.top(), min(b, rect.right())-max(a, rect.left()), rect.height()))

    def viewRangeChanged(self):
        self.prepareGeometryChange(); self.update()

    def mouseClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            for i, (a, b) in enumerate(self.intervals):
                if a <= event.pos().x() < b:
                    event.accept(); self.select(i); return
        event.ignore()
