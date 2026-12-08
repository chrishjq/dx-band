# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Modal dialog for searching and previewing lyrics from LRCLIB."""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor, QMouseEvent, QTextCursor, QTextFormat
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from dxband.audio.preview_player import (
    PreviewAudioPlayer,
    SoundDevicePreviewPlayer,
    decode_preview_audio,
)
from dxband.services.lrclib_client import LrclibError, LrclibTrack, search_lrclib
from dxband.ui.lyrics_preview_sync import (
    TimedPreviewLine,
    find_active_preview_line,
    format_preview_time_ms,
    parse_timed_preview_lines,
    timestamp_for_preview_line,
)

_HIGHLIGHT_BG = QColor("#243b5d")
_HIGHLIGHT_FG = QColor("#f4c34d")


class LyricsSearchDialog(QDialog):
    """Search LRCLIB online and let the user pick synced LRC or plain lyrics."""

    def __init__(
        self,
        initial_query: str = "",
        search_fn: Callable[[str], list[LrclibTrack]] | None = None,
        source_audio_path: Path | None = None,
        audio_player: PreviewAudioPlayer | None = None,
        audio_loader: Callable[[Path], tuple[NDArray[np.float32], int]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._search_fn: Callable[[str], list[LrclibTrack]] = (
            search_fn if search_fn is not None else search_lrclib
        )
        self._source_audio_path = source_audio_path
        self._audio_player: PreviewAudioPlayer = (
            audio_player if audio_player is not None else SoundDevicePreviewPlayer()
        )
        self._audio_loader: Callable[[Path], tuple[NDArray[np.float32], int]] = (
            audio_loader if audio_loader is not None else decode_preview_audio
        )
        self._tracks: list[LrclibTrack] = []
        self._search_seq = 0
        self._search_loading = False
        self._audio_loading = False
        self._audio_ready = False
        self._slider_dragging = False
        self._closed = False
        self._preview_raw_text = ""
        self._timed_lines: tuple[TimedPreviewLine, ...] = ()
        self._active_line_index: int | None = None
        self._messages: queue.SimpleQueue[tuple[int, str, object]] = queue.SimpleQueue()
        self._audio_messages: queue.SimpleQueue[tuple[str, object]] = queue.SimpleQueue()

        self.setObjectName("lyricsSearchDialog")
        self.setWindowTitle("联网搜索歌词 · LRCLIB")
        self.setModal(True)
        self.setMinimumSize(680, 480)
        self.resize(820, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 20)
        root.setSpacing(12)

        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.query_edit = QLineEdit(self)
        self.query_edit.setText(initial_query.strip())
        self.query_edit.setPlaceholderText("输入歌名或 歌名 歌手（例如：晴天 周杰伦）")
        self.search_button = QPushButton("搜索", self)
        self.search_button.setProperty("role", "primary")
        self.search_button.setAutoDefault(False)
        search_row.addWidget(self.query_edit, 1)
        search_row.addWidget(self.search_button)
        root.addLayout(search_row)

        self.status_label = QLabel(
            "输入歌名或歌手，从 LRCLIB 搜索带时间轴的 LRC 或纯文本歌词",
            self,
        )
        self.status_label.setObjectName("mutedText")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.results_list = QListWidget(splitter)
        self.results_list.setAlternatingRowColors(False)

        preview_container = QWidget(splitter)
        preview_layout = QVBoxLayout(preview_container)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(8)

        preview_controls = QHBoxLayout()
        preview_controls.setContentsMargins(0, 0, 0, 0)
        preview_controls.setSpacing(8)
        self.play_pause_button = QPushButton("▶ 试听", preview_container)
        self.play_pause_button.setAutoDefault(False)
        self.play_pause_button.setEnabled(False)
        self.preview_position_label = QLabel("00:00", preview_container)
        self.preview_position_label.setObjectName("timeDisplay")
        self.preview_slider = QSlider(Qt.Orientation.Horizontal, preview_container)
        self.preview_slider.setRange(0, 0)
        self.preview_slider.setEnabled(False)
        self.preview_duration_label = QLabel("00:00", preview_container)
        self.preview_duration_label.setObjectName("timeDisplay")
        preview_controls.addWidget(self.play_pause_button)
        preview_controls.addWidget(self.preview_position_label)
        preview_controls.addWidget(self.preview_slider, 1)
        preview_controls.addWidget(self.preview_duration_label)
        preview_layout.addLayout(preview_controls)

        self.audio_hint_label = QLabel(
            "请先在创建页选择源歌曲音频，即可试听并同步高亮歌词",
            preview_container,
        )
        self.audio_hint_label.setObjectName("mutedText")
        self.audio_hint_label.setWordWrap(True)
        preview_layout.addWidget(self.audio_hint_label)

        self.preview_edit = QPlainTextEdit(preview_container)
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setPlaceholderText("选择左侧结果后在此预览歌词内容")
        self.preview_edit.viewport().installEventFilter(self)
        self.plain_only_checkbox = QCheckBox("仅导入纯文本（不含时间戳）", preview_container)
        self.plain_only_checkbox.setEnabled(False)
        preview_layout.addWidget(self.preview_edit, 1)
        preview_layout.addWidget(self.plain_only_checkbox)

        splitter.addWidget(self.results_list)
        splitter.addWidget(preview_container)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 6)
        root.addWidget(splitter, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch(1)
        self.apply_button = QPushButton("使用选中歌词", self)
        self.apply_button.setProperty("role", "primary")
        self.apply_button.setEnabled(False)
        self.apply_button.setAutoDefault(False)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.setAutoDefault(False)
        actions.addWidget(self.apply_button)
        actions.addWidget(self.cancel_button)
        root.addLayout(actions)

        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._drain_messages)

        self._playback_timer = QTimer(self)
        self._playback_timer.setInterval(50)
        self._playback_timer.timeout.connect(self._sync_playback_ui)

        self.query_edit.returnPressed.connect(self.start_search)
        self.search_button.clicked.connect(self.start_search)
        self.results_list.currentRowChanged.connect(self._on_row_changed)
        self.results_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.plain_only_checkbox.toggled.connect(self._update_preview)
        self.play_pause_button.clicked.connect(self._toggle_playback)
        self.preview_slider.sliderPressed.connect(self._on_slider_pressed)
        self.preview_slider.sliderMoved.connect(self._on_slider_moved)
        self.preview_slider.sliderReleased.connect(self._on_slider_released)
        self.apply_button.clicked.connect(self._accept_selected)
        self.cancel_button.clicked.connect(self.reject)

        self._init_preview_audio()

    def _init_preview_audio(self) -> None:
        preloaded_duration_ms = self._audio_player.duration_ms()
        if preloaded_duration_ms > 0:
            self._on_audio_ready(preloaded_duration_ms)
            return
        if self._source_audio_path is None:
            return
        self._audio_loading = True
        self.audio_hint_label.setText("正在加载试听音频…")
        if not self._timer.isActive():
            self._timer.start()
        worker = threading.Thread(
            target=self._load_audio_in_background,
            args=(self._source_audio_path,),
            name="lrclib-audio-preview-load",
            daemon=True,
        )
        worker.start()

    def _load_audio_in_background(self, path: Path) -> None:
        try:
            pcm, sample_rate_hz = self._audio_loader(path)
        except Exception as exc:
            self._audio_messages.put(("audio_error", str(exc)))
        else:
            self._audio_messages.put(("audio_ok", (pcm, sample_rate_hz)))

    def _on_audio_ready(self, duration_ms: int) -> None:
        self._audio_ready = duration_ms > 0
        self.play_pause_button.setEnabled(self._audio_ready)
        self.preview_slider.setEnabled(self._audio_ready)
        self.preview_slider.setRange(0, max(0, duration_ms))
        self.preview_duration_label.setText(format_preview_time_ms(duration_ms))
        if self._audio_ready:
            self.audio_hint_label.setText("点击带时间戳的歌词行可直接跳转试听")
        else:
            self.audio_hint_label.setText("音频为空，无法试听")

    def start_search(self) -> None:
        query = self.query_edit.text().strip()
        if not query:
            self.status_label.setText("请输入歌名或关键词")
            self.query_edit.setFocus(Qt.FocusReason.OtherFocusReason)
            return

        self._search_seq += 1
        seq = self._search_seq
        self._search_loading = True
        self.search_button.setEnabled(False)
        self.status_label.setText("正在从 LRCLIB 搜索歌词…")
        if not self._timer.isActive():
            self._timer.start()

        worker = threading.Thread(
            target=self._run_search,
            args=(seq, query),
            name=f"lrclib-search-{seq}",
            daemon=True,
        )
        worker.start()

    def _run_search(self, seq: int, query: str) -> None:
        try:
            tracks = self._search_fn(query)
        except (LrclibError, ValueError) as exc:
            self._messages.put((seq, "error", str(exc)))
        except Exception as exc:
            self._messages.put((seq, "error", f"搜索失败：{exc}"))
        else:
            self._messages.put((seq, "ok", tracks))

    def _drain_messages(self) -> None:
        if self._closed:
            self._timer.stop()
            return

        while True:
            try:
                seq, status, payload = self._messages.get_nowait()
            except queue.Empty:
                break
            if seq != self._search_seq:
                continue
            self._search_loading = False
            self.search_button.setEnabled(True)
            if status == "error":
                self.status_label.setText(str(payload))
                continue
            if status == "ok" and isinstance(payload, list):
                tracks = [item for item in payload if isinstance(item, LrclibTrack)]
                self._populate_results(tracks)

        while True:
            try:
                kind, payload = self._audio_messages.get_nowait()
            except queue.Empty:
                break
            self._audio_loading = False
            if kind == "audio_ok" and isinstance(payload, tuple) and len(payload) == 2:
                pcm, sample_rate_hz = payload
                self._audio_player.load_pcm(pcm, int(sample_rate_hz))
                self._on_audio_ready(self._audio_player.duration_ms())
            elif kind == "audio_error":
                self._audio_ready = False
                self.play_pause_button.setEnabled(False)
                self.preview_slider.setEnabled(False)
                self.audio_hint_label.setText("音频加载失败，无法试听")

        if not self._search_loading and not self._audio_loading:
            self._timer.stop()

    def _populate_results(self, tracks: list[LrclibTrack]) -> None:
        self._tracks = tracks
        self.results_list.clear()
        for track in tracks:
            tag = "LRC" if track.has_synced_lyrics else "纯文本"
            artist = track.artist_name or "未知歌手"
            title = track.track_name or "未知歌曲"
            label = f"{title} — {artist}  [{tag}] ({track.duration_label})"
            self.results_list.addItem(QListWidgetItem(label))

        if not tracks:
            self.status_label.setText("未找到匹配的歌词结果，请尝试更换关键词")
            self._update_preview()
            return

        self.status_label.setText(f"找到 {len(tracks)} 条匹配结果")
        self.results_list.setCurrentRow(0)

    def _on_row_changed(self, _row: int) -> None:
        self._update_preview()

    def _update_preview(self, _checked: bool = False) -> None:
        track = self.selected_track()
        if track is None:
            self._preview_raw_text = ""
            self._timed_lines = ()
            self._active_line_index = None
            self.preview_edit.clear()
            self._apply_line_highlight(None)
            self.plain_only_checkbox.setEnabled(False)
            self.plain_only_checkbox.setChecked(False)
            self.apply_button.setEnabled(False)
            return

        can_choose_plain = track.has_synced_lyrics and track.has_plain_lyrics
        self.plain_only_checkbox.setEnabled(can_choose_plain)
        if not can_choose_plain:
            self.plain_only_checkbox.setChecked(False)

        use_plain = (not track.has_synced_lyrics) or (
            can_choose_plain and self.plain_only_checkbox.isChecked()
        )
        preview_text = ((track.plain_lyrics if use_plain else track.synced_lyrics) or "").strip()
        self._preview_raw_text = preview_text
        self._timed_lines = () if use_plain else parse_timed_preview_lines(preview_text)
        self._active_line_index = None
        self.preview_edit.setPlainText(preview_text)
        self.apply_button.setEnabled(track.has_lyrics)
        self._sync_lyric_highlight(force=True)

    def _toggle_playback(self) -> None:
        if not self._audio_ready:
            return
        if self._audio_player.is_playing():
            self._audio_player.pause()
            self._playback_timer.stop()
            self._sync_playback_ui()
            return
        self._start_playback()

    def _start_playback(self) -> None:
        try:
            self._audio_player.play()
        except Exception:
            self._playback_timer.stop()
            self.play_pause_button.setText("▶ 试听")
            self.audio_hint_label.setText("音频设备不可用，无法试听")
            return
        if not self._playback_timer.isActive():
            self._playback_timer.start()
        self._sync_playback_ui()

    def _on_slider_pressed(self) -> None:
        self._slider_dragging = True

    def _on_slider_moved(self, value: int) -> None:
        self.preview_position_label.setText(format_preview_time_ms(value))
        self._sync_lyric_highlight(position_ms=value)

    def _on_slider_released(self) -> None:
        self._slider_dragging = False
        if not self._audio_ready:
            return
        target_ms = self.preview_slider.value()
        self._audio_player.seek_ms(target_ms)
        self._sync_playback_ui(force_highlight=True)

    def _sync_playback_ui(self, *, force_highlight: bool = False) -> None:
        if self._closed or not self._audio_ready:
            return
        position_ms = self._audio_player.position_ms()
        playing = self._audio_player.is_playing()
        if not self._slider_dragging:
            self.preview_slider.setValue(position_ms)
            self.preview_position_label.setText(format_preview_time_ms(position_ms))
        self.play_pause_button.setText("⏸ 暂停" if playing else "▶ 试听")
        if not playing and self._playback_timer.isActive():
            self._playback_timer.stop()
        if not self._slider_dragging:
            self._sync_lyric_highlight(position_ms=position_ms, force=force_highlight)

    def _sync_lyric_highlight(
        self,
        *,
        position_ms: int | None = None,
        force: bool = False,
    ) -> None:
        if not self._timed_lines:
            if force or self._active_line_index is not None:
                self._active_line_index = None
                self._apply_line_highlight(None)
            return
        if not self._audio_ready:
            if force or self._active_line_index is not None:
                self._active_line_index = None
                self._apply_line_highlight(None)
            return
        current_ms = self._audio_player.position_ms() if position_ms is None else position_ms
        if current_ms == 0 and not self._audio_player.is_playing() and not self._slider_dragging:
            if force or self._active_line_index is not None:
                self._active_line_index = None
                self._apply_line_highlight(None)
            return
        next_line = find_active_preview_line(self._timed_lines, current_ms)
        if force or next_line != self._active_line_index:
            self._active_line_index = next_line
            self._apply_line_highlight(next_line)

    def _apply_line_highlight(self, line_index: int | None) -> None:
        if line_index is None:
            self.preview_edit.setExtraSelections([])
            return
        block = self.preview_edit.document().findBlockByNumber(line_index)
        if not block.isValid():
            self.preview_edit.setExtraSelections([])
            return
        cursor = QTextCursor(block)
        selection = QTextEdit.ExtraSelection()
        selection.cursor = cursor
        selection.format.setBackground(_HIGHLIGHT_BG)
        selection.format.setForeground(_HIGHLIGHT_FG)
        selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        self.preview_edit.setExtraSelections([selection])
        self.preview_edit.setTextCursor(cursor)
        self.preview_edit.centerCursor()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            watched is self.preview_edit.viewport()
            and event.type() == QEvent.Type.MouseButtonRelease
            and isinstance(event, QMouseEvent)
            and event.button() == Qt.MouseButton.LeftButton
            and self._audio_ready
            and not self.preview_edit.textCursor().hasSelection()
        ):
            line_index = self.preview_edit.cursorForPosition(
                event.position().toPoint()
            ).blockNumber()
            target_ms = timestamp_for_preview_line(self._preview_raw_text, line_index)
            if target_ms is not None:
                self._audio_player.seek_ms(target_ms)
                if not self._audio_player.is_playing():
                    self._start_playback()
                else:
                    self._sync_playback_ui(force_highlight=True)
                return True
        return super().eventFilter(watched, event)

    def _on_item_double_clicked(self, _item: QListWidgetItem) -> None:
        self._accept_selected()

    def _accept_selected(self) -> None:
        if self.selected_track() is not None:
            self.accept()

    def selected_track(self) -> LrclibTrack | None:
        row = self.results_list.currentRow()
        if 0 <= row < len(self._tracks):
            return self._tracks[row]
        return None

    def prefer_plain_text(self) -> bool:
        return self.plain_only_checkbox.isEnabled() and self.plain_only_checkbox.isChecked()

    def done(self, result: int) -> None:
        self._closed = True
        self._timer.stop()
        self._playback_timer.stop()
        self._audio_player.close()
        super().done(result)
