# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Embedded QWebEngineView widget for editing chords and lyrics on a jianpu score."""

from __future__ import annotations

import json

from PySide6.QtCore import QCoreApplication, QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QShowEvent
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QVBoxLayout, QWidget

from dxband.lyrics.jianpu_score_editor import JianpuScoreEditorState
from dxband.resource_paths import JIANPU_EDITOR_ROOT


class JianpuEditorBridge(QObject):
    """QWebChannel bridge receiving edit actions from the jianpu editor page."""

    def __init__(self, owner: JianpuScoreEditorWidget) -> None:
        super().__init__(owner)
        self._owner = owner

    @Slot()
    def ready(self) -> None:
        self._owner._on_bridge_ready()

    @Slot(int, str)
    def editChord(self, beat_index: int, raw_label: str) -> None:
        self._owner.edit_chord(beat_index, raw_label)

    @Slot(int, int)
    def moveChord(self, from_beat: int, to_beat: int) -> None:
        self._owner.move_chord(from_beat, to_beat)

    @Slot(str, int)
    def shiftLyrics(self, unit_ids_json: str, delta_slots: int) -> None:
        try:
            unit_ids = json.loads(unit_ids_json)
        except json.JSONDecodeError:
            return
        if not isinstance(unit_ids, list):
            return
        self._owner.shift_lyrics([str(uid) for uid in unit_ids], delta_slots)

    @Slot()
    def undo(self) -> None:
        self._owner.undo()

    @Slot()
    def redo(self) -> None:
        self._owner.redo()

    @Slot(str)
    def selectionChanged(self, unit_ids_json: str) -> None:
        try:
            unit_ids = json.loads(unit_ids_json)
        except json.JSONDecodeError:
            return
        if isinstance(unit_ids, list):
            self._owner._set_selected_unit_ids([str(uid) for uid in unit_ids])

    @Slot(int)
    def seekTo(self, position_ms: int) -> None:
        self._owner.seek_requested.emit(max(0, position_ms))


class JianpuScoreEditorWidget(QWidget):
    """Interactive jianpu score editor backed by QWebEngineView and JianpuScoreEditorState."""

    state_changed = Signal()
    status_message = Signal(str)
    selection_changed = Signal(int)
    seek_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("jianpuScoreEditorWidget")
        self.state: JianpuScoreEditorState | None = None
        self.mode: str = "degree"
        self.selected_unit_ids: list[str] = []
        self._bridge_ready = False
        self._pending_position_ms: int | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.web_view = QWebEngineView(self)
        self.web_view.setObjectName("jianpuScoreWebView")
        layout.addWidget(self.web_view)

        self._channel = QWebChannel(self.web_view.page())
        self._bridge = JianpuEditorBridge(self)
        self._channel.registerObject("editorBridge", self._bridge)
        self.web_view.page().setWebChannel(self._channel)
        self.web_view.loadFinished.connect(self._on_load_finished)
        self.web_view.setUrl(QUrl.fromLocalFile(str(JIANPU_EDITOR_ROOT / "index.html")))
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._cleanup_web_view)

    def _cleanup_web_view(self) -> None:
        self._bridge_ready = False
        page = self.web_view.page()
        if page is not None:
            page.deleteLater()
        self.web_view.deleteLater()

    def _on_load_finished(self, ok: bool) -> None:
        if ok and self._bridge_ready:
            self._push_render()

    def _on_bridge_ready(self) -> None:
        self._bridge_ready = True
        self._push_render()
        if self._pending_position_ms is not None:
            self.set_position_ms(self._pending_position_ms)

    def _run_js(self, script: str) -> None:
        if self._bridge_ready:
            self.web_view.page().runJavaScript(script)

    def _push_render(self) -> None:
        if self.state is None or not self._bridge_ready:
            return
        payload = self.state.to_payload(self.mode)
        self._run_js(f"window.dxEditorRender?.({json.dumps(payload, ensure_ascii=False)})")
        self.web_view.update()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._push_render)

    def set_state(self, state: JianpuScoreEditorState | None, mode: str) -> None:
        self.state = state
        self.mode = mode
        self.selected_unit_ids = []
        self.selection_changed.emit(0)
        self._push_render()

    def set_mode(self, mode: str) -> None:
        if mode == self.mode:
            return
        self.mode = mode
        self._push_render()

    def _set_selected_unit_ids(self, unit_ids: list[str]) -> None:
        self.selected_unit_ids = unit_ids
        self.selection_changed.emit(len(unit_ids))

    def edit_chord(self, beat_index: int, raw_label: str) -> tuple[bool, str]:
        if self.state is None:
            return False, ""
        ok, message = self.state.set_beat_chord(beat_index, raw_label, self.mode)
        if not ok:
            if message:
                self._run_js(f"window.dxEditorShowToast?.({json.dumps(message)})")
                self.status_message.emit(message)
            self._push_render()
            return False, message
        self._push_render()
        if message:
            self.status_message.emit(message)
        self.state_changed.emit()
        return True, message

    def move_chord(self, from_beat: int, to_beat: int) -> tuple[bool, str]:
        if self.state is None:
            return False, ""
        ok, message = self.state.move_chord(from_beat, to_beat)
        if not ok:
            if message:
                self._run_js(f"window.dxEditorShowToast?.({json.dumps(message)})")
                self.status_message.emit(message)
            return False, message
        self._push_render()
        if message:
            self.status_message.emit(message)
        self.state_changed.emit()
        return True, message

    def shift_lyrics(self, unit_ids: list[str], delta_slots: int) -> tuple[bool, str]:
        if self.state is None:
            return False, ""
        ok, message = self.state.shift_lyrics(unit_ids, delta_slots)
        if not ok:
            if message:
                self._run_js(f"window.dxEditorShowToast?.({json.dumps(message)})")
                self.status_message.emit(message)
            return False, message
        self._push_render()
        if message:
            self.status_message.emit(message)
        self.state_changed.emit()
        return True, message

    def shift_selected_lyrics(self, delta_slots: int) -> tuple[bool, str]:
        if not self.selected_unit_ids:
            msg = "请先选中要移动的歌词"
            self._run_js(f"window.dxEditorShowToast?.({json.dumps(msg)})")
            self.status_message.emit(msg)
            return False, msg
        return self.shift_lyrics(list(self.selected_unit_ids), delta_slots)

    def undo(self) -> bool:
        if self.state is None or not self.state.undo():
            return False
        self._push_render()
        self.status_message.emit("已撤销")
        self.state_changed.emit()
        return True

    def redo(self) -> bool:
        if self.state is None or not self.state.redo():
            return False
        self._push_render()
        self.status_message.emit("已重做")
        self.state_changed.emit()
        return True

    def set_position_ms(self, position_ms: int) -> None:
        self._pending_position_ms = position_ms
        self._run_js(f"window.dxEditorSetPositionMs?.({int(position_ms)})")

    def reveal_lyric(self, line_id: str, char_index: int) -> None:
        self._run_js(
            f"window.dxEditorRevealLyric?.({json.dumps(line_id)}, {int(char_index)})"
        )
