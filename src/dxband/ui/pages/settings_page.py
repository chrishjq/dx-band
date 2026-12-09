# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from html import escape
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QHideEvent, QPixmap, QShowEvent
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from dxband.audio.output_device import AudioOutputDevice
from dxband.constants import TrackKind
from dxband.creation.model_download import ModelRoleStatus
from dxband.services.ffmpeg_tools import FFmpegStatus
from dxband.ui.page_layout import (
    BUTTON_ROW_SPACING,
    add_page_header,
    create_page_layout,
    set_button_icon,
)
from dxband.ui.public_messages import public_message
from dxband.ui.services.audience_font_library import AudienceFontResource
from dxband.ui.services.background_video_library import BackgroundVideoResource
from dxband.ui.services.settings_service import (
    CHANNEL_MODES,
    ApplicationSettings,
    ChannelMode,
    MixerSettings,
)
from dxband.ui.widgets.audio_bus_panel import AudioBusPanel


class SettingsPage(QWidget):
    save_requested = Signal(object)
    language_changed = Signal(str)
    channel_mode_changed = Signal(str)
    mixer_routing_changed = Signal(object)
    refresh_output_devices_requested = Signal()
    missing_resources_download_requested = Signal()
    check_update_requested = Signal()
    open_update_link_requested = Signal()
    background_video_upload_requested = Signal(object)
    background_video_delete_requested = Signal(str)
    audience_font_changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._output_devices: tuple[AudioOutputDevice, ...] = ()
        layout = create_page_layout(self)
        add_page_header(
            layout,
            self,
            "设置",
            "工作站、音频设备与演出显示 · 更改自动保存",
        )

        workspace = QHBoxLayout()
        workspace.setSpacing(14)

        audio_panel = QFrame(self)
        audio_panel.setObjectName("settingsPanel")
        audio_panel.setFixedWidth(300)
        audio_layout = QVBoxLayout(audio_panel)
        audio_layout.setContentsMargins(17, 16, 17, 17)
        audio_layout.setSpacing(12)
        audio_title = QLabel("通用", audio_panel)
        audio_title.setObjectName("settingsPanelTitle")
        audio_subtitle = QLabel("语言与歌曲库", audio_panel)
        audio_subtitle.setObjectName("settingsPanelSubtitle")
        audio_layout.addWidget(audio_title)
        audio_layout.addWidget(audio_subtitle)
        audio_layout.addSpacing(7)

        language_caption = QLabel("语言", audio_panel)
        language_caption.setObjectName("settingsFieldLabel")
        audio_layout.addWidget(language_caption)
        self.language_combo = QComboBox(audio_panel)
        self.language_combo.addItem("简体中文", "zh")
        self.language_combo.addItem("English", "en")
        self.language_combo.currentIndexChanged.connect(
            lambda _index: self.language_changed.emit(str(self.language_combo.currentData()))
        )
        audio_layout.addWidget(self.language_combo)
        audio_layout.addSpacing(10)

        library_caption = QLabel("歌曲库目录", audio_panel)
        library_caption.setObjectName("settingsFieldLabel")
        audio_layout.addWidget(library_caption)
        library_row = QHBoxLayout()
        library_row.setSpacing(BUTTON_ROW_SPACING)
        self.library_edit = QLineEdit(self)
        self.library_edit.setPlaceholderText("选择歌曲资料库目录")
        choose_button = QPushButton("选择…", audio_panel)
        set_button_icon(choose_button, "folder.svg")
        choose_button.setObjectName("settingsCompactButton")
        choose_button.clicked.connect(self._choose_library)
        library_row.addWidget(self.library_edit, 1)
        library_row.addWidget(choose_button)
        audio_layout.addLayout(library_row)
        audio_layout.addSpacing(14)

        self.update_section = QWidget(audio_panel)
        update_section_layout = QVBoxLayout(self.update_section)
        update_section_layout.setContentsMargins(0, 0, 0, 0)
        update_section_layout.setSpacing(8)
        update_header = QHBoxLayout()
        update_header.setSpacing(6)
        update_caption = QLabel("系统更新", self.update_section)
        update_caption.setObjectName("settingsFieldLabel")
        self.update_version_label = QLabel("", self.update_section)
        self.update_version_label.setObjectName("settingsPanelSubtitle")
        update_header.addWidget(update_caption)
        update_header.addStretch(1)
        update_header.addWidget(self.update_version_label)
        update_section_layout.addLayout(update_header)
        self.update_status_label = QLabel(
            "检查到新版本后可获取网盘下载链接；如需帮助可联系客服",
            self.update_section,
        )
        self.update_status_label.setObjectName("settingsPanelSubtitle")
        self.update_status_label.setWordWrap(True)
        self.update_status_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
        )
        self.update_status_label.setOpenExternalLinks(True)
        update_section_layout.addWidget(self.update_status_label)
        update_actions = QHBoxLayout()
        update_actions.setSpacing(BUTTON_ROW_SPACING)
        self.check_update_button = QPushButton("检查更新", self.update_section)
        set_button_icon(self.check_update_button, "refresh.svg")
        self.check_update_button.setObjectName("settingsCompactButton")
        self.check_update_button.clicked.connect(self.check_update_requested)
        self.open_update_link_button = QPushButton("打开下载链接", self.update_section)
        set_button_icon(self.open_update_link_button, "import.svg")
        self.open_update_link_button.setObjectName("settingsCompactButton")
        self.open_update_link_button.setProperty("role", "primary")
        self.open_update_link_button.setVisible(False)
        self.open_update_link_button.clicked.connect(self.open_update_link_requested)
        update_actions.addWidget(self.check_update_button)
        update_actions.addWidget(self.open_update_link_button)
        update_actions.addStretch(1)
        update_section_layout.addLayout(update_actions)
        audio_layout.addWidget(self.update_section)
        audio_layout.addSpacing(12)

        # 仅在缺失创建资源时显示；就绪时整块隐藏，详情走底部状态提示。
        self.resources_section = QWidget(audio_panel)
        resources_section_layout = QVBoxLayout(self.resources_section)
        resources_section_layout.setContentsMargins(0, 0, 0, 0)
        resources_section_layout.setSpacing(8)
        resources_hint = QLabel(
            "创建歌曲所需的多媒体组件或模型尚未就绪",
            self.resources_section,
        )
        resources_hint.setObjectName("settingsPanelSubtitle")
        resources_hint.setWordWrap(True)
        resources_section_layout.addWidget(resources_hint)
        self.download_missing_button = QPushButton("下载缺失资源", self.resources_section)
        set_button_icon(self.download_missing_button, "import.svg")
        self.download_missing_button.setObjectName("settingsCompactButton")
        self.download_missing_button.clicked.connect(self.missing_resources_download_requested)
        resources_section_layout.addWidget(self.download_missing_button)
        self._ffmpeg_busy = False
        self._ffmpeg_needs_download = False
        self._has_missing_resources = False
        self._model_busy_key: str | None = None
        self._creation_resources_allowed = True
        self.resources_section.setVisible(False)
        audio_layout.addWidget(self.resources_section)
        audio_layout.addStretch(1)
        workspace.addWidget(audio_panel)

        buses_panel = QFrame(self)
        buses_panel.setObjectName("settingsBusPanel")
        buses_layout = QVBoxLayout(buses_panel)
        buses_layout.setContentsMargins(14, 12, 14, 12)
        buses_layout.setSpacing(8)
        buses_header = QHBoxLayout()
        buses_header.setSpacing(BUTTON_ROW_SPACING)
        buses_caption = QLabel("音频设置", buses_panel)
        buses_caption.setObjectName("settingsPanelTitle")
        buses_header.addWidget(buses_caption)
        buses_header.addStretch(1)
        self.refresh_output_devices_button = QPushButton("刷新设备", buses_panel)
        set_button_icon(self.refresh_output_devices_button, "refresh.svg")
        self.refresh_output_devices_button.setObjectName("settingsCompactButton")
        self.refresh_output_devices_button.setToolTip("重新扫描音频输出设备")
        self.refresh_output_devices_button.clicked.connect(self.refresh_output_devices_requested)
        buses_header.addWidget(self.refresh_output_devices_button)
        buses_layout.addLayout(buses_header)
        buses_layout.addSpacing(6)

        channel_caption = QLabel("声道模式", buses_panel)
        channel_caption.setObjectName("settingsFieldLabel")
        buses_layout.addWidget(channel_caption)
        channel_row = QHBoxLayout()
        channel_row.setSpacing(BUTTON_ROW_SPACING)
        self.mono_mode_button = QPushButton("单声道", buses_panel)
        self.mono_mode_button.setObjectName("channelModeButton")
        self.mono_mode_button.setCheckable(True)
        self.mono_mode_button.setChecked(True)
        self.mono_mode_button.setToolTip("每轨使用单个音量滑轨")
        self.stereo_mode_button = QPushButton("立体声", buses_panel)
        self.stereo_mode_button.setObjectName("channelModeButton")
        self.stereo_mode_button.setCheckable(True)
        self.stereo_mode_button.setToolTip("每轨显示左右声道音量滑轨")
        self._channel_mode_group = QButtonGroup(self)
        self._channel_mode_group.setExclusive(True)
        self._channel_mode_group.addButton(self.mono_mode_button)
        self._channel_mode_group.addButton(self.stereo_mode_button)
        self.mono_mode_button.toggled.connect(self._channel_mode_toggled)
        self.stereo_mode_button.toggled.connect(self._channel_mode_toggled)
        channel_row.addWidget(self.mono_mode_button)
        channel_row.addWidget(self.stereo_mode_button)
        channel_row.addStretch(1)
        buses_layout.addLayout(channel_row)
        buses_layout.addSpacing(16)

        self.main_bus_panel = AudioBusPanel(
            "主输出",
            buses_panel,
            default_device_label="系统默认设备",
            show_track_routing=False,
            show_metronome=False,
        )
        self.cue_bus_panel = AudioBusPanel(
            "耳返",
            buses_panel,
            default_device_label="不使用（仅主输出）",
            show_track_routing=True,
            show_metronome=True,
            show_volume=True,
            show_metronome_volume=True,
            disable_controls_when_unused=True,
        )
        # 兼容既有测试与保存逻辑：主输出设备下拉即原 output_combo
        self.output_combo = self.main_bus_panel.device_combo
        buses_layout.addWidget(self.main_bus_panel)
        buses_layout.addSpacing(16)
        buses_layout.addWidget(self.cue_bus_panel)
        buses_layout.addStretch(1)
        workspace.addWidget(buses_panel, 1)

        display_panel = QFrame(self)
        display_panel.setObjectName("settingsPanel")
        display_panel.setFixedWidth(320)
        display_layout = QVBoxLayout(display_panel)
        display_layout.setContentsMargins(14, 12, 14, 12)
        display_layout.setSpacing(8)
        display_title = QLabel("观众屏视觉", display_panel)
        display_title.setObjectName("settingsPanelTitle")
        display_subtitle = QLabel("字幕字体与背景素材", display_panel)
        display_subtitle.setObjectName("settingsPanelSubtitle")
        display_layout.addWidget(display_title)
        display_layout.addWidget(display_subtitle)

        font_caption = QLabel("字幕", display_panel)
        font_caption.setObjectName("settingsFieldLabel")
        display_layout.addWidget(font_caption)
        self.audience_font_combo = QComboBox(display_panel)
        display_layout.addWidget(self.audience_font_combo)

        resource_title = QLabel("背景", display_panel)
        resource_title.setObjectName("settingsFieldLabel")
        display_layout.addWidget(resource_title)
        self.background_resource_list = QListWidget(display_panel)
        self.background_resource_list.setObjectName("backgroundResourceList")
        self.background_resource_list.setMinimumHeight(120)
        self.background_resource_list.setMaximumHeight(160)
        display_layout.addWidget(self.background_resource_list)
        resource_actions = QHBoxLayout()
        resource_actions.setSpacing(BUTTON_ROW_SPACING)
        self.upload_background_button = QPushButton("添加", display_panel)
        set_button_icon(self.upload_background_button, "upload.svg")
        self.upload_background_button.setObjectName("settingsCompactButton")
        self.delete_background_button = QPushButton("移除", display_panel)
        set_button_icon(self.delete_background_button, "delete.svg")
        self.delete_background_button.setObjectName("settingsCompactButton")
        self.delete_background_button.setProperty("role", "danger")
        self.delete_background_button.setEnabled(False)
        resource_actions.addWidget(self.upload_background_button)
        resource_actions.addWidget(self.delete_background_button)
        resource_actions.addStretch(1)
        display_layout.addLayout(resource_actions)

        preview_panel = QFrame(display_panel)
        preview_panel.setObjectName("settingsPreviewPane")
        self._background_preview_panel = preview_panel
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(8, 8, 8, 8)
        preview_layout.setSpacing(4)
        preview_header = QHBoxLayout()
        preview_title = QLabel("监看", preview_panel)
        preview_title.setObjectName("settingsBrowserTitle")
        preview_ratio = QLabel("16:9", preview_panel)
        preview_ratio.setObjectName("settingsBrowserMeta")
        preview_header.addWidget(preview_title)
        preview_header.addStretch(1)
        preview_header.addWidget(preview_ratio)
        preview_layout.addLayout(preview_header)
        self.background_preview_stack = QStackedWidget(preview_panel)
        self.background_preview_stack.setObjectName("settingsPreviewMonitor")
        self.background_preview_stack.setFixedSize(272, 153)
        self.background_preview_placeholder = QLabel("无背景视频", preview_panel)
        self.background_preview_placeholder.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        self.background_preview_placeholder.setContentsMargins(8, 6, 8, 6)
        self.background_preview_placeholder.setStyleSheet(
            "background: qlineargradient("
            "x1: 0, y1: 0, x2: 1, y2: 1,"
            "stop: 0 #11162B, stop: 0.5 #2A1645, stop: 1 #071D2B"
            "); color: #8e97a8;"
        )
        self.background_preview_video = QLabel(preview_panel)
        self.background_preview_video.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.background_preview_video.setStyleSheet("background: #05070a; border: none;")
        self.background_preview_stack.addWidget(self.background_preview_placeholder)
        self.background_preview_stack.addWidget(self.background_preview_video)
        self.audience_font_preview = QLabel("字幕字体预览", self.background_preview_stack)
        self.audience_font_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.audience_font_preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.audience_font_preview.setGeometry(self.background_preview_stack.rect())
        self.audience_font_preview.setStyleSheet(
            "background: transparent; border: none; color: #ffffff;"
            "font-size: 18pt; font-weight: 600;"
        )
        preview_shadow = QGraphicsDropShadowEffect(self.audience_font_preview)
        preview_shadow.setBlurRadius(8)
        preview_shadow.setOffset(2, 3)
        preview_shadow.setColor(QColor(0, 0, 0, 210))
        self.audience_font_preview.setGraphicsEffect(preview_shadow)
        self.audience_font_preview.raise_()
        preview_layout.addWidget(
            self.background_preview_stack,
            0,
            Qt.AlignmentFlag.AlignCenter,
        )
        display_layout.addWidget(preview_panel)

        self._preview_audio_output = QAudioOutput(self)
        self._preview_audio_output.setMuted(True)
        self._preview_player = QMediaPlayer(self)
        self._preview_player.setAudioOutput(self._preview_audio_output)
        self._preview_video_sink = QVideoSink(self)
        self._preview_video_sink.videoFrameChanged.connect(self._preview_frame_changed)
        self._preview_player.setVideoOutput(self._preview_video_sink)
        self._preview_player.setLoops(QMediaPlayer.Loops.Infinite)
        self._preview_player.errorOccurred.connect(self._preview_failed)
        self._preview_path: Path | None = None
        hint = QLabel(
            "MP4 / MOV / M4V / WebM · 上传后优化为最高 1080p/15 FPS",
            display_panel,
        )
        hint.setObjectName("settingsFooterHint")
        hint.setWordWrap(True)
        display_layout.addWidget(hint)
        display_layout.addStretch(1)
        workspace.addWidget(display_panel)
        layout.addLayout(workspace, 1)

        self.library_edit.editingFinished.connect(self._request_save)
        self.main_bus_panel.changed.connect(self._bus_panel_changed)
        self.cue_bus_panel.changed.connect(self._bus_panel_changed)
        self.audience_font_combo.currentIndexChanged.connect(self._audience_font_changed)
        self.background_resource_list.currentItemChanged.connect(
            self._background_resource_selection_changed
        )
        self.upload_background_button.clicked.connect(self._choose_background_video)
        self.delete_background_button.clicked.connect(self._request_background_delete)

        self.download_progress = QProgressBar(self)
        self.download_progress.setObjectName("settingsDownloadProgress")
        self.download_progress.setRange(0, 100)
        self.download_progress.setValue(0)
        self.download_progress.setTextVisible(True)
        self.download_progress.setFormat("%p%")
        self.download_progress.hide()
        layout.addWidget(self.download_progress)
        self.status_label = QLabel("", self)
        self.status_label.setObjectName("statusBar")
        self.status_label.setWordWrap(True)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.status_label.hide()
        layout.addWidget(self.status_label)
        self._download_progress_ratio: float | None = None
        self._screen_values = ("", "", 0, 150, "", 0)
        self._background_preview_panel.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._background_preview_panel and event.type() == QEvent.Type.Resize:
            available_width = max(160, self._background_preview_panel.width() - 16)
            width = min(280, available_width)
            height = round(width * 9 / 16)
            if self.background_preview_stack.size() != QSize(width, height):
                self.background_preview_stack.setFixedSize(width, height)
                self.audience_font_preview.setGeometry(self.background_preview_stack.rect())
        return super().eventFilter(watched, event)

    def set_values(
        self,
        settings: ApplicationSettings,
        devices: tuple[AudioOutputDevice, ...],
    ) -> None:
        self.library_edit.setText(str(settings.library_root))
        self.set_output_devices(
            devices,
            settings.audio_output_device,
            cue_device=settings.cue_audio_output_device,
        )
        self._screen_values = (
            settings.audience_screen_fingerprint,
            settings.singer_screen_fingerprint,
            settings.audience_offset_ms,
            settings.singer_offset_ms,
            settings.musician_screen_fingerprint,
            settings.musician_offset_ms,
        )

    def set_language(self, language: str) -> None:
        self.language_combo.blockSignals(True)
        self.language_combo.setCurrentIndex(max(0, self.language_combo.findData(language)))
        self.language_combo.blockSignals(False)

    def set_channel_mode(self, mode: ChannelMode | str) -> None:
        typed: ChannelMode = mode if mode in CHANNEL_MODES else "mono"
        self.mono_mode_button.blockSignals(True)
        self.stereo_mode_button.blockSignals(True)
        self.mono_mode_button.setChecked(typed == "mono")
        self.stereo_mode_button.setChecked(typed == "stereo")
        self.mono_mode_button.blockSignals(False)
        self.stereo_mode_button.blockSignals(False)

    def channel_mode(self) -> ChannelMode:
        return "stereo" if self.stereo_mode_button.isChecked() else "mono"

    def _channel_mode_toggled(self, checked: bool) -> None:
        if not checked:
            return
        self.channel_mode_changed.emit(self.channel_mode())

    def selected_output_device_name(self) -> str | None:
        selected = self.main_bus_panel.selected_device()
        if selected is None:
            return None
        for device in self._output_devices:
            if device.index == selected:
                return device.name
        return None

    def selected_cue_output_device_name(self) -> str | None:
        selected = self.cue_bus_panel.selected_device()
        if selected is None:
            return None
        for device in self._output_devices:
            if device.index == selected:
                return device.name
        return None

    def set_output_devices(
        self,
        devices: tuple[AudioOutputDevice, ...],
        selected_device: int | None = None,
        *,
        preferred_name: str | None = None,
        cue_device: int | None = None,
        cue_preferred_name: str | None = None,
    ) -> None:
        """刷新主输出 / 耳返设备列表，并尽量保留刷新前的选择。"""
        previous_main = (
            self.main_bus_panel.selected_device()
            if selected_device is None and self.main_bus_panel.device_combo.count() > 0
            else selected_device
        )
        previous_cue = (
            self.cue_bus_panel.selected_device()
            if cue_device is None and self.cue_bus_panel.device_combo.count() > 0
            else cue_device
        )
        if preferred_name is None and previous_main is not None:
            preferred_name = next(
                (device.name for device in self._output_devices if device.index == previous_main),
                None,
            )
        if cue_preferred_name is None and previous_cue is not None:
            cue_preferred_name = next(
                (device.name for device in self._output_devices if device.index == previous_cue),
                None,
            )
        self._output_devices = devices
        self.main_bus_panel.set_devices(
            devices,
            previous_main,
            preferred_name=preferred_name,
        )
        self.cue_bus_panel.set_devices(
            devices,
            previous_cue,
            preferred_name=cue_preferred_name,
        )

    def set_mixer_routing(self, mixer: MixerSettings) -> None:
        self.main_bus_panel.set_routing(mixer.main_tracks, metronome=True)
        self.cue_bus_panel.set_routing(
            mixer.cue_tracks,
            metronome=mixer.metronome_to_cue,
            volume=mixer.cue_volume,
            metronome_volume=mixer.cue_metronome_volume,
        )

    def current_mixer_routing(self) -> MixerSettings:
        """仅采集路由相关字段；其他混音参数由调用方合并既有 MixerSettings。"""
        return MixerSettings(
            main_tracks=self.main_bus_panel.selected_tracks(),
            cue_tracks=self.cue_bus_panel.selected_tracks(),
            metronome_to_main=True,
            metronome_to_cue=self.cue_bus_panel.metronome_enabled(),
            cue_volume=self.cue_bus_panel.volume(),
            cue_metronome_volume=self.cue_bus_panel.metronome_volume(),
        )

    def _bus_panel_changed(self) -> None:
        self._request_save()
        self.mixer_routing_changed.emit(self.current_mixer_routing())

    def set_screen_values(
        self,
        audience_fingerprint: str,
        singer_fingerprint: str,
        audience_offset_ms: int,
        singer_offset_ms: int,
        musician_fingerprint: str | None = None,
        musician_offset_ms: int | None = None,
    ) -> None:
        self._screen_values = (
            audience_fingerprint,
            singer_fingerprint,
            audience_offset_ms,
            singer_offset_ms,
            self._screen_values[4] if musician_fingerprint is None else musician_fingerprint,
            self._screen_values[5] if musician_offset_ms is None else musician_offset_ms,
        )

    def set_background_resources(
        self,
        resources: tuple[BackgroundVideoResource, ...],
        selected_resource_id: str = "none",
    ) -> None:
        self.background_resource_list.blockSignals(True)
        self.background_resource_list.clear()
        selected_index = 0
        for index, resource in enumerate(resources):
            item = QListWidgetItem(resource.name)
            item.setData(256, resource.id)
            item.setData(257, resource.deletable)
            item.setData(258, str(resource.path) if resource.path is not None else "")
            item.setToolTip(str(resource.path) if resource.path is not None else "使用默认渐变背景")
            self.background_resource_list.addItem(item)
            if resource.id == selected_resource_id:
                selected_index = index
        if self.background_resource_list.count() > 0:
            self.background_resource_list.setCurrentRow(selected_index)
        self.background_resource_list.blockSignals(False)
        self._background_resource_selection_changed()

    def select_background_resource(self, resource_id: str) -> None:
        for row in range(self.background_resource_list.count()):
            item = self.background_resource_list.item(row)
            if item is not None and item.data(256) == resource_id:
                self.background_resource_list.setCurrentRow(row)
                return

    def set_audience_fonts(
        self,
        resources: tuple[AudienceFontResource, ...],
        selected_font_id: str,
    ) -> None:
        self.audience_font_combo.blockSignals(True)
        self.audience_font_combo.clear()
        selected_index = 0
        for index, resource in enumerate(resources):
            self.audience_font_combo.addItem(resource.name, resource.id)
            self.audience_font_combo.setItemData(
                index,
                QFont(resource.family, 14),
                Qt.ItemDataRole.FontRole,
            )
            self.audience_font_combo.setItemData(
                index,
                resource.family,
                Qt.ItemDataRole.UserRole + 1,
            )
            if resource.id == selected_font_id:
                selected_index = index
        self.audience_font_combo.setCurrentIndex(selected_index)
        self.audience_font_combo.blockSignals(False)
        self._update_audience_font_preview()

    def audience_font_id(self) -> str:
        return str(self.audience_font_combo.currentData() or "default")

    def set_audience_font_id(self, font_id: str) -> None:
        index = self.audience_font_combo.findData(font_id)
        self.audience_font_combo.blockSignals(True)
        self.audience_font_combo.setCurrentIndex(max(0, index))
        self.audience_font_combo.blockSignals(False)
        self._update_audience_font_preview()

    def set_creation_resources_visible(self, visible: bool) -> None:
        """Allow the missing-resources strip when the install did not seed models."""
        self._creation_resources_allowed = visible
        self._refresh_download_missing_button()

    def set_ffmpeg_status(
        self,
        status: FFmpegStatus,
        *,
        busy: bool = False,
        blocked: bool = False,
    ) -> None:
        del blocked  # Kept for call-site compatibility; unified download owns enablement.
        self._ffmpeg_busy = busy
        self._ffmpeg_needs_download = (not status.ready) and (
            status.download_supported or status.managed_present
        )
        self._refresh_download_missing_button()

    def set_model_statuses(
        self,
        statuses: tuple[ModelRoleStatus, ...] | list[ModelRoleStatus],
        busy_key: str | None = None,
        *,
        has_missing: bool | None = None,
    ) -> None:
        self._model_busy_key = busy_key
        if busy_key is None:
            self._download_progress_ratio = None
            self.set_download_progress(None)
        if has_missing is not None:
            self._has_missing_resources = has_missing
        else:
            self._has_missing_resources = any(not status.ready for status in statuses)
        self._refresh_download_missing_button()

    def set_resources_download_busy(self, busy: bool) -> None:
        if busy:
            self.resources_section.setVisible(self._creation_resources_allowed)
            self.download_missing_button.setEnabled(False)
            self.download_missing_button.setText("下载中…")
        else:
            self._refresh_download_missing_button()

    def _resources_need_action(self) -> bool:
        return self._has_missing_resources or self._ffmpeg_needs_download

    def _refresh_download_missing_button(self) -> None:
        if not self._creation_resources_allowed:
            self.resources_section.setVisible(False)
            return
        busy = self._ffmpeg_busy or (
            self._model_busy_key is not None and self._model_busy_key != ""
        )
        needs_action = self._resources_need_action()
        self.resources_section.setVisible(needs_action or busy)
        if busy:
            self.download_missing_button.setEnabled(False)
            self.download_missing_button.setText("下载中…")
            return
        if needs_action:
            self.download_missing_button.setEnabled(True)
            self.download_missing_button.setText("下载缺失资源")
        else:
            self.download_missing_button.setEnabled(False)
            self.download_missing_button.setText("资源已就绪")

    def set_download_progress(self, ratio: float | None) -> None:
        """Update the bottom download bar. ``None`` hides it; negative means busy."""
        self._download_progress_ratio = ratio if isinstance(ratio, float) and ratio >= 0 else None
        if ratio is None:
            self.download_progress.hide()
            self.download_progress.setRange(0, 100)
            self.download_progress.setValue(0)
            return
        self.download_progress.show()
        if ratio < 0:
            self.download_progress.setRange(0, 0)
            return
        percent = max(0, min(100, round(ratio * 100)))
        self.download_progress.setRange(0, 100)
        self.download_progress.setValue(percent)

    def update_busy_download_progress(self, ratio: float | None) -> None:
        """Keep the bottom progress bar moving while a download is in flight."""
        if ratio is None and self.download_progress.maximum() == 0:
            return
        if isinstance(ratio, float) and ratio >= 0:
            self.set_download_progress(ratio)

    def set_update_version(self, version: str) -> None:
        self.update_version_label.setText(f"当前 {version}")

    def set_update_idle(
        self, message: str = "检查到新版本后可获取网盘下载链接；如需帮助可联系客服"
    ) -> None:
        self.update_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.update_status_label.setText(message)
        self.check_update_button.setEnabled(True)
        self.check_update_button.setVisible(True)
        self.open_update_link_button.setVisible(False)

    def set_update_checking(self) -> None:
        self.update_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.update_status_label.setText("正在检查新版本…")
        self.check_update_button.setEnabled(False)
        self.open_update_link_button.setVisible(False)

    def set_update_available(
        self,
        version: str,
        cloud_drive_url: str,
        release_notes: str = "",
    ) -> None:
        lines = [f"发现新版本 {escape(version)}"]
        notes = release_notes.strip()
        if notes:
            lines.append(escape(notes).replace("\n", "<br>"))
        safe_url = escape(cloud_drive_url, quote=True)
        lines.append(f'下载地址：<a href="{safe_url}">{escape(cloud_drive_url)}</a>')
        lines.append("如需帮助可联系客服")
        self.update_status_label.setTextFormat(Qt.TextFormat.RichText)
        self.update_status_label.setText("<br>".join(lines))
        self.check_update_button.setEnabled(True)
        self.check_update_button.setVisible(True)
        self.open_update_link_button.setVisible(True)
        self.open_update_link_button.setEnabled(bool(cloud_drive_url.strip()))

    def set_update_error(self, message: str) -> None:
        self.update_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.update_status_label.setText(message)
        self.check_update_button.setEnabled(True)
        self.check_update_button.setVisible(True)
        self.open_update_link_button.setVisible(False)

    def show_status(self, message: str, *, trusted: bool = False) -> None:
        text = message if trusted else public_message(message, "设置操作失败，请重试")
        self.status_label.setText(text)
        self.status_label.setVisible(bool(message))

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._play_background_preview()

    def hideEvent(self, event: QHideEvent) -> None:
        self._preview_player.stop()
        super().hideEvent(event)

    def _choose_library(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, "选择歌曲库目录", self.library_edit.text()
        )
        if selected:
            self.library_edit.setText(selected)
            self._request_save()

    def _choose_background_video(self) -> None:
        selected, _filter = QFileDialog.getOpenFileName(
            self,
            "上传背景循环视频",
            "",
            "视频文件 (*.mp4 *.mov *.m4v *.webm)",
        )
        if selected:
            self.background_video_upload_requested.emit(Path(selected))

    def _request_background_delete(self) -> None:
        item = self.background_resource_list.currentItem()
        if item is not None and bool(item.data(257)):
            self.background_video_delete_requested.emit(str(item.data(256)))

    def _background_resource_selection_changed(
        self,
        current: QListWidgetItem | None = None,
        _previous: QListWidgetItem | None = None,
    ) -> None:
        item = current or self.background_resource_list.currentItem()
        self.delete_background_button.setEnabled(item is not None and bool(item.data(257)))
        if item is None:
            self._set_background_preview(None, "请选择背景视频")
            return
        raw_path = str(item.data(258) or "")
        self._set_background_preview(
            Path(raw_path) if raw_path else None,
            item.text(),
        )

    def _audience_font_changed(self) -> None:
        self._update_audience_font_preview()
        font_id = self.audience_font_id()
        if font_id:
            self.audience_font_changed.emit(font_id)

    def _update_audience_font_preview(self) -> None:
        family = str(
            self.audience_font_combo.currentData(Qt.ItemDataRole.UserRole + 1) or "PingFang SC"
        )
        font = QFont(family, 18)
        font.setWeight(QFont.Weight.DemiBold)
        self.audience_font_preview.setFont(font)
        self.audience_font_preview.raise_()

    def _set_background_preview(self, path: Path | None, label: str) -> None:
        self._preview_path = path
        self.background_preview_placeholder.setText(label)
        if path is None:
            self._preview_player.stop()
            self._preview_player.setSource(QUrl())
            self.background_preview_video.clear()
            self.background_preview_stack.setCurrentWidget(self.background_preview_placeholder)
            self.audience_font_preview.raise_()
            return
        if self.isVisible():
            self._play_background_preview()

    def _play_background_preview(self) -> None:
        if self._preview_path is None:
            return
        source = QUrl.fromLocalFile(str(self._preview_path.resolve()))
        if self._preview_player.source() != source:
            self._preview_player.setSource(source)
        self.background_preview_stack.setCurrentWidget(self.background_preview_video)
        self.audience_font_preview.raise_()
        self._preview_player.play()

    def _preview_failed(self) -> None:
        self.background_preview_placeholder.setText("此视频无法预览")
        self.background_preview_stack.setCurrentWidget(self.background_preview_placeholder)
        self.audience_font_preview.raise_()

    def _preview_frame_changed(self, frame: QVideoFrame) -> None:
        image = frame.toImage()
        if image.isNull():
            return
        preview = image.scaled(
            self.background_preview_video.size(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        self.background_preview_video.setPixmap(QPixmap.fromImage(preview))
        self.background_preview_stack.setCurrentWidget(self.background_preview_video)
        self.audience_font_preview.raise_()

    def _request_save(self) -> None:
        root_text = self.library_edit.text().strip()
        if not root_text:
            self.show_status("歌曲库目录不能为空")
            return
        audience, singer, audience_offset, singer_offset, musician, musician_offset = (
            self._screen_values
        )
        value = ApplicationSettings(
            library_root=Path(root_text),
            audio_output_device=self.main_bus_panel.selected_device(),
            audience_screen_fingerprint=audience,
            singer_screen_fingerprint=singer,
            audience_offset_ms=audience_offset,
            singer_offset_ms=singer_offset,
            musician_screen_fingerprint=musician,
            musician_offset_ms=musician_offset,
            cue_audio_output_device=self.cue_bus_panel.selected_device(),
        )
        self.save_requested.emit(value)
