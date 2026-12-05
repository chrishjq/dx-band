# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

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
