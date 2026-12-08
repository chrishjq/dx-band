# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Minimal beat-calibration tab widget with automatic stem beat analysis."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from dxband.analysis.beat_calibration import (
    BeatGridCalibration,
    adjust_existing_beat_grid,
    build_downbeats,
    estimate_bpm_from_beats,
    select_best_downbeat_offset,
)
from dxband.ui.page_layout import set_button_icon

METER_OPTIONS: tuple[tuple[str, int], ...] = (
    ("4/4 拍", 4),
    ("3/4 拍", 3),
    ("6/8 拍", 6),
    ("2/4 拍", 2),
)


class BeatCalibrationWidget(QWidget):
    """Auto-analyze beats from stems, with simple meter and half/double-speed controls."""

    auto_analyze_requested = Signal(int)
    preview_metronome_changed = Signal(bool, object)

    def __init__(
        self,
        *,
        bpm: int,
        beat_times_ms: Sequence[int],
        downbeat_times_ms: Sequence[int],
        beats_per_bar: int | None,
        duration_ms: int,
        chord_change_ms: Sequence[int] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._duration_ms = max(1, duration_ms)
        self._chord_change_ms = tuple(int(t) for t in chord_change_ms)
        self._dirty = False
        self._busy = False

        initial_meter = beats_per_bar if beats_per_bar in {2, 3, 4, 6} else 4
        initial_beats = tuple(int(t) for t in beat_times_ms)
        initial_downbeats = (
            tuple(int(t) for t in downbeat_times_ms)
            if downbeat_times_ms
            else build_downbeats(initial_beats, initial_meter, 0)
        )
        self._baseline = BeatGridCalibration(
            bpm=max(20, min(400, int(bpm))),
            beats_per_bar=initial_meter,
            beat_times_ms=initial_beats,
            downbeat_times_ms=initial_downbeats,
        )
        self._current = self._baseline

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 8, 0, 0)
        root.setSpacing(12)

        # 1. Status & live preview card
        status_card = QFrame(self)
        status_card.setObjectName("editorPanel")
        status_layout = QHBoxLayout(status_card)
        status_layout.setContentsMargins(16, 12, 16, 12)
        status_layout.setSpacing(12)
        self.summary_label = QLabel("", status_card)
        status_layout.addWidget(self.summary_label, 1)
        self.preview_metronome_button = QPushButton("试听拍子机", status_card)
        self.preview_metronome_button.setCheckable(True)
        set_button_icon(self.preview_metronome_button, "chord.svg")
        self.preview_metronome_button.setToolTip(
            "开启后，在上方试听区播放歌曲时会按当前拍点实时打拍"
        )
        self.preview_metronome_button.toggled.connect(self._on_preview_toggled)
        status_layout.addWidget(self.preview_metronome_button)
        root.addWidget(status_card)

        # 2. Automatic analysis & simple controls card
        controls_card = QFrame(self)
        controls_card.setObjectName("editorPanel")
        controls_layout = QVBoxLayout(controls_card)
        controls_layout.setContentsMargins(16, 14, 16, 14)
        controls_layout.setSpacing(12)

        section_title = QLabel("自动拍点分析与快捷调整", controls_card)
        section_title.setObjectName("sectionLabel")
        controls_layout.addWidget(section_title)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)

        self.auto_analyze_button = QPushButton("智能分析拍点", controls_card)
        self.auto_analyze_button.setProperty("role", "primary")
        set_button_icon(self.auto_analyze_button, "analyze.svg")
        self.auto_analyze_button.setToolTip(
            "结合鼓组、贝斯、钢琴分轨自动识别真实拍点和重拍位置"
        )
        self.auto_analyze_button.clicked.connect(self._request_auto_analyze)
        action_row.addWidget(self.auto_analyze_button)

        action_row.addWidget(QLabel("拍号", controls_card))
        self.meter_combo = QComboBox(controls_card)
        for label, value in METER_OPTIONS:
            self.meter_combo.addItem(label, value)
        self.meter_combo.currentIndexChanged.connect(self._on_meter_changed)
        action_row.addWidget(self.meter_combo)

        action_row.addStretch(1)
        controls_layout.addLayout(action_row)

        ratio_row = QHBoxLayout()
        ratio_row.setSpacing(8)
        ratio_row.addWidget(QLabel("速度倍率", controls_card))

        self.half_speed_button = QPushButton("÷2", controls_card)
        set_button_icon(self.half_speed_button, "rewind.svg")
        self.half_speed_button.clicked.connect(lambda: self._apply_ratio(0.5))
        ratio_row.addWidget(self.half_speed_button)

        self.double_speed_button = QPushButton("×2", controls_card)
        set_button_icon(self.double_speed_button, "forward.svg")
        self.double_speed_button.clicked.connect(lambda: self._apply_ratio(2.0))
        ratio_row.addWidget(self.double_speed_button)

        self.div3_button = QPushButton("÷3", controls_card)
        set_button_icon(self.div3_button, "rewind.svg")
        self.div3_button.clicked.connect(lambda: self._apply_ratio(1.0 / 3.0))
        ratio_row.addWidget(self.div3_button)

        self.mul3_button = QPushButton("×3", controls_card)
        set_button_icon(self.mul3_button, "forward.svg")
        self.mul3_button.clicked.connect(lambda: self._apply_ratio(3.0))
        ratio_row.addWidget(self.mul3_button)

        self.div6_button = QPushButton("÷6", controls_card)
        set_button_icon(self.div6_button, "rewind.svg")
        self.div6_button.clicked.connect(lambda: self._apply_ratio(1.0 / 6.0))
        ratio_row.addWidget(self.div6_button)

        self.mul6_button = QPushButton("×6", controls_card)
        set_button_icon(self.mul6_button, "forward.svg")
        self.mul6_button.clicked.connect(lambda: self._apply_ratio(6.0))
        ratio_row.addWidget(self.mul6_button)

        ratio_row.addStretch(1)
        controls_layout.addLayout(ratio_row)

        hint = QLabel(
            "提示：先点击「智能分析拍点」从鼓/贝斯/钢琴分轨自动识别拍点，"
            "如需调整只需选择拍号或切换速度倍率，开启「试听拍子机」核对无误后"
            "直接点击右下角「保存修改」即可自动刷新谱面并保存。",
            controls_card,
        )
        hint.setObjectName("mutedText")
        hint.setWordWrap(True)
        controls_layout.addWidget(hint)
        root.addWidget(controls_card)

        # 3. Bottom actions
        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.reset_button = QPushButton("恢复原拍点", self)
        set_button_icon(self.reset_button, "undo.svg")
        self.reset_button.clicked.connect(self._reset_to_baseline)
        footer.addWidget(self.reset_button)
        footer.addStretch(1)
        root.addLayout(footer)
        root.addStretch(1)

        self._ratio_buttons: tuple[tuple[QPushButton, float], ...] = (
            (self.half_speed_button, 0.5),
            (self.double_speed_button, 2.0),
            (self.div3_button, 1.0 / 3.0),
            (self.mul3_button, 3.0),
            (self.div6_button, 1.0 / 6.0),
            (self.mul6_button, 6.0),
        )
        self._action_buttons: tuple[QPushButton, ...] = (
            self.auto_analyze_button,
            self.half_speed_button,
            self.double_speed_button,
            self.div3_button,
            self.mul3_button,
            self.div6_button,
            self.mul6_button,
            self.reset_button,
        )
        self._sync_controls_from_current()

    @property
    def calibration(self) -> BeatGridCalibration:
        return self._current

    @property
    def has_unapplied_changes(self) -> bool:
        return self._dirty

    def reset_baseline(
        self,
        *,
        bpm: int,
        beat_times_ms: Sequence[int],
        downbeat_times_ms: Sequence[int],
        beats_per_bar: int | None,
    ) -> None:
        meter = beats_per_bar if beats_per_bar in {2, 3, 4, 6} else 4
        beats = tuple(int(t) for t in beat_times_ms)
        downbeats = (
            tuple(int(t) for t in downbeat_times_ms)
            if downbeat_times_ms
            else build_downbeats(beats, meter, 0)
        )
        self._baseline = BeatGridCalibration(
            bpm=max(20, min(400, int(bpm))),
            beats_per_bar=meter,
            beat_times_ms=beats,
            downbeat_times_ms=downbeats,
        )
        self._current = self._baseline
        self._dirty = False
        self._sync_controls_from_current()

    def set_busy(self, running: bool) -> None:
        self._busy = running
        for button in self._action_buttons:
            button.setEnabled(not running)
        self.meter_combo.setEnabled(not running)
        if not running:
            self._update_ratio_buttons_enabled()

    def apply_auto_analysis_result(self, calibration: BeatGridCalibration) -> None:
        self.set_busy(False)
        self._set_current(calibration, dirty=True)

    def show_auto_analysis_error(self, _message: str) -> None:
        self.set_busy(False)

    def mark_applied(self) -> None:
        self._baseline = self._current
        self._dirty = False
        self._update_summary()

    def _selected_meter(self) -> int:
        value = self.meter_combo.currentData()
        return int(value) if isinstance(value, int) else 4

    def _sync_controls_from_current(self) -> None:
        meter = self._current.beats_per_bar
        self.meter_combo.blockSignals(True)
        idx = self.meter_combo.findData(meter)
        if idx >= 0:
            self.meter_combo.setCurrentIndex(idx)
        self.meter_combo.blockSignals(False)
        self._update_summary()
        self._update_ratio_buttons_enabled()

    def _can_apply_ratio(self, ratio: float) -> bool:
        beats = self._current.beat_times_ms
        if len(beats) < 2:
            return False
        prospective_bpm = estimate_bpm_from_beats(beats) * ratio
        if not (20.0 <= prospective_bpm <= 400.0):
            return False
        if ratio < 1.0:
            step = max(1, round(1.0 / ratio))
            if len(beats[::step]) < 4:
                return False
        return True

    def _update_ratio_buttons_enabled(self) -> None:
        for button, ratio in self._ratio_buttons:
            button.setEnabled(not self._busy and self._can_apply_ratio(ratio))

    def _set_current(self, calibration: BeatGridCalibration, *, dirty: bool) -> None:
        self._current = calibration
        self._dirty = dirty
        self._sync_controls_from_current()
        if self.preview_metronome_button.isChecked():
            self.preview_metronome_changed.emit(True, self._current)

    def _update_summary(self) -> None:
        meter_label = {2: "2/4 拍", 3: "3/4 拍", 4: "4/4 拍", 6: "6/8 拍"}.get(
            self._current.beats_per_bar, f"{self._current.beats_per_bar}/4 拍"
        )
        suffix = "（待保存）" if self._dirty else ""
        self.summary_label.setText(
            f"当前拍点：{self._current.bpm} BPM · {meter_label} · "
            f"{len(self._current.beat_times_ms)} 拍 / "
            f"{len(self._current.downbeat_times_ms)} 小节{suffix}"
        )

    def _on_preview_toggled(self, checked: bool) -> None:
        self.preview_metronome_changed.emit(checked, self._current)

    def _on_meter_changed(self, _index: int) -> None:
        meter = self._selected_meter()
        offset = select_best_downbeat_offset(
            self._current.beat_times_ms,
            meter,
            chord_change_ms=self._chord_change_ms,
            beat_weights=self._current.beat_weights,
        )
        downbeats = build_downbeats(self._current.beat_times_ms, meter, offset)
        updated = BeatGridCalibration(
            bpm=self._current.bpm,
            beats_per_bar=meter,
            beat_times_ms=self._current.beat_times_ms,
            downbeat_times_ms=downbeats,
            beat_weights=self._current.beat_weights,
        )
        self._set_current(updated, dirty=True)

    def _apply_ratio(self, ratio: float) -> None:
        if not self._can_apply_ratio(ratio):
            return
        meter = self._selected_meter()
        preliminary = adjust_existing_beat_grid(
            self._current.beat_times_ms,
            self._duration_ms,
            beats_per_bar=meter,
            tempo_ratio=ratio,
            beat_weights=self._current.beat_weights,
        )
        offset = select_best_downbeat_offset(
            preliminary.beat_times_ms,
            meter,
            chord_change_ms=self._chord_change_ms,
            beat_weights=preliminary.beat_weights,
        )
        updated = BeatGridCalibration(
            bpm=preliminary.bpm,
            beats_per_bar=meter,
            beat_times_ms=preliminary.beat_times_ms,
            downbeat_times_ms=build_downbeats(preliminary.beat_times_ms, meter, offset),
            beat_weights=preliminary.beat_weights,
        )
        self._set_current(updated, dirty=True)

    def _request_auto_analyze(self) -> None:
        self.set_busy(True)
        self.auto_analyze_requested.emit(self._selected_meter())

    def _reset_to_baseline(self) -> None:
        self._set_current(self._baseline, dirty=False)
