# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

import re
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from dxband.creation.input_validator import SUPPORTED_SOURCE_AUDIO_EXTENSIONS
from dxband.services.lrclib_client import LrclibTrack, save_synced_lyrics_lrc
from dxband.ui.creation_progress import CreationProgressTracker, format_elapsed_duration
from dxband.ui.dialogs.lyrics_search_dialog import LyricsSearchDialog
from dxband.ui.public_messages import creation_error_message, public_message

TERMINAL_PROGRESS_PATTERN = re.compile(r"(?P<percent>\d{1,3})%\|[^\r\n]*\|")


class PathInput(QWidget):
    def __init__(self, caption: str, file_filter: str, optional: bool = False) -> None:
        super().__init__()
        self.caption = caption
        self.file_filter = file_filter
        self.optional = optional
        self.edit = QLineEdit(self)
        self.button = QPushButton("选择…", self)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.button)
        self.button.clicked.connect(self._choose)

    def _choose(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, self.caption, "", self.file_filter)
        if path:
            self.edit.setText(path)

    def path(self) -> Path | None:
        value = self.edit.text().strip()
        return Path(value) if value else None


class CreateSongPage(QWidget):
    back_to_library_requested = Signal()
    start_requested = Signal(object)
    cancel_requested = Signal()

    def __init__(
        self,
        lyrics_search_fn: Callable[[str], list[LrclibTrack]] | None = None,
        lrc_cache_dir: Path | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        super().__init__()
        self._running = False
        self._lyrics_search_fn = lyrics_search_fn
        self._lrc_cache_dir = lrc_cache_dir
        self._progress_tracker = CreationProgressTracker(clock=clock or time.monotonic)
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(500)
        self._progress_timer.timeout.connect(self._tick_progress)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(34, 28, 34, 26)
        layout.setSpacing(13)
        title = QLabel("创建歌曲", self)
        title.setObjectName("pageTitle")
        title_row = QHBoxLayout()
        title_row.addWidget(title)
        title_row.addStretch(1)
        self.back_button = QPushButton("返回歌曲库", self)
        self.back_button.clicked.connect(self.back_to_library_requested)
        title_row.addWidget(self.back_button)
        subtitle = QLabel("导入音频与歌词，生成可演出的六轨歌曲包", self)
        subtitle.setObjectName("pageSubtitle")
        layout.addLayout(title_row)
        layout.addWidget(subtitle)

        source_box = QGroupBox("歌曲信息与素材", self)
        form = QFormLayout(source_box)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        source_patterns = " ".join(f"*{suffix}" for suffix in SUPPORTED_SOURCE_AUDIO_EXTENSIONS)
        self.source_input = PathInput("选择源歌曲", f"音频文件 ({source_patterns})")
        lyrics_search_row = QWidget(source_box)
        lyrics_search_layout = QHBoxLayout(lyrics_search_row)
        lyrics_search_layout.setContentsMargins(0, 0, 0, 0)
        lyrics_search_layout.setSpacing(10)
        self.search_lyrics_button = QPushButton("联网搜索歌词 (LRCLIB)…", lyrics_search_row)
        self.search_lyrics_hint = QLabel(
            "可联网搜索自动填入，或在下方手动导入 LRC / 输入文本",
            lyrics_search_row,
        )
        self.search_lyrics_hint.setObjectName("mutedText")
        lyrics_search_layout.addWidget(self.search_lyrics_button)
        lyrics_search_layout.addWidget(self.search_lyrics_hint, 1)
        self.lrc_input = PathInput("选择歌词", "LRC 歌词 (*.lrc)")
        self.lyrics_text_input = QPlainTextEdit(self)
        self.lyrics_text_input.setPlaceholderText("每行输入一句歌词，无需时间戳")
        self.lyrics_text_input.setMaximumHeight(120)
        self.title_edit = QLineEdit(self)
        self.artist_edit = QLineEdit(self)
        self.language_combo = QComboBox(self)
        self.language_combo.addItem("自动判断（粤语请手选）", "auto")
        self.language_combo.addItem("国语", "zh")
        self.language_combo.addItem("粤语", "yue")
        self.language_combo.addItem("英文", "en")
        form.addRow("源歌曲音频", self.source_input)
        form.addRow("歌词获取", lyrics_search_row)
        form.addRow("LRC 歌词文件", self.lrc_input)
        form.addRow("或输入歌词文本", self.lyrics_text_input)
        form.addRow("歌曲名", self.title_edit)
        form.addRow("歌手", self.artist_edit)
        form.addRow("语言", self.language_combo)
        layout.addWidget(source_box)

        actions = QHBoxLayout()
        self.start_button = QPushButton("开始创建", self)
        self.start_button.setProperty("role", "primary")
        self.cancel_button = QPushButton("取消任务", self)
        self.cancel_button.setProperty("role", "danger")
        self.cancel_button.setEnabled(False)
        actions.addWidget(self.start_button)
        actions.addWidget(self.cancel_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        process_box = QGroupBox("处理进度", self)
        process_layout = QVBoxLayout(process_box)
        process_header = QHBoxLayout()
        process_header.setContentsMargins(0, 0, 0, 0)
        process_header.setSpacing(12)
        self.stage_label = QLabel("阶段：等待输入", process_box)
        self.stage_label.setObjectName("stateChip")
        self.stage_label.setWordWrap(True)
        self.progress_meta_label = QLabel("0%", process_box)
        self.progress_meta_label.setObjectName("timeDisplay")
        self.progress_meta_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        process_header.addWidget(self.stage_label, 1)
        process_header.addWidget(self.progress_meta_label)
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        process_layout.addLayout(process_header)
        process_layout.addWidget(self.progress)
        layout.addWidget(process_box)
        layout.addStretch(1)

        self.start_button.clicked.connect(self._request_start)
        self.cancel_button.clicked.connect(self.cancel_requested)
        self.search_lyrics_button.clicked.connect(self._open_lyrics_search)
        self.source_input.edit.textChanged.connect(self._source_changed)
        self.lrc_input.edit.textChanged.connect(self._sync_lyrics_source_controls)
        self.lyrics_text_input.textChanged.connect(self._sync_lyrics_source_controls)
        self.language_combo.currentIndexChanged.connect(self._sync_lyrics_source_controls)
        self._sync_lyrics_source_controls()

    def _source_changed(self, value: str) -> None:
        if value and not self.title_edit.text().strip():
            self.title_edit.setText(Path(value).stem)

    def _sync_lyrics_source_controls(self, _value: object = "") -> None:
        self.language_combo.setEnabled(True)
        self.language_combo.setToolTip(
            "三种语言均以 LRC 或输入文本为文字依据，自动对齐歌词时间"
        )

    def _request_start(self) -> None:
        source = self.source_input.path()
        if source is None:
            self.show_error("请选择源歌曲音频")
            return
        lrc_path = self.lrc_input.path()
        lyrics_text = self.lyrics_text_input.toPlainText().strip()
        if lrc_path is None and not lyrics_text:
            self.show_error("请选择 LRC 歌词文件或输入歌词文本")
            return
        if lrc_path is not None and lyrics_text:
            self.show_error("请选择 LRC 文件或输入歌词文本，不要同时提供")
            return
        values = {
            "source_mp3": source,
            "lrc_path": lrc_path,
            "lyrics_text": lyrics_text or None,
            "title": self.title_edit.text(),
            "artist": self.artist_edit.text().strip(),
            "language": self.language_combo.currentData(),
        }
        self.start_requested.emit(values)

    def set_running(self, running: bool) -> None:
        self._running = running
        self.start_button.setEnabled(not running)
        self.cancel_button.setEnabled(running)
        self.search_lyrics_button.setEnabled(not running)
        self.progress.setRange(0, 100)
        if running:
            self._progress_tracker.start()
            self._progress_timer.start()
        else:
            self._progress_timer.stop()
            self._progress_tracker.stop()
        self._sync_progress_display()

    def _open_lyrics_search(self) -> None:
        query_parts = [self.title_edit.text().strip(), self.artist_edit.text().strip()]
        initial_query = " ".join(part for part in query_parts if part)
        dialog = LyricsSearchDialog(
            initial_query=initial_query,
            search_fn=self._lyrics_search_fn,
            source_audio_path=self.source_input.path(),
            parent=self,
        )
        if initial_query:
            dialog.start_search()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        track = dialog.selected_track()
        if track is None:
            return
        try:
            self.apply_lrclib_track(track, prefer_plain=dialog.prefer_plain_text())
        except (OSError, ValueError) as exc:
            self.show_error(str(exc))

    def apply_lrclib_track(
        self,
        track: LrclibTrack,
        *,
        prefer_plain: bool = False,
    ) -> Path | None:
        """Apply a selected LRCLIB track into either the LRC path or plain-text box."""
        saved_path: Path | None = None
        display_title = track.track_name.strip() or "未知歌曲"
        if track.has_synced_lyrics and not prefer_plain:
            saved_path = save_synced_lyrics_lrc(track, cache_dir=self._lrc_cache_dir)
            self.lyrics_text_input.clear()
            self.lrc_input.edit.setText(str(saved_path))
            self.set_stage(f"已从 LRCLIB 导入 LRC 歌词：{display_title}")
        elif track.has_plain_lyrics and track.plain_lyrics is not None:
            self.lrc_input.edit.clear()
            self.lyrics_text_input.setPlainText(track.plain_lyrics.strip())
            self.set_stage(f"已从 LRCLIB 导入纯文本歌词：{display_title}")
        else:
            raise ValueError("所选结果不包含可用歌词")

        if not self.title_edit.text().strip() and track.track_name.strip():
            self.title_edit.setText(track.track_name.strip())
        if not self.artist_edit.text().strip() and track.artist_name.strip():
            self.artist_edit.setText(track.artist_name.strip())
        return saved_path

    def set_stage(self, message: str) -> None:
        self.stage_label.setText(f"阶段：{public_message(message, '正在处理歌曲')}")
        if self._running:
            self._progress_tracker.enter_stage(message)
            self._sync_progress_display()

    def consume_progress_message(self, message: str) -> None:
        """从后台输出中提取百分比，不在界面显示原始日志。"""
        matches = tuple(TERMINAL_PROGRESS_PATTERN.finditer(message))
        if not matches:
            return
        percentage = int(matches[-1].group("percent"))
        self.set_progress(percentage / 100.0)

    def set_progress(self, value: float) -> None:
        if self._running:
            self._progress_tracker.update_stage_progress(value)
            self._sync_progress_display()
            return
        percent = max(0, min(100, round(value * 100)))
        self.progress.setRange(0, 100)
        self.progress.setValue(percent)
        self.progress_meta_label.setText(f"{percent}%")

    def _tick_progress(self) -> None:
        self._progress_tracker.tick()
        self._sync_progress_display()

    def _sync_progress_display(self) -> None:
        percent = self._progress_tracker.percent
        self.progress.setRange(0, 100)
        self.progress.setValue(percent)
        if self._progress_tracker.has_elapsed:
            elapsed_text = format_elapsed_duration(self._progress_tracker.elapsed_seconds)
            self.progress_meta_label.setText(f"{percent}% · 已耗时 {elapsed_text}")
        else:
            self.progress_meta_label.setText(f"{percent}%")

    def reset_for_next_song(self) -> None:
        """清空上一首歌曲的任务内容，并保留用户选择。"""
        completed_elapsed = (
            self._progress_tracker.elapsed_seconds
            if self._progress_tracker.has_elapsed
            else None
        )
        self._progress_timer.stop()
        self._progress_tracker.reset()
        self.source_input.edit.clear()
        self.lrc_input.edit.clear()
        self.lyrics_text_input.clear()
        self.title_edit.clear()
        self.artist_edit.clear()
        self.language_combo.setCurrentIndex(self.language_combo.findData("auto"))
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress_meta_label.setText(
            f"已完成 · 总耗时 {format_elapsed_duration(completed_elapsed)}"
            if completed_elapsed is not None
            else "0%"
        )
        self.set_stage("歌曲创建完成，可以创建下一首")
        self.source_input.edit.setFocus(Qt.FocusReason.OtherFocusReason)

    def show_error(self, message: str) -> None:
        self.stage_label.setText(f"阶段：发生错误：{creation_error_message(message)}")
