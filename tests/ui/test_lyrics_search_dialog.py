# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QDialog
from pytestqt.qtbot import QtBot

from dxband.services.lrclib_client import LrclibError, LrclibTrack
from dxband.ui.dialogs.lyrics_search_dialog import LyricsSearchDialog


def test_lyrics_search_dialog_displays_results_and_toggles_plain_preview(qtbot: QtBot) -> None:
    tracks = [
        LrclibTrack(
            id=1,
            track_name="晴天",
            artist_name="周杰伦",
            duration_seconds=269.0,
            synced_lyrics="[00:29.30] 故事的小黄花",
            plain_lyrics="故事的小黄花",
        ),
        LrclibTrack(
            id=2,
            track_name="晴天（纯文本）",
            artist_name="翻唱",
            duration_seconds=200.0,
            plain_lyrics="纯文本第一行",
        ),
    ]

    dialog = LyricsSearchDialog(initial_query="晴天", search_fn=lambda _q: tracks)
    qtbot.addWidget(dialog)

    assert dialog.results_list.count() == 0
    dialog.start_search()
    qtbot.waitUntil(lambda: dialog.results_list.count() == 2, timeout=1500)

    assert "[LRC] (04:29)" in dialog.results_list.item(0).text()
    assert "[纯文本] (03:20)" in dialog.results_list.item(1).text()
    assert dialog.preview_edit.toPlainText() == "[00:29.30] 故事的小黄花"
    assert dialog.plain_only_checkbox.isEnabled()
    assert dialog.apply_button.isEnabled()

    dialog.plain_only_checkbox.setChecked(True)
    assert dialog.preview_edit.toPlainText() == "故事的小黄花"
    assert dialog.prefer_plain_text() is True

    dialog.results_list.setCurrentRow(1)
    assert dialog.preview_edit.toPlainText() == "纯文本第一行"
    assert not dialog.plain_only_checkbox.isEnabled()
    assert dialog.prefer_plain_text() is False

    dialog.results_list.setCurrentRow(0)
    dialog.apply_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    selected = dialog.selected_track()
    assert selected is not None and selected.id == 1


def test_lyrics_search_dialog_shows_error_status_on_failure(qtbot: QtBot) -> None:
    def failing_search(_query: str) -> list[LrclibTrack]:
        raise LrclibError("无法连接到 LRCLIB，请检查网络连接")

    dialog = LyricsSearchDialog(initial_query="晴天", search_fn=failing_search)
    qtbot.addWidget(dialog)

    dialog.start_search()
    qtbot.waitUntil(lambda: "无法连接到 LRCLIB" in dialog.status_label.text(), timeout=1500)

    assert dialog.search_button.isEnabled()
    assert not dialog.apply_button.isEnabled()


def test_lyrics_search_dialog_double_click_accepts_selection(qtbot: QtBot) -> None:
    tracks = [
        LrclibTrack(
            id=42,
            track_name="海阔天空",
            artist_name="Beyond",
            duration_seconds=326.0,
            synced_lyrics="[00:18.00] 今天我寒夜里看雪飘过",
        )
    ]

    dialog = LyricsSearchDialog(initial_query="海阔天空", search_fn=lambda _q: tracks)
    qtbot.addWidget(dialog)

    dialog.start_search()
    qtbot.waitUntil(lambda: dialog.results_list.count() == 1, timeout=1500)

    item = dialog.results_list.item(0)
    dialog.results_list.itemDoubleClicked.emit(item)
    assert dialog.result() == QDialog.DialogCode.Accepted
    selected = dialog.selected_track()
    assert selected is not None and selected.id == 42


class FakePreviewAudioPlayer:
    def __init__(self) -> None:
        self._duration_ms = 0
        self._position_ms = 0
        self._playing = False
        self.closed = False
        self.seek_history: list[int] = []

    def load_pcm(self, pcm: NDArray[np.float32], sample_rate_hz: int = 44_100) -> None:
        self._duration_ms = round(len(pcm) * 1000 / sample_rate_hz)
        self._position_ms = 0
        self._playing = False

    def play(self) -> None:
        if self._duration_ms > 0:
            self._playing = True

    def pause(self) -> None:
        self._playing = False

    def stop(self) -> None:
        self._playing = False
        self._position_ms = 0

    def seek_ms(self, position_ms: int) -> None:
        clamped = max(0, min(self._duration_ms, position_ms))
        self._position_ms = clamped
        self.seek_history.append(clamped)

    def position_ms(self) -> int:
        return self._position_ms

    def duration_ms(self) -> int:
        return self._duration_ms

    def is_playing(self) -> bool:
        return self._playing

    def close(self) -> None:
        self._playing = False
        self.closed = True


def test_lyrics_search_dialog_disables_audio_preview_without_source_audio(qtbot: QtBot) -> None:
    player = FakePreviewAudioPlayer()
    dialog = LyricsSearchDialog(initial_query="晴天", audio_player=player)
    qtbot.addWidget(dialog)

    assert not dialog.play_pause_button.isEnabled()
    assert not dialog.preview_slider.isEnabled()
    assert "请先在创建页选择源歌曲音频" in dialog.audio_hint_label.text()
    dialog.reject()
    assert player.closed


def test_lyrics_search_dialog_syncs_lyric_highlight_across_candidates(
    qtbot: QtBot, tmp_path: Path
) -> None:
    tracks = [
        LrclibTrack(
            id=1,
            track_name="灰色轨迹",
            artist_name="Beyond",
            duration_seconds=326.0,
            synced_lyrics="[00:10.00]版本一第一句\n[00:20.00]版本一第二句",
            plain_lyrics="版本一第一句\n版本一第二句",
        ),
        LrclibTrack(
            id=2,
            track_name="灰色轨迹 (Live)",
            artist_name="Beyond",
            duration_seconds=330.0,
            synced_lyrics="[00:08.00]版本二第一句\n[00:18.00]版本二第二句\n[00:30.00]版本二第三句",
            plain_lyrics="版本二第一句\n版本二第二句\n版本二第三句",
        ),
    ]
    source_path = tmp_path / "source.mp3"
    source_path.write_bytes(b"fake")
    player = FakePreviewAudioPlayer()
    fake_pcm = np.zeros((44_100 * 60, 2), dtype=np.float32)

    dialog = LyricsSearchDialog(
        initial_query="灰色轨迹",
        search_fn=lambda _q: tracks,
        source_audio_path=source_path,
        audio_player=player,
        audio_loader=lambda _p: (fake_pcm, 44_100),
    )
    qtbot.addWidget(dialog)
    dialog.start_search()
    qtbot.waitUntil(
        lambda: dialog.play_pause_button.isEnabled() and dialog.results_list.count() == 2,
        timeout=1500,
    )

    assert dialog.preview_duration_label.text() == "01:00"
    dialog.play_pause_button.click()
    assert player.is_playing()
    assert dialog.play_pause_button.text() == "⏸ 暂停"

    # Advance playback to 00:22 -> highlights line 1 ("[00:20.00]版本一第二句").
    player.seek_ms(22_000)
    dialog._sync_playback_ui()
    assert dialog.preview_position_label.text() == "00:22"
    selections = dialog.preview_edit.extraSelections()
    assert len(selections) == 1
    assert selections[0].cursor.blockNumber() == 1

    # Switch to candidate 2 without stopping audio -> highlights line 1 at 00:18.00.
    dialog.results_list.setCurrentRow(1)
    assert player.is_playing()
    selections = dialog.preview_edit.extraSelections()
    assert len(selections) == 1
    assert selections[0].cursor.blockNumber() == 1

    # Switching to plain text clears highlight while preserving playback.
    dialog.plain_only_checkbox.setChecked(True)
    assert player.is_playing()
    assert dialog.preview_edit.extraSelections() == []
    dialog.reject()
    assert player.closed


def test_lyrics_search_dialog_click_line_seeks_and_accept_closes_player(
    qtbot: QtBot, tmp_path: Path
) -> None:
    tracks = [
        LrclibTrack(
            id=10,
            track_name="海阔天空",
            artist_name="Beyond",
            duration_seconds=326.0,
            synced_lyrics="[00:10.00]第一句\n[00:25.50]第二句\n[00:40.00]第三句",
        )
    ]
    source_path = tmp_path / "song.mp3"
    source_path.write_bytes(b"fake")
    player = FakePreviewAudioPlayer()
    fake_pcm = np.zeros((44_100 * 60, 2), dtype=np.float32)

    dialog = LyricsSearchDialog(
        initial_query="海阔天空",
        search_fn=lambda _q: tracks,
        source_audio_path=source_path,
        audio_player=player,
        audio_loader=lambda _p: (fake_pcm, 44_100),
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.start_search()
    qtbot.waitUntil(
        lambda: dialog.play_pause_button.isEnabled() and dialog.results_list.count() == 1,
        timeout=1500,
    )

    block = dialog.preview_edit.document().findBlockByNumber(1)
    cursor = QTextCursor(block)
    click_pos = dialog.preview_edit.cursorRect(cursor).center()
    qtbot.mouseClick(dialog.preview_edit.viewport(), Qt.MouseButton.LeftButton, pos=click_pos)

    assert player.seek_history[-1] == 25_500
    assert player.is_playing()
    selections = dialog.preview_edit.extraSelections()
    assert len(selections) == 1
    assert selections[0].cursor.blockNumber() == 1

    dialog.apply_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert player.closed
