# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from pathlib import Path

from PySide6.QtMultimedia import QMediaPlayer
from pytest import MonkeyPatch
from pytestqt.qtbot import QtBot

from dxband.video.background_video_engine import BackgroundVideoEngine


class _FakePlayer:
    def __init__(self) -> None:
        self.source = None
        self._position = 0
        self._duration = 8_000
        self._state = QMediaPlayer.PlaybackState.StoppedState
        self.positions: list[int] = []
        self.play_calls = 0
        self.pause_calls = 0

    def setLoops(self, _loops: object) -> None:
        return

    def setAudioOutput(self, _output: object) -> None:
        return

    def setVideoOutput(self, _output: object) -> None:
        return

    def setSource(self, source: object) -> None:
        self.source = source

    def stop(self) -> None:
        self._state = QMediaPlayer.PlaybackState.StoppedState

    def duration(self) -> int:
        return self._duration

    def position(self) -> int:
        return self._position

    def setPosition(self, position: int) -> None:
        self._position = position
        self.positions.append(position)

    def playbackState(self) -> QMediaPlayer.PlaybackState:
        return self._state

    def play(self) -> None:
        self.play_calls += 1
        self._state = QMediaPlayer.PlaybackState.PlayingState

    def pause(self) -> None:
        self.pause_calls += 1
        self._state = QMediaPlayer.PlaybackState.PausedState


def test_synchronize_seeks_once_when_starting_playback(
    qtbot: QtBot, monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    del qtbot
    engine = BackgroundVideoEngine()
    fake = _FakePlayer()
    monkeypatch.setattr(engine, "player", fake)
    sample = tmp_path / "bg.mp4"
    sample.write_bytes(b"video")
    engine.load(sample)

    engine.synchronize(1_500, True)

    assert fake.positions == [1_500]
    assert fake.play_calls == 1
    assert fake.playbackState() == QMediaPlayer.PlaybackState.PlayingState


def test_synchronize_skips_seek_correction_during_startup_grace(
    qtbot: QtBot, monkeypatch: MonkeyPatch
) -> None:
    del qtbot
    engine = BackgroundVideoEngine()
    fake = _FakePlayer()
    monkeypatch.setattr(engine, "player", fake)
    engine.play(0)
    fake._position = 0

    engine.synchronize(2_500, True)

    assert fake.positions == [0]
    assert fake.play_calls == 1


def test_synchronize_can_correct_after_startup_grace(
    qtbot: QtBot, monkeypatch: MonkeyPatch
) -> None:
    del qtbot
    engine = BackgroundVideoEngine()
    fake = _FakePlayer()
    monkeypatch.setattr(engine, "player", fake)
    engine._startup_grace_ms = 0
    engine._seek_cooldown_ms = 0
    engine.play(0)
    fake._position = 0
    fake.positions.clear()

    engine.synchronize(2_500, True)

    assert fake.positions == [2_500]
