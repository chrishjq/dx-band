# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from pytestqt.qtbot import QtBot

from dxband.analysis.beat_calibration import BeatGridCalibration
from dxband.creation.package_validator import SongPackageValidator
from dxband.models.melody import MelodyBar, MelodyDocument, MelodyNote
from dxband.ui.dialogs.song_edit_dialog import SongEditDialog, SongEditResult
from dxband.ui.widgets.beat_calibration_widget import BeatCalibrationWidget


class _FakeTransport:
    def __init__(self) -> None:
        self.position = 1200
        self.paused = False
        self.guide_calls: list[tuple[bool, str | None, int | None, int | None]] = []

    def pause(self) -> None:
        self.paused = True
        return

    def position_ms(self) -> int:
        return self.position

    def duration_ms(self) -> int:
        return 10_000

    def set_track_muted(self, _track: object, _muted: bool) -> None:
        return

    def set_guide_beats(
        self,
        enabled: bool,
        *,
        mode: str | None = None,
        bpm: int | None = None,
        beats_per_bar: int | None = None,
        **_kwargs: object,
    ) -> None:
        self.guide_calls.append((enabled, mode, bpm, beats_per_bar))


def test_beat_calibration_widget_simple_controls_and_preview(qtbot: QtBot) -> None:
    widget = BeatCalibrationWidget(
        bpm=120,
        beat_times_ms=[1000 + i * 500 for i in range(9)],
        downbeat_times_ms=[1000, 3000, 5000],
        beats_per_bar=4,
        duration_ms=10_000,
    )
    qtbot.addWidget(widget)

    previews: list[tuple[bool, int, int]] = []
    auto_requests: list[int] = []
    widget.preview_metronome_changed.connect(
        lambda enabled, cal: previews.append((enabled, cal.bpm, cal.beats_per_bar))
    )
    widget.auto_analyze_requested.connect(auto_requests.append)

    widget.preview_metronome_button.click()
    assert previews[-1] == (True, 120, 4)

    # Half speed -> 60 BPM
    widget.half_speed_button.click()
    assert widget.has_unapplied_changes
    assert widget.calibration.bpm == 60
    assert previews[-1] == (True, 60, 4)

    # ×3 -> 180 BPM (6/8 or 3/4), then ÷3 -> 60 BPM
    idx_6 = widget.meter_combo.findData(6)
    widget.meter_combo.setCurrentIndex(idx_6)
    widget.mul3_button.click()
    assert widget.calibration.bpm == 180
    assert widget.calibration.beats_per_bar == 6
    widget.div3_button.click()
    assert widget.calibration.bpm == 60

    # ×6 -> 360 BPM, then ÷6 -> 60 BPM
    widget.mul6_button.click()
    assert 359 <= widget.calibration.bpm <= 360
    widget.div6_button.click()
    assert widget.calibration.bpm == 60

    # Double speed -> 120 BPM
    widget.double_speed_button.click()
    assert widget.calibration.bpm == 120

    # Change meter to 3/4
    idx_3 = widget.meter_combo.findData(3)
    widget.meter_combo.setCurrentIndex(idx_3)
    assert widget.calibration.beats_per_bar == 3
    assert previews[-1] == (True, 120, 3)

    # Auto analyze button requests analysis for currently selected meter (3)
    assert not hasattr(widget, "apply_button")
    widget.auto_analyze_button.click()
    assert auto_requests == [3]
    assert not widget.reset_button.isEnabled()

    widget.apply_auto_analysis_result(
        BeatGridCalibration(
            bpm=60,
            beats_per_bar=3,
            beat_times_ms=(1000, 2000, 3000, 4000, 5000, 6000),
            downbeat_times_ms=(1000, 4000),
        )
    )
    assert widget.reset_button.isEnabled()
    assert widget.calibration.bpm == 60


def test_song_edit_dialog_auto_analyzes_applies_and_saves(
    qtbot: QtBot, package_factory: Callable[[], Path]
) -> None:
    package = SongPackageValidator().validate(package_factory(), verify_media=False)
    melody = MelodyDocument(
        tonic_midi=60,
        coverage_end_ms=9000,
        notes=[MelodyNote(start_ms=1000, end_ms=1500, midi=60, source="vocals")],
        bars=[MelodyBar(start_ms=1000, end_ms=3000, beat_times_ms=[1000, 1667, 2333])],
    )
    package = replace(package, melody=melody)
    player = _FakeTransport()
    dialog = SongEditDialog(package, player, "degree")  # type: ignore[arg-type]
    qtbot.addWidget(dialog)

    auto_requests: list[int] = []
    reanalysis_requests: list[object] = []
    saved_results: list[SongEditResult] = []
    dialog.beat_auto_analyze_requested.connect(auto_requests.append)
    dialog.beat_calibration_reanalysis_requested.connect(reanalysis_requests.append)
    dialog.saved.connect(saved_results.append)

    dialog.beat_calibrator.auto_analyze_button.click()
    assert auto_requests == [4]
    assert not dialog.save_button.isEnabled()

    dialog.apply_beat_auto_analysis(
        BeatGridCalibration(
            bpm=60,
            beats_per_bar=4,
            beat_times_ms=(1000, 2000, 3000, 4000, 5000, 6000, 7000, 8000),
            downbeat_times_ms=(1000, 5000),
        )
    )
    assert dialog.save_button.isEnabled()

    dialog.save_button.click()
    assert player.paused
    assert len(reanalysis_requests) == 1
    assert saved_results == []
    assert not dialog.save_button.isEnabled()

    dialog.apply_rhythm_reanalysis(None, None)
    assert dialog.save_button.isEnabled()
    assert dialog._reanalyzed_melody is not None
    assert dialog._reanalyzed_melody.bars[0].beat_times_ms == [1000, 2000, 3000, 4000]
    assert len(saved_results) == 1
    result = saved_results[0]
    assert result.lyrics.bpm == 60
    assert result.lyrics.beats_per_bar == 4
    assert result.melody is not None
    assert result.melody.bars[0].beat_times_ms == [1000, 2000, 3000, 4000]


def test_library_controller_drains_beat_calibration_events_with_mismatched_load_generation(
    qtbot: QtBot, package_factory: Callable[[], Path]
) -> None:
    from unittest.mock import MagicMock

    from dxband.ui.controllers.library_controller import LibraryController

    package = SongPackageValidator().validate(package_factory(), verify_media=False)
    player = _FakeTransport()
    dialog = SongEditDialog(package, player, "degree")  # type: ignore[arg-type]
    qtbot.addWidget(dialog)

    page = MagicMock()
    service = MagicMock()
    settings = MagicMock()
    controller = LibraryController(page=page, service=service, settings_service=settings)
    controller._timer.stop()
    controller._edit_dialog = dialog
    controller._load_generation = 0
    controller._edit_generation = 3

    dialog._request_beat_auto_analysis(4)
    assert not dialog.save_button.isEnabled()

    cal = BeatGridCalibration(
        bpm=60,
        beats_per_bar=4,
        beat_times_ms=(1000, 2000, 3000, 4000),
        downbeat_times_ms=(1000,),
    )
    controller._messages.put(("beat_auto_analyzed", (3, cal)))
    controller._drain_messages()
    assert dialog.save_button.isEnabled()
    assert dialog.beat_calibrator.calibration == cal

    dialog.save_button.click()
    assert not dialog.save_button.isEnabled()
    controller._messages.put(("rhythm_reanalyzed", (3, (None, None))))
    controller._drain_messages()
    assert dialog.save_button.isEnabled()
