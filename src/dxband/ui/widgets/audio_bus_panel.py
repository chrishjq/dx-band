# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from dxband.audio.output_device import AudioOutputDevice
from dxband.constants import TrackKind
from dxband.ui.page_layout import BUTTON_ROW_SPACING

TRACK_LABELS: dict[TrackKind, str] = {
    TrackKind.VOCALS: "人声",
    TrackKind.DRUMS: "鼓组",
    TrackKind.BASS: "贝斯",
    TrackKind.GUITAR: "吉他",
    TrackKind.PIANO: "钢琴",
    TrackKind.OTHER: "其他",
}


class AudioBusPanel(QFrame):
    """主输出 / 耳返：选择设备并勾选进入该总线的轨道。"""

    changed = Signal()

    def __init__(self, title: str, subtitle: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsBusPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        heading = QLabel(title, self)
        heading.setObjectName("settingsPanelTitle")
        layout.addWidget(heading)
        detail = QLabel(subtitle, self)
        detail.setObjectName("settingsPanelSubtitle")
        detail.setWordWrap(True)
        layout.addWidget(detail)

        device_caption = QLabel("输出设备", self)
        device_caption.setObjectName("settingsFieldLabel")
        layout.addWidget(device_caption)
        self.device_combo = QComboBox(self)
        layout.addWidget(self.device_combo)

        tracks_caption = QLabel("输出轨道", self)
        tracks_caption.setObjectName("settingsFieldLabel")
        layout.addWidget(tracks_caption)
        track_grid = QGridLayout()
        track_grid.setContentsMargins(0, 0, 0, 0)
        track_grid.setHorizontalSpacing(BUTTON_ROW_SPACING)
        track_grid.setVerticalSpacing(4)
        self.track_checks: dict[TrackKind, QCheckBox] = {}
        for index, track in enumerate(TrackKind):
            check = QCheckBox(TRACK_LABELS[track], self)
            check.toggled.connect(lambda _checked: self.changed.emit())
            self.track_checks[track] = check
            track_grid.addWidget(check, index // 2, index % 2)
        layout.addLayout(track_grid)

        self.metronome_check = QCheckBox("拍子机", self)
        self.metronome_check.toggled.connect(lambda _checked: self.changed.emit())
        layout.addWidget(self.metronome_check)
        layout.addStretch(1)

        self.device_combo.currentIndexChanged.connect(lambda _index: self.changed.emit())

    def set_devices(
        self,
        devices: tuple[AudioOutputDevice, ...],
        selected_device: int | None,
        *,
        preferred_name: str | None = None,
    ) -> None:
        preferred_device = (
            self.device_combo.currentData()
            if selected_device is None and self.device_combo.count() > 0
            else selected_device
        )
        if preferred_name is None and preferred_device is not None:
            # Keep previous selection by index when preferred_name not supplied.
            preferred_name = None
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        self.device_combo.addItem("系统默认设备", None)
        selected_index = 0
        name_match_index = 0
        for index, device in enumerate(devices, start=1):
            self.device_combo.addItem(f"{device.name}（{device.channels} 声道）", device.index)
            if preferred_name is not None and device.name == preferred_name and name_match_index == 0:
                name_match_index = index
            elif preferred_name is None and device.index == preferred_device:
                selected_index = index
        if preferred_name is not None:
            selected_index = name_match_index
        self.device_combo.setCurrentIndex(selected_index)
        self.device_combo.blockSignals(False)

    def selected_device(self) -> int | None:
        return self.device_combo.currentData()

    def selected_device_name(self) -> str | None:
        selected = self.selected_device()
        if selected is None:
            return None
        text = self.device_combo.currentText()
        if "（" in text:
            return text.split("（", 1)[0]
        return text or None

    def set_routing(
        self,
        tracks: frozenset[TrackKind] | set[TrackKind],
        *,
        metronome: bool,
    ) -> None:
        for track, check in self.track_checks.items():
            check.blockSignals(True)
            check.setChecked(track in tracks)
            check.blockSignals(False)
        self.metronome_check.blockSignals(True)
        self.metronome_check.setChecked(metronome)
        self.metronome_check.blockSignals(False)

    def selected_tracks(self) -> frozenset[TrackKind]:
        return frozenset(
            track for track, check in self.track_checks.items() if check.isChecked()
        )

    def metronome_enabled(self) -> bool:
        return self.metronome_check.isChecked()
