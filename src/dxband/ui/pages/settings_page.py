# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QHideEvent, QPixmap, QShowEvent
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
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
from dxband.creation.model_download import ModelRoleStatus
from dxband.services.ffmpeg_tools import FFMPEG_DETAIL, FFMPEG_LABEL, FFmpegStatus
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
    ApplicationSettings,
)


class ModelRoleRow(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._key = ""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(8)
        text_column = QVBoxLayout()
        text_column.setSpacing(1)
        self.title_label = QLabel(self)
        self.title_label.setObjectName("settingsModelTitle")
        self.detail_label = QLabel(self)
        self.detail_label.setObjectName("settingsModelDetail")
        text_column.addWidget(self.title_label)
        text_column.addWidget(self.detail_label)
        layout.addLayout(text_column, 1)
        self.status_label = QLabel(self)
        self.status_label.setObjectName("settingsModelStatus")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.status_label)

    def set_status(
        self,
        status: ModelRoleStatus,
        busy_key: str | None = None,
        progress_ratio: float | None = None,
        *,
        status_override: str | None = None,
    ) -> None:
        self._key = status.key
        self.title_label.setText(status.label)
        self.detail_label.setText(status.detail)
        downloading = busy_key == status.key
        if downloading:
            if isinstance(progress_ratio, float):
                self.status_label.setText(f"{round(progress_ratio * 100)}%")
            else:
                self.status_label.setText("下载中")
            self.status_label.setProperty("state", "busy")
        elif status.ready:
            self.status_label.setText("已就绪")
            self.status_label.setProperty("state", "ready")
        elif status_override:
            self.status_label.setText(status_override)
            self.status_label.setProperty("state", "missing")
        else:
            self.status_label.setText("未下载")
            self.status_label.setProperty("state", "missing")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)


class SettingsPage(QWidget):
    save_requested = Signal(object)
    language_changed = Signal(str)
    refresh_output_devices_requested = Signal()
    missing_resources_download_requested = Signal()
    check_update_requested = Signal()
    install_update_requested = Signal()
    cancel_update_requested = Signal()
    background_video_upload_requested = Signal(object)
    background_video_delete_requested = Signal(str)
    audience_font_changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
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
        audio_panel.setFixedWidth(350)
        audio_layout = QVBoxLayout(audio_panel)
        audio_layout.setContentsMargins(17, 16, 17, 17)
        audio_layout.setSpacing(12)
        audio_title = QLabel("通用与音频", audio_panel)
        audio_title.setObjectName("settingsPanelTitle")
        audio_subtitle = QLabel("管理本地歌曲库和监听设备", audio_panel)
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
        audio_layout.addSpacing(10)

        output_caption = QLabel("音频输出设备", audio_panel)
        output_caption.setObjectName("settingsFieldLabel")
        audio_layout.addWidget(output_caption)
        self.output_combo = QComboBox(audio_panel)
        output_row = QHBoxLayout()
        output_row.setSpacing(BUTTON_ROW_SPACING)
        output_row.addWidget(self.output_combo, 1)
        self.refresh_output_devices_button = QPushButton("刷新", audio_panel)
        set_button_icon(self.refresh_output_devices_button, "refresh.svg")
        self.refresh_output_devices_button.setObjectName("settingsCompactButton")
        self.refresh_output_devices_button.setToolTip("重新扫描音频输出设备")
        self.refresh_output_devices_button.clicked.connect(self.refresh_output_devices_requested)
        output_row.addWidget(self.refresh_output_devices_button)
        audio_layout.addLayout(output_row)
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
            "仅更新主程序，不影响已安装的模型与歌曲库",
            self.update_section,
        )
        self.update_status_label.setObjectName("settingsPanelSubtitle")
        self.update_status_label.setWordWrap(True)
        update_section_layout.addWidget(self.update_status_label)
        self.update_progress_bar = QProgressBar(self.update_section)
        self.update_progress_bar.setObjectName("settingsUpdateProgress")
        self.update_progress_bar.setRange(0, 100)
        self.update_progress_bar.setValue(0)
        self.update_progress_bar.setTextVisible(True)
        self.update_progress_bar.setVisible(False)
        update_section_layout.addWidget(self.update_progress_bar)
        update_actions = QHBoxLayout()
        update_actions.setSpacing(BUTTON_ROW_SPACING)
        self.check_update_button = QPushButton("检查更新", self.update_section)
        set_button_icon(self.check_update_button, "refresh.svg")
        self.check_update_button.setObjectName("settingsCompactButton")
        self.check_update_button.clicked.connect(self.check_update_requested)
        self.install_update_button = QPushButton("立即更新", self.update_section)
        set_button_icon(self.install_update_button, "import.svg")
        self.install_update_button.setObjectName("settingsCompactButton")
        self.install_update_button.setProperty("role", "primary")
        self.install_update_button.setVisible(False)
        self.install_update_button.clicked.connect(self.install_update_requested)
        self.cancel_update_button = QPushButton("取消", self.update_section)
        set_button_icon(self.cancel_update_button, "remove.svg")
        self.cancel_update_button.setObjectName("settingsCompactButton")
        self.cancel_update_button.setVisible(False)
        self.cancel_update_button.clicked.connect(self.cancel_update_requested)
        update_actions.addWidget(self.check_update_button)
        update_actions.addWidget(self.install_update_button)
        update_actions.addWidget(self.cancel_update_button)
        update_actions.addStretch(1)
        update_section_layout.addLayout(update_actions)
        audio_layout.addWidget(self.update_section)
        audio_layout.addSpacing(12)

        self.resources_section = QWidget(audio_panel)
        resources_section_layout = QVBoxLayout(self.resources_section)
        resources_section_layout.setContentsMargins(0, 0, 0, 0)
        resources_section_layout.setSpacing(11)
        resources_caption = QLabel("创建所需资源", self.resources_section)
        resources_caption.setObjectName("settingsFieldLabel")
        resources_section_layout.addWidget(resources_caption)
        resources_hint = QLabel(
            "一键下载并安装缺失的多媒体组件与模型，不显示具体模型名称",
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
        self._has_missing_resources = False
        self._model_rows: dict[str, ModelRoleRow] = {}
        self._model_busy_key: str | None = None
        self.model_list = QFrame(self.resources_section)
        self.model_list.setObjectName("settingsModelList")
        model_list_layout = QVBoxLayout(self.model_list)
        model_list_layout.setContentsMargins(8, 8, 8, 8)
        model_list_layout.setSpacing(4)
        self.ffmpeg_row = ModelRoleRow(self.model_list)
        model_list_layout.addWidget(self.ffmpeg_row)
        resources_section_layout.addWidget(self.model_list, 1)
        audio_layout.addWidget(self.resources_section, 1)
        self._audio_bottom_spacer = QWidget(audio_panel)
        self._audio_bottom_spacer.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding
        )
        self._audio_bottom_spacer.setVisible(False)
        audio_layout.addWidget(self._audio_bottom_spacer, 1)
        workspace.addWidget(audio_panel)

        display_panel = QFrame(self)
        display_panel.setObjectName("settingsPanel")
        display_layout = QVBoxLayout(display_panel)
        display_layout.setContentsMargins(17, 16, 17, 14)
        display_layout.setSpacing(11)
        display_heading = QVBoxLayout()
        display_heading.setSpacing(2)
        display_title = QLabel("观众屏视觉", display_panel)
        display_title.setObjectName("settingsPanelTitle")
        display_subtitle = QLabel("管理背景素材并预览观众屏字幕字体", display_panel)
        display_subtitle.setObjectName("settingsPanelSubtitle")
        display_heading.addWidget(display_title)
        display_heading.addWidget(display_subtitle)
        display_layout.addLayout(display_heading)

        resource_browser = QHBoxLayout()
        resource_browser.setSpacing(10)
        resource_panel = QFrame(display_panel)
        resource_panel.setObjectName("settingsResourcePane")
        resource_layout = QVBoxLayout(resource_panel)
        resource_layout.setContentsMargins(11, 10, 11, 10)
        resource_layout.setSpacing(8)
        font_caption = QLabel("字幕字体", resource_panel)
        font_caption.setObjectName("settingsFieldLabel")
        resource_layout.addWidget(font_caption)
        self.audience_font_combo = QComboBox(resource_panel)
        resource_layout.addWidget(self.audience_font_combo)
        resource_layout.addSpacing(6)
        resource_title = QLabel("背景资源", resource_panel)
        resource_title.setObjectName("settingsBrowserTitle")
        resource_layout.addWidget(resource_title)
        self.background_resource_list = QListWidget(resource_panel)
        self.background_resource_list.setObjectName("backgroundResourceList")
        self.background_resource_list.setMinimumSize(215, 190)
        resource_layout.addWidget(self.background_resource_list, 1)
        resource_actions = QHBoxLayout()
        resource_actions.setSpacing(BUTTON_ROW_SPACING)
        self.upload_background_button = QPushButton("添加", resource_panel)
        set_button_icon(self.upload_background_button, "upload.svg")
        self.upload_background_button.setObjectName("settingsCompactButton")
        self.delete_background_button = QPushButton("移除", resource_panel)
        set_button_icon(self.delete_background_button, "delete.svg")
        self.delete_background_button.setObjectName("settingsCompactButton")
        self.delete_background_button.setProperty("role", "danger")
        self.delete_background_button.setEnabled(False)
        resource_actions.addWidget(self.upload_background_button)
        resource_actions.addWidget(self.delete_background_button)
        resource_actions.addStretch(1)
        resource_layout.addLayout(resource_actions)
        resource_browser.addWidget(resource_panel, 2)

        preview_panel = QFrame(display_panel)
        preview_panel.setObjectName("settingsPreviewPane")
        self._background_preview_panel = preview_panel
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(12, 10, 12, 11)
        preview_layout.setSpacing(8)
        preview_header = QHBoxLayout()
        preview_title = QLabel("画面监看", preview_panel)
        preview_title.setObjectName("settingsBrowserTitle")
        preview_ratio = QLabel("16:9", preview_panel)
        preview_ratio.setObjectName("settingsBrowserMeta")
        preview_header.addWidget(preview_title)
        preview_header.addStretch(1)
        preview_header.addWidget(preview_ratio)
        preview_layout.addLayout(preview_header)
        self.background_preview_stack = QStackedWidget(preview_panel)
        self.background_preview_stack.setObjectName("settingsPreviewMonitor")
        self.background_preview_stack.setFixedSize(512, 288)
        self.background_preview_placeholder = QLabel("无背景视频", preview_panel)
        self.background_preview_placeholder.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        self.background_preview_placeholder.setContentsMargins(10, 8, 10, 8)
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
            "font-size: 32pt; font-weight: 600;"
        )
        preview_shadow = QGraphicsDropShadowEffect(self.audience_font_preview)
        preview_shadow.setBlurRadius(8)
        preview_shadow.setOffset(3, 4)
        preview_shadow.setColor(QColor(0, 0, 0, 210))
        self.audience_font_preview.setGraphicsEffect(preview_shadow)
        self.audience_font_preview.raise_()
        preview_layout.addWidget(
            self.background_preview_stack,
            0,
            Qt.AlignmentFlag.AlignCenter,
        )
        preview_detail = QLabel("视频按窗口尺寸拉伸铺满 · 字幕位置按歌曲随机", preview_panel)
        preview_detail.setObjectName("settingsPreviewDetail")
        preview_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_layout.addWidget(preview_detail)
        preview_layout.addStretch(1)
        resource_browser.addWidget(preview_panel, 3)
        display_layout.addLayout(resource_browser, 1)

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
            "支持 MP4、MOV、M4V、WebM · 上传后自动优化为最高 1080p/15 FPS · 系统预设不可删除",
            display_panel,
        )
        hint.setObjectName("settingsFooterHint")
        hint.setWordWrap(True)
        display_layout.addWidget(hint)
        workspace.addWidget(display_panel, 1)
        layout.addLayout(workspace, 1)

        self.library_edit.editingFinished.connect(self._request_save)
        self.output_combo.currentIndexChanged.connect(self._request_save)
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
            available_width = max(240, self._background_preview_panel.width() - 24)
            width = min(640, available_width)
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
        self.set_output_devices(devices, settings.audio_output_device)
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

    def set_output_devices(
        self,
        devices: tuple[AudioOutputDevice, ...],
        selected_device: int | None = None,
    ) -> None:
        """刷新设备列表，并尽量保留刷新前的选择。"""
        preferred_device = (
            self.output_combo.currentData()
            if selected_device is None and self.output_combo.count() > 0
            else selected_device
        )
        self.output_combo.blockSignals(True)
        self.output_combo.clear()
        self.output_combo.addItem("系统默认设备", None)
        selected_index = 0
        for index, device in enumerate(devices, start=1):
            self.output_combo.addItem(f"{device.name}（{device.channels} 声道）", device.index)
            if device.index == preferred_device:
                selected_index = index
        self.output_combo.setCurrentIndex(selected_index)
        self.output_combo.blockSignals(False)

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
        """Hide the creation-resources block when the installer already seeded them."""
        self.resources_section.setVisible(visible)
        self._audio_bottom_spacer.setVisible(not visible)

    def set_ffmpeg_status(
        self,
        status: FFmpegStatus,
        *,
        busy: bool = False,
        blocked: bool = False,
    ) -> None:
        del blocked  # Kept for call-site compatibility; unified download owns enablement.
        self._ffmpeg_busy = busy
        detail = FFMPEG_DETAIL
        status_override: str | None = None
        if status.ready and status.source == "system":
            detail = "本机已安装，可直接使用"
        elif status.ready and status.source == "managed":
            detail = "已下载到本机应用目录"
        elif status.ready and status.source == "bundled":
            detail = "已随安装包提供"
        elif status.managed_present:
            detail = "已下载但未生效，下载缺失资源时会自动修复"
            status_override = "需修复"
        elif status.download_supported:
            detail = "转码与探测音频视频"
        else:
            detail = "请先自行安装并确保可在终端调用"
            status_override = "不可用"
        row_status = ModelRoleStatus(
            key="ffmpeg",
            label=FFMPEG_LABEL,
            detail=detail,
            ready=status.ready,
        )
        self.ffmpeg_row.set_status(
            row_status,
            busy_key="ffmpeg" if busy else None,
            progress_ratio=self._download_progress_ratio if busy else None,
            status_override=status_override,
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
        layout = self.model_list.layout()
        assert isinstance(layout, QVBoxLayout)
        known = {status.key for status in statuses}
        for key, row in list(self._model_rows.items()):
            if key not in known:
                layout.removeWidget(row)
                row.deleteLater()
                del self._model_rows[key]
        for status in statuses:
            existing = self._model_rows.get(status.key)
            if existing is None:
                row = ModelRoleRow(self.model_list)
                self._model_rows[status.key] = row
                layout.addWidget(row)
            else:
                row = existing
            ratio = self._download_progress_ratio if busy_key == status.key else None
            row.set_status(status, busy_key, progress_ratio=ratio)
        if has_missing is not None:
            self._has_missing_resources = has_missing
        else:
            self._has_missing_resources = any(not status.ready for status in statuses)
        self._refresh_download_missing_button()

    def set_resources_download_busy(self, busy: bool) -> None:
        if busy:
            self.download_missing_button.setEnabled(False)
            self.download_missing_button.setText("下载中…")
        else:
            self._refresh_download_missing_button()

    def _refresh_download_missing_button(self) -> None:
        busy = self._ffmpeg_busy or (
            self._model_busy_key is not None and self._model_busy_key != ""
        )
        if busy:
            self.download_missing_button.setEnabled(False)
            self.download_missing_button.setText("下载中…")
            return
        if self._has_missing_resources or self._ffmpeg_needs_action():
            self.download_missing_button.setEnabled(True)
            self.download_missing_button.setText("下载缺失资源")
        else:
            self.download_missing_button.setEnabled(False)
            self.download_missing_button.setText("资源已就绪")

    def _ffmpeg_needs_action(self) -> bool:
        text = self.ffmpeg_row.status_label.text()
        return text in {"未下载", "需修复", "不可用"}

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
        """Refresh the active row percentage without rebuilding the model list."""
        if self._ffmpeg_busy:
            target = self.ffmpeg_row.status_label
        else:
            busy_key = self._model_busy_key
            if not busy_key or busy_key == "ffmpeg":
                if ratio is None and self.download_progress.maximum() == 0:
                    return
                if isinstance(ratio, float) and ratio >= 0:
                    # Keep the overall bar moving even between item switches.
                    self.set_download_progress(ratio)
                return
            row = self._model_rows.get(busy_key)
            if row is None:
                return
            target = row.status_label
        if isinstance(ratio, float) and ratio >= 0:
            target.setText(f"{round(ratio * 100)}%")
        else:
            target.setText("下载中")
        target.setProperty("state", "busy")
        target.style().unpolish(target)
        target.style().polish(target)

    def set_update_version(self, version: str) -> None:
        self.update_version_label.setText(f"当前 {version}")

    def set_update_idle(self, message: str = "仅更新主程序，不影响已安装的模型与歌曲库") -> None:
        self.update_status_label.setText(message)
        self.update_progress_bar.setVisible(False)
        self.check_update_button.setEnabled(True)
        self.check_update_button.setVisible(True)
        self.install_update_button.setVisible(False)
        self.install_update_button.setEnabled(True)
        self.cancel_update_button.setVisible(False)

    def set_update_checking(self) -> None:
        self.update_status_label.setText("正在检查新版本…")
        self.update_progress_bar.setVisible(False)
        self.check_update_button.setEnabled(False)
        self.install_update_button.setVisible(False)
        self.cancel_update_button.setVisible(False)

    def set_update_available(
        self,
        version: str,
        size_text: str = "",
        release_notes: str = "",
        *,
        can_install: bool = True,
    ) -> None:
        summary = f"发现新版本 {version}"
        if size_text:
            summary = f"{summary}（约 {size_text}）"
        if release_notes:
            summary = f"{summary}\n{release_notes}"
        if not can_install:
            summary = f"{summary}\n当前为源码运行环境，仅正式安装包支持自动更新"
        self.update_status_label.setText(summary)
        self.update_progress_bar.setVisible(False)
        self.check_update_button.setEnabled(True)
        self.check_update_button.setVisible(True)
        self.install_update_button.setVisible(True)
        self.install_update_button.setEnabled(can_install)
        self.cancel_update_button.setVisible(False)

    def set_update_downloading(self, received: int, total: int | None) -> None:
        self.check_update_button.setEnabled(False)
        self.install_update_button.setVisible(False)
        self.cancel_update_button.setVisible(True)
        self.cancel_update_button.setEnabled(True)
        self.update_progress_bar.setVisible(True)
        if total and total > 0:
            percent = max(0, min(100, round(received * 100 / total)))
            self.update_progress_bar.setRange(0, 100)
            self.update_progress_bar.setValue(percent)
            received_mb = received / (1024 * 1024)
            total_mb = total / (1024 * 1024)
            self.update_status_label.setText(
                f"正在下载主程序更新… {received_mb:.0f} / {total_mb:.0f} MB"
            )
        else:
            self.update_progress_bar.setRange(0, 0)
            received_mb = received / (1024 * 1024)
            self.update_status_label.setText(f"正在下载主程序更新… {received_mb:.0f} MB")

    def set_update_applying(self, message: str = "正在校验并准备重启更新…") -> None:
        self.check_update_button.setEnabled(False)
        self.install_update_button.setVisible(False)
        self.cancel_update_button.setVisible(False)
        self.update_progress_bar.setVisible(True)
        self.update_progress_bar.setRange(0, 0)
        self.update_status_label.setText(message)

    def set_update_error(self, message: str, *, can_retry_install: bool = False) -> None:
        self.update_status_label.setText(message)
        self.update_progress_bar.setVisible(False)
        self.check_update_button.setEnabled(True)
        self.check_update_button.setVisible(True)
        self.install_update_button.setVisible(can_retry_install)
        self.install_update_button.setEnabled(can_retry_install)
        self.cancel_update_button.setVisible(False)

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
        font = QFont(family, 32)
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
            audio_output_device=self.output_combo.currentData(),
            audience_screen_fingerprint=audience,
            singer_screen_fingerprint=singer,
            audience_offset_ms=audience_offset,
            singer_offset_ms=singer_offset,
            musician_screen_fingerprint=musician,
            musician_offset_ms=musician_offset,
        )
        self.save_requested.emit(value)
