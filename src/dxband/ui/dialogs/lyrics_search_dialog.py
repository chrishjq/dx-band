# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Modal dialog for searching and previewing lyrics from LRCLIB."""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer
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
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from dxband.services.lrclib_client import LrclibError, LrclibTrack, search_lrclib


class LyricsSearchDialog(QDialog):
    """Search LRCLIB online and let the user pick synced LRC or plain lyrics."""

    def __init__(
        self,
        initial_query: str = "",
        search_fn: Callable[[str], list[LrclibTrack]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._search_fn: Callable[[str], list[LrclibTrack]] = (
            search_fn if search_fn is not None else search_lrclib
        )
        self._tracks: list[LrclibTrack] = []
        self._search_seq = 0
        self._messages: queue.SimpleQueue[tuple[int, str, object]] = queue.SimpleQueue()

        self.setObjectName("lyricsSearchDialog")
        self.setWindowTitle("联网搜索歌词 · LRCLIB")
        self.setModal(True)
        self.setMinimumSize(640, 440)
        self.resize(760, 520)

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
        self.preview_edit = QPlainTextEdit(preview_container)
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setPlaceholderText("选择左侧结果后在此预览歌词内容")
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

        self.query_edit.returnPressed.connect(self.start_search)
        self.search_button.clicked.connect(self.start_search)
        self.results_list.currentRowChanged.connect(self._on_row_changed)
        self.results_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.plain_only_checkbox.toggled.connect(self._update_preview)
        self.apply_button.clicked.connect(self._accept_selected)
        self.cancel_button.clicked.connect(self.reject)

    def start_search(self) -> None:
        query = self.query_edit.text().strip()
        if not query:
            self.status_label.setText("请输入歌名或关键词")
            self.query_edit.setFocus(Qt.FocusReason.OtherFocusReason)
            return

        self._search_seq += 1
        seq = self._search_seq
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
        while True:
            try:
                seq, status, payload = self._messages.get_nowait()
            except queue.Empty:
                return
            if seq != self._search_seq:
                continue
            self.search_button.setEnabled(True)
            self._timer.stop()
            if status == "error":
                self.status_label.setText(str(payload))
                continue
            if status == "ok" and isinstance(payload, list):
                tracks = [item for item in payload if isinstance(item, LrclibTrack)]
                self._populate_results(tracks)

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
            self.preview_edit.clear()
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
        preview_text = track.plain_lyrics if use_plain else track.synced_lyrics
        self.preview_edit.setPlainText((preview_text or "").strip())
        self.apply_button.setEnabled(track.has_lyrics)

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
        self._timer.stop()
        super().done(result)
