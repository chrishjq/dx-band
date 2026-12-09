# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

import json
import shutil
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QMimeData, QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QDrag, QDropEvent
from PySide6.QtWidgets import QDialog, QPushButton
from pytest import MonkeyPatch
from pytestqt.qtbot import QtBot

from dxband.creation.package_validator import SongPackageValidator
from dxband.services.playlist_service import PlaylistService
from dxband.ui import main_window
from dxband.ui.dialogs.add_to_playlist_dialog import AddToPlaylistDialog
from dxband.ui.services.settings_service import SettingsService


def _copy_song(source: Path, song_id: str, title: str) -> Path:
    destination = source.parent / song_id
    shutil.copytree(source, destination)
    song_path = destination / "song.json"
    payload = json.loads(song_path.read_text(encoding="utf-8"))
    payload.update(song_id=song_id, title=title)
    song_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    lyrics_path = destination / "lyrics.json"
    lyrics_payload = json.loads(lyrics_path.read_text(encoding="utf-8"))
    lyrics_payload["title"] = title
    lyrics_path.write_text(json.dumps(lyrics_payload, ensure_ascii=False), encoding="utf-8")
    return destination


def test_playlist_manual_next_stays_stopped_and_auto_next_plays(
    qtbot: QtBot,
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
    package_factory: Callable[[], Path],
) -> None:
    first_path = package_factory()
    second_id = "20260930-193001-b1c2d3e4"
    second_path = _copy_song(first_path, second_id, "第二首歌")

    settings = QSettings(str(tmp_path / "playlist.ini"), QSettings.Format.IniFormat)
    settings.setValue("library/root", str(tmp_path))
    settings_service = SettingsService(settings)
    monkeypatch.setattr(main_window, "SettingsService", lambda: settings_service)
    window = main_window.MainWindow()
    qtbot.addWidget(window)

    window._add_to_playlist((first_path, second_path))
    assert window.playlist_service.load() == (first_path.name, second_id)
    window.playback_controller._package = window._available_songs[first_path.name]
    window._refresh_playlist()
    playing_color = QColor("#173a2b")
    assert all(
        window.playlist_page.song_list.item(0, column).background().color() == playing_color
        for column in range(4)
    )
    assert all(window.playlist_page.song_list.item(0, column).font().bold() for column in range(4))
    assert all(
        window.playlist_page.song_list.item(1, column).background().color() != playing_color
        for column in range(4)
    )
    assert window.playback_page.next_song_label.text() == "下一首：第二首歌 — 测试歌手"
    assert window.playback_page.next_song_button.isEnabled()
    assert not window.playback_page.previous_song_button.isEnabled()

    requests: list[tuple[Path, bool]] = []
    stopped: list[bool] = []
    monkeypatch.setattr(
        window.library_controller,
        "load_path",
        lambda path, auto_play=False: requests.append((path, auto_play)),
    )
    monkeypatch.setattr(
        window.playback_controller,
        "stop_for_song_change",
        lambda: stopped.append(True),
    )
    window.playback_page.auto_play_next_check.setChecked(True)
    assert settings_service.load_auto_play_next()

    window.playback_page.next_song_button.click()
    assert requests == [(second_path, False)]
    assert stopped == [True]

    window._song_finished()
    assert requests[-1] == (second_path, True)
    assert len(stopped) == 1

    window.playback_controller._package = window._available_songs[second_id]
    window._refresh_playlist()
    assert not window.playback_page.next_song_button.isEnabled()
    assert "暂无后续歌曲" in window.playback_page.next_song_label.text()
    assert window.playback_page.previous_song_button.isEnabled()
    assert "测试歌曲" in window.playback_page.previous_song_button.toolTip()

    window.playback_page.previous_song_button.click()
    assert requests[-1] == (first_path, False)
    assert stopped == [True, True]
    window.close()


def test_playlist_loop_wraps_to_first_song_when_finished(
    qtbot: QtBot,
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
    package_factory: Callable[[], Path],
) -> None:
    first_path = package_factory()
    second_id = "20260930-193001-b1c2d3e4"
    second_path = _copy_song(first_path, second_id, "第二首歌")

    settings = QSettings(str(tmp_path / "playlist-loop.ini"), QSettings.Format.IniFormat)
    settings.setValue("library/root", str(tmp_path))
    settings_service = SettingsService(settings)
    monkeypatch.setattr(main_window, "SettingsService", lambda: settings_service)
    window = main_window.MainWindow()
    qtbot.addWidget(window)

    window._add_to_playlist((first_path, second_path))
    window.playback_controller._package = window._available_songs[second_id]
    window._current_playlist_index = 1
    window._refresh_playlist()
    assert not window.playback_page.next_song_button.isEnabled()
    assert "暂无后续歌曲" in window.playback_page.next_song_label.text()

    window.playback_page.loop_playlist_check.setChecked(True)
    assert settings_service.load_loop_playlist()
    assert window.playback_page.next_song_button.isEnabled()
    assert window.playback_page.next_song_label.text() == "下一首：测试歌曲 — 测试歌手"

    requests: list[tuple[Path, bool]] = []
    monkeypatch.setattr(
        window.library_controller,
        "load_path",
        lambda path, auto_play=False: requests.append((path, auto_play)),
    )
    window.playback_page.auto_play_next_check.setChecked(True)
    window._song_finished()
    assert requests == [(first_path, True)]
    window.close()


def test_library_double_click_auditions_in_playback_without_adding_to_playlist(
    qtbot: QtBot,
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
    package_factory: Callable[[], Path],
) -> None:
    first_path = package_factory()
    second_id = "20260930-193001-b1c2d3e4"
    second_path = _copy_song(first_path, second_id, "第二首歌")

    settings = QSettings(str(tmp_path / "playlist-duplicate.ini"), QSettings.Format.IniFormat)
    settings.setValue("library/root", str(tmp_path))
    monkeypatch.setattr(main_window, "SettingsService", lambda: SettingsService(settings))
    window = main_window.MainWindow()
    qtbot.addWidget(window)
    window._add_to_playlist((first_path,))
    window.playback_controller._package = window._available_songs[first_path.name]
    window._refresh_playlist()
    playlist_before = window.playlist_service.load()

    load_requests: list[tuple[Path, bool]] = []
    edit_requests: list[Path] = []
    monkeypatch.setattr(
        window.library_controller,
        "load_path",
        lambda path, auto_play=False: load_requests.append((path, auto_play)),
    )
    monkeypatch.setattr(window.library_controller, "edit_path", edit_requests.append)
    row = next(
        row
        for row in range(window.library_page.song_list.rowCount())
        if window.library_page.song_list.item(row, 0).toolTip() == str(second_path)
    )
    window.library_page.song_list.cellDoubleClicked.emit(row, 0)

    assert window.pages.currentWidget() is window.playback_page
    assert window.navigation.currentRow() == 1
    assert load_requests == [(second_path, False)]
    assert edit_requests == []
    assert window.playlist_service.load() == playlist_before
    assert window._pending_playlist_entry is None
    window.close()


def test_playback_defaults_to_first_song_in_saved_playlist_without_playing(
    qtbot: QtBot,
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
    package_factory: Callable[[], Path],
) -> None:
    first_path = package_factory()
    second_id = "20260930-193001-b1c2d3e4"
    third_id = "20260930-193002-c1d2e3f4"
    _copy_song(first_path, second_id, "第二首歌")
    _copy_song(first_path, third_id, "第三首歌")
    PlaylistService(tmp_path).add((first_path.name, second_id, third_id))
    settings = QSettings(str(tmp_path / "playlist-default.ini"), QSettings.Format.IniFormat)
    settings.setValue("library/root", str(tmp_path))
    monkeypatch.setattr(main_window, "SettingsService", lambda: SettingsService(settings))
    requests: list[tuple[Path, bool]] = []
    monkeypatch.setattr(
        main_window.LibraryController,
        "load_path",
        lambda _controller, path, auto_play=False: requests.append((path, auto_play)),
    )
    window = main_window.MainWindow()
    qtbot.addWidget(window)

    assert window.pages.currentWidget() is window.library_page
    assert requests == []
    window.navigation.setCurrentRow(1)

    assert requests == [(first_path, False)]
    assert window.playback_page.song_label.text() == "测试歌曲 — 测试歌手"
    assert window.playback_page.state_label.text() == "正在加载"
    assert window.playback_page.next_song_label.text() == "下一首：第二首歌 — 测试歌手"
    assert not window.playback_page.play_button.isEnabled()
    window._refresh_playlist()
    assert requests == [(first_path, False)]
    assert not any(
        button.text() == "加载到播放控制"
        for button in window.playlist_page.findChildren(QPushButton)
    )
    loaded: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        window.playback_controller,
        "load_package",
        lambda package, auto_play=False: loaded.append((package.config.song_id, auto_play)),
    )
    window.library_controller.song_load_requested.emit(
        (window._available_songs[first_path.name], False)
    )
    assert loaded == [(first_path.name, False)]
    assert window._current_playlist_index == 0
    window.close()


def test_adding_first_song_while_on_playback_page_starts_loading_without_playing(
    qtbot: QtBot,
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
    package_factory: Callable[[], Path],
) -> None:
    song_path = package_factory()
    settings = QSettings(str(tmp_path / "playlist-empty.ini"), QSettings.Format.IniFormat)
    settings.setValue("library/root", str(tmp_path))
    monkeypatch.setattr(main_window, "SettingsService", lambda: SettingsService(settings))
    window = main_window.MainWindow()
    qtbot.addWidget(window)
    requests: list[tuple[Path, bool]] = []
    monkeypatch.setattr(
        window.library_controller,
        "load_path",
        lambda path, auto_play=False: requests.append((path, auto_play)),
    )

    window.navigation.setCurrentRow(1)
    assert window.playback_page.song_label.text() == "播放列表为空，请先添加歌曲"
    assert requests == []

    window._add_to_playlist((song_path,))
    assert requests == [(song_path, False)]
    assert window.playback_page.song_label.text() == "测试歌曲 — 测试歌手"
    assert window.playback_page.state_label.text() == "正在加载"
    window.close()


def test_explicit_library_load_is_not_replaced_by_default_playlist_song(
    qtbot: QtBot,
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
    package_factory: Callable[[], Path],
) -> None:
    first_path = package_factory()
    second_path = _copy_song(first_path, "20260930-193001-b1c2d3e4", "指定歌曲")
    PlaylistService(tmp_path).add((first_path.name,))
    settings = QSettings(str(tmp_path / "playlist-explicit.ini"), QSettings.Format.IniFormat)
    settings.setValue("library/root", str(tmp_path))
    monkeypatch.setattr(main_window, "SettingsService", lambda: SettingsService(settings))
    window = main_window.MainWindow()
    qtbot.addWidget(window)
    requests: list[Path] = []
    monkeypatch.setattr(
        window.library_controller,
        "load_path",
        lambda path, auto_play=False: requests.append(path),
    )

    window.library_page.load_requested.emit(second_path)

    assert window.pages.currentWidget() is window.playback_page
    assert requests == [second_path]
    assert window.playback_page.song_label.text() == "指定歌曲 — 测试歌手"
    window._song_load_failed("测试加载失败")
    assert window.playback_page.state_label.text() == "加载失败"
    window.close()


def test_add_to_playlist_dialog_supports_search_and_multi_select(
    qtbot: QtBot,
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
    package_factory: Callable[[], Path],
) -> None:
    first_path = package_factory()
    second_id = "20260930-193001-b1c2d3e4"
    third_id = "20260930-193002-c1d2e3f4"
    second_path = _copy_song(first_path, second_id, "海阔天空")
    third_path = _copy_song(first_path, third_id, "光辉岁月")

    validator = SongPackageValidator()
    songs = [
        validator.validate(path, verify_media=False)
        for path in (first_path, second_path, third_path)
    ]
    dialog = AddToPlaylistDialog(songs, existing_song_ids=(first_path.name,))
    qtbot.addWidget(dialog)

    assert dialog.song_list.rowCount() == 3
    assert not dialog.confirm_button.isEnabled()

    dialog.search_edit.setText("海阔")
    assert dialog.song_list.rowCount() == 1
    dialog.song_list.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert dialog.selected_song_ids() == (second_id,)
    assert dialog.selection_label.text() == "已选 1 首"

    dialog.search_edit.setText("光辉")
    assert dialog.song_list.rowCount() == 1
    dialog.song_list.cellClicked.emit(0, 1)
    assert dialog.selected_song_ids() == (second_id, third_id)
    assert dialog.selection_label.text() == "已选 2 首"
    assert dialog.confirm_button.isEnabled()

    dialog.search_edit.clear()
    assert dialog.song_list.rowCount() == 3
    checked_ids = [
        dialog.song_list.item(row, 0).data(Qt.ItemDataRole.UserRole)
        for row in range(dialog.song_list.rowCount())
        if dialog.song_list.item(row, 0).checkState() == Qt.CheckState.Checked
    ]
    assert checked_ids == [second_id, third_id]

    settings = QSettings(str(tmp_path / "playlist-dialog.ini"), QSettings.Format.IniFormat)
    settings.setValue("library/root", str(tmp_path))
    monkeypatch.setattr(main_window, "SettingsService", lambda: SettingsService(settings))
    window = main_window.MainWindow()
    qtbot.addWidget(window)
    assert window.playlist_page.add_songs_button.text() == "添加歌曲"

    def accept_with_selection(dlg: AddToPlaylistDialog) -> int:
        dlg._selected_song_ids = [second_id, third_id]
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(AddToPlaylistDialog, "exec", accept_with_selection)
    window.playlist_page.add_songs_button.click()

    assert window.playlist_service.load() == (second_id, third_id)
    assert window.playlist_page.song_list.rowCount() == 2
    window.close()


def test_playlist_drag_and_drop_reorders_songs_and_tracks_current_index(
    qtbot: QtBot,
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
    package_factory: Callable[[], Path],
) -> None:
    first_path = package_factory()
    second_id = "20260930-193001-b1c2d3e4"
    third_id = "20260930-193002-c1d2e3f4"
    _copy_song(first_path, second_id, "第二首歌")
    _copy_song(first_path, third_id, "第三首歌")
    PlaylistService(tmp_path).add((first_path.name, second_id, third_id))

    settings = QSettings(str(tmp_path / "playlist-dnd.ini"), QSettings.Format.IniFormat)
    settings.setValue("library/root", str(tmp_path))
    monkeypatch.setattr(main_window, "SettingsService", lambda: SettingsService(settings))
    window = main_window.MainWindow()
    qtbot.addWidget(window)
    window.playback_controller._package = window._available_songs[second_id]
    window._current_playlist_index = 1
    window._refresh_playlist()

    table = window.playlist_page.song_list
    table.resize(400, 300)
    table.show()
    qtbot.wait(1)

    table.selectRow(0)
    row2_rect = table.visualRect(table.model().index(2, 0))
    drop_pos = QPointF(row2_rect.center().x(), row2_rect.bottom() - 1)
    event = QDropEvent(
        drop_pos,
        Qt.DropAction.MoveAction,
        QMimeData(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    monkeypatch.setattr(event, "source", lambda: table)
    table.dropEvent(event)

    assert window.playlist_service.load() == (second_id, third_id, first_path.name)
    assert window._current_playlist_index == 0
    assert table.currentRow() == 2

    window._reorder_playlist_song(2, 0)
    assert window.playlist_service.load() == (first_path.name, second_id, third_id)
    assert window._current_playlist_index == 1
    window.close()


def test_playlist_start_drag_preserves_all_rows_without_qt_clear_or_remove(
    qtbot: QtBot,
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
    package_factory: Callable[[], Path],
) -> None:
    first_path = package_factory()
    second_id = "20260930-193001-b1c2d3e4"
    third_id = "20260930-193002-c1d2e3f4"
    _copy_song(first_path, second_id, "第二首歌")
    _copy_song(first_path, third_id, "第三首歌")
    PlaylistService(tmp_path).add((first_path.name, second_id, third_id))

    settings = QSettings(str(tmp_path / "playlist-start-drag.ini"), QSettings.Format.IniFormat)
    settings.setValue("library/root", str(tmp_path))
    monkeypatch.setattr(main_window, "SettingsService", lambda: SettingsService(settings))
    window = main_window.MainWindow()
    qtbot.addWidget(window)
    window._refresh_playlist()

    table = window.playlist_page.song_list
    table.resize(400, 300)
    table.show()
    qtbot.wait(1)

    target_drop_row = 2

    def fake_exec(self: QDrag, *_args: object) -> Qt.DropAction:
        rect = table.visualRect(table.model().index(target_drop_row, 0))
        drop_pos = QPointF(rect.center().x(), rect.bottom() - 1)
        event = QDropEvent(
            drop_pos,
            Qt.DropAction.MoveAction,
            self.mimeData(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        monkeypatch.setattr(event, "source", lambda: table)
        table.dropEvent(event)
        return Qt.DropAction.MoveAction

    monkeypatch.setattr(QDrag, "exec", fake_exec)

    table.selectRow(0)
    table.startDrag(Qt.DropAction.MoveAction)

    assert table.rowCount() == 3
    assert [table.item(row, 1).text() for row in range(3)] == ["第二首歌", "第三首歌", "测试歌曲"]
    assert window.playlist_service.load() == (second_id, third_id, first_path.name)
    assert table._drag_source_row == -1

    target_drop_row = 1
    table.selectRow(1)
    table.startDrag(Qt.DropAction.MoveAction)

    assert table.rowCount() == 3
    assert [table.item(row, 1).text() for row in range(3)] == ["第二首歌", "第三首歌", "测试歌曲"]
    assert window.playlist_service.load() == (second_id, third_id, first_path.name)
    window.close()
