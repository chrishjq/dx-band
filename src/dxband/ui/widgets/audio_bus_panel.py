# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from typing import Literal

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from dxband.audio.output_device import AudioOutputDevice
from dxband.constants import TrackKind
from dxband.ui.page_layout import BUTTON_ROW_SPACING
from dxband.ui.services.settings_service import CUE_CHANNEL_TARGETS, CueOutputTarget

TRACK_LABELS: dict[TrackKind, str] = {
    TrackKind.VOCALS: "人声",
    TrackKind.DRUMS: "鼓组",
    TrackKind.BASS: "贝斯",
    TrackKind.GUITAR: "吉他",
    TrackKind.PIANO: "钢琴",
    TrackKind.OTHER: "其他",
}

CHANNEL_SPLIT_LABELS: dict[Literal["left", "right"], str] = {
    "left": "左声道",
    "right": "右声道",
}


class AudioBusPanel(QWidget):
    """主输出 / 耳返：设备、可选轨道勾选与音量。"""

    changed = Signal()

    def __init__(
        self,
        title: str,
        parent: QWidget | None = None,
        *,
        default_device_label: str = "系统默认设备",
        show_track_routing: bool = True,
        show_metronome: bool = False,
        show_volume: bool = False,
        show_metronome_volume: bool = False,
        disable_controls_when_unused: bool = False,
        channel_split_options: bool = False,
    ) -> None:
        super().__init__(parent)
        self._default_device_label = default_device_label
        self._show_track_routing = show_track_routing
        self._disable_controls_when_unused = disable_controls_when_unused
        self._channel_split_options = channel_split_options
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        layout = self._layout

        heading = QLabel(title, self)
        heading.setObjectName("settingsBusHeading")
        layout.addWidget(heading)

        device_caption = QLabel("输出设备", self)
        device_caption.setObjectName("settingsFieldLabel")
        layout.addWidget(device_caption)
        self.device_combo = QComboBox(self)
        layout.addWidget(self.device_combo)

        self.track_checks: dict[TrackKind, QCheckBox] = {}
        self.metronome_check: QCheckBox | None = None
        if show_track_routing:
            tracks_caption = QLabel("输出轨道", self)
            tracks_caption.setObjectName("settingsFieldLabel")
            layout.addWidget(tracks_caption)
            track_row = QHBoxLayout()
            track_row.setContentsMargins(0, 0, 0, 0)
            track_row.setSpacing(BUTTON_ROW_SPACING)
            for track in TrackKind:
                check = QCheckBox(TRACK_LABELS[track], self)
                check.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                check.toggled.connect(lambda _checked: self.changed.emit())
                self.track_checks[track] = check
                track_row.addWidget(check)
            if show_metronome:
                self.metronome_check = QCheckBox("拍子机", self)
                self.metronome_check.setSizePolicy(
                    QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed
                )
                self.metronome_check.toggled.connect(lambda _checked: self.changed.emit())
                track_row.addWidget(self.metronome_check)
            track_row.addStretch(1)
            layout.addLayout(track_row)
        elif show_metronome:
            self.metronome_check = QCheckBox("拍子机", self)
            self.metronome_check.toggled.connect(lambda _checked: self.changed.emit())
            layout.addWidget(self.metronome_check)

        self.volume_slider: QSlider | None = None
        self.volume_value_label: QLabel | None = None
        if show_volume:
            self.volume_slider, self.volume_value_label = self._add_volume_row(
                "耳返音量",
                "耳返轨道音量",
            )

        self.metronome_volume_slider: QSlider | None = None
        self.metronome_volume_value_label: QLabel | None = None
        if show_metronome_volume:
            self.metronome_volume_slider, self.metronome_volume_value_label = (
                self._add_volume_row("拍子机音量", "耳返拍子机音量，独立于轨道音量")
            )

        self.device_combo.currentIndexChanged.connect(self._device_changed)
        self._refresh_controls_enabled()

    def _device_changed(self, _index: int = 0) -> None:
        self._refresh_controls_enabled()
        self.changed.emit()

    def _refresh_controls_enabled(self) -> None:
        """耳返选「不使用」时禁用轨道勾选与音量。"""
        if not self._disable_controls_when_unused:
            return
        enabled = self.selected_device() is not None
        for check in self.track_checks.values():
            check.setEnabled(enabled)
        if self.metronome_check is not None:
            self.metronome_check.setEnabled(enabled)
        if self.volume_slider is not None:
            self.volume_slider.setEnabled(enabled)
        if self.metronome_volume_slider is not None:
            self.metronome_volume_slider.setEnabled(enabled)

    def _add_volume_row(self, caption: str, tooltip: str) -> tuple[QSlider, QLabel]:
        caption_label = QLabel(caption, self)
        caption_label.setObjectName("settingsFieldLabel")
        self._layout.addWidget(caption_label)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(BUTTON_ROW_SPACING)
        slider = QSlider(Qt.Orientation.Horizontal, self)
        slider.setRange(0, 100)
        slider.setValue(85)
        slider.setToolTip(tooltip)
        value_label = QLabel("85%", self)
        value_label.setObjectName("volumeValue")
        value_label.setMinimumWidth(40)
        value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        def on_changed(value: int, label: QLabel = value_label) -> None:
            label.setText(f"{value}%")
            self.changed.emit()

        slider.valueChanged.connect(on_changed)
        row.addWidget(slider, 1)
        row.addWidget(value_label)
        self._layout.addLayout(row)
        return slider, value_label

    def set_devices(
        self,
        devices: tuple[AudioOutputDevice, ...],
        selected_device: CueOutputTarget = None,
        *,
        preferred_name: str | None = None,
    ) -> None:
        preferred_device = (
            self.device_combo.currentData()
            if selected_device is None and self.device_combo.count() > 0
            else selected_device
        )
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        self.device_combo.addItem(self._default_device_label, None)
        selected_index = 0
        name_match_index = 0
        next_index = 1
        if self._channel_split_options:
            for channel in CUE_CHANNEL_TARGETS:
                self.device_combo.addItem(CHANNEL_SPLIT_LABELS[channel], channel)
                if preferred_device == channel:
                    selected_index = next_index
                next_index += 1
        for device in devices:
            self.device_combo.addItem(f"{device.name}（{device.channels} 声道）", device.index)
            if preferred_name is not None and device.name == preferred_name and name_match_index == 0:
                name_match_index = next_index
            elif (
                preferred_name is None
                and isinstance(preferred_device, int)
                and device.index == preferred_device
            ):
                selected_index = next_index
            next_index += 1
        if preferred_name is not None and preferred_device not in CUE_CHANNEL_TARGETS:
            selected_index = name_match_index
        self.device_combo.setCurrentIndex(selected_index)
        self.device_combo.blockSignals(False)
        self._refresh_controls_enabled()

    def selected_device(self) -> CueOutputTarget:
        return self.device_combo.currentData()

    def selected_device_name(self) -> str | None:
        selected = self.selected_device()
        if selected is None or selected in CUE_CHANNEL_TARGETS:
            return None
        text = self.device_combo.currentText()
        if "（" in text:
            return text.split("（", 1)[0]
        return text or None

    def set_routing(
        self,
        tracks: frozenset[TrackKind] | set[TrackKind],
        *,
        metronome: bool = True,
        volume: float | None = None,
        metronome_volume: float | None = None,
    ) -> None:
        for track, check in self.track_checks.items():
            check.blockSignals(True)
            check.setChecked(track in tracks)
            check.blockSignals(False)
        if self.metronome_check is not None:
            self.metronome_check.blockSignals(True)
            self.metronome_check.setChecked(metronome)
            self.metronome_check.blockSignals(False)
        if volume is not None and self.volume_slider is not None:
            self._set_slider_percent(self.volume_slider, self.volume_value_label, volume)
        if metronome_volume is not None and self.metronome_volume_slider is not None:
            self._set_slider_percent(
                self.metronome_volume_slider,
                self.metronome_volume_value_label,
                metronome_volume,
            )

    @staticmethod
    def _set_slider_percent(
        slider: QSlider,
        label: QLabel | None,
        volume: float,
    ) -> None:
        percent = max(0, min(100, round(volume * 100)))
        slider.blockSignals(True)
        slider.setValue(percent)
        slider.blockSignals(False)
        if label is not None:
            label.setText(f"{percent}%")

    def selected_tracks(self) -> frozenset[TrackKind]:
        if not self._show_track_routing:
            return frozenset(TrackKind)
        return frozenset(
            track for track, check in self.track_checks.items() if check.isChecked()
        )

    def metronome_enabled(self) -> bool:
        if self.metronome_check is None:
            return True
        return self.metronome_check.isChecked()

    def volume(self) -> float:
        if self.volume_slider is None:
            return 1.0
        return self.volume_slider.value() / 100.0

    def metronome_volume(self) -> float:
        if self.metronome_volume_slider is None:
            return 1.0
        return self.metronome_volume_slider.value() / 100.0
