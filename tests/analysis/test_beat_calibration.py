# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from dxband.analysis.beat_calibration import (
    BeatGridCalibration,
    adjust_existing_beat_grid,
    auto_analyze_beats_from_stems,
    quantize_melody_to_bar_grid,
    rebar_melody_document,
    refine_beats_with_stems_if_needed,
    select_best_downbeat_offset,
)
from dxband.models.melody import MelodyBar, MelodyChord, MelodyDocument, MelodyNote


def _write_pulse_wav(path: Path, *, bpm: float, duration_s: float = 12.0) -> None:
    sr = 22050
    total = int(sr * duration_s)
    audio = np.zeros(total, dtype=np.float32)
    period_s = 60.0 / bpm
    click_len = int(0.03 * sr)
    t = np.arange(click_len, dtype=np.float32) / sr
    click = np.sin(2.0 * np.pi * 180.0 * t) * np.exp(-t * 60.0)
    beat_idx = 0
    while True:
        start = round((0.5 + beat_idx * period_s) * sr)
        if start + click_len >= total:
            break
        amp = 0.95 if beat_idx % 4 == 0 else 0.5
        audio[start : start + click_len] += amp * click
        beat_idx += 1
    pcm = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def test_auto_analyze_beats_from_stems_recovers_60_bpm_pulses(tmp_path: Path) -> None:
    drums_wav = tmp_path / "drums.wav"
    _write_pulse_wav(drums_wav, bpm=60.0, duration_s=12.0)
    calibration = auto_analyze_beats_from_stems(
        [("drums", drums_wav)],
        duration_ms=12_000,
        beats_per_bar=4,
        chord_change_ms=(500, 4500, 8500),
    )
    assert 58 <= calibration.bpm <= 62
    assert calibration.beats_per_bar == 4
    assert len(calibration.beat_times_ms) >= 8
    assert len(calibration.downbeat_times_ms) >= 2


def test_auto_analyze_beats_preserves_quiet_intro_before_drums_enter(
    tmp_path: Path,
) -> None:
    sr = 22050
    duration_s = 15.0
    total = int(sr * duration_s)
    audio = np.zeros(total, dtype=np.float32)
    click_len = int(0.03 * sr)
    t = np.arange(click_len, dtype=np.float32) / sr
    click = np.sin(2.0 * np.pi * 180.0 * t) * np.exp(-t * 60.0)
    for beat_idx in range(14):
        start = round((0.5 + beat_idx * 1.0) * sr)
        if start + click_len >= total:
            break
        # Quiet piano-only intro for first 6s, loud drums afterwards.
        amp = 0.08 if beat_idx < 6 else 0.95
        audio[start : start + click_len] += amp * click
    wav_path = tmp_path / "drums.wav"
    pcm = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

    calibration = auto_analyze_beats_from_stems(
        [("drums", wav_path)],
        duration_ms=15_000,
        beats_per_bar=4,
    )
    assert 58 <= calibration.bpm <= 62
    assert calibration.beat_times_ms[0] <= 2000


def test_auto_analyze_beats_rejects_syncopated_outlier_pulses(tmp_path: Path) -> None:
    sr = 22050
    duration_s = 18.0
    total = int(sr * duration_s)
    audio = np.zeros(total, dtype=np.float32)
    click_len = int(0.03 * sr)
    t = np.arange(click_len, dtype=np.float32) / sr
    click = np.sin(2.0 * np.pi * 180.0 * t) * np.exp(-t * 60.0)
    for beat_idx in range(17):
        # Inject two syncopated anticipations (-180ms) at beats 7 and 8
        offset_s = -0.18 if beat_idx in {7, 8} else 0.0
        start = round((0.5 + beat_idx * 1.0 + offset_s) * sr)
        if start >= 0 and start + click_len < total:
            audio[start : start + click_len] += 0.9 * click
    wav_path = tmp_path / "drums.wav"
    pcm = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

    calibration = auto_analyze_beats_from_stems(
        [("drums", wav_path)],
        duration_ms=18_000,
        beats_per_bar=4,
    )
    intervals = [
        right - left
        for left, right in zip(
            calibration.beat_times_ms, calibration.beat_times_ms[1:], strict=False
        )
    ]
    assert all(950 <= dt <= 1050 for dt in intervals)


def test_subdivision_preserves_macro_beat_downbeats_against_stale_chords() -> None:
    tripled = adjust_existing_beat_grid(
        [1000, 2000, 3000, 4000],
        duration_ms=10_000,
        beats_per_bar=3,
        tempo_ratio=3.0,
        beat_weights=(2.0, 1.0, 2.0, 1.0),
    )
    # Stale chord changes sit on subdivided 3rd eighth-notes (1667, 2667),
    # but beat_weights must keep downbeats locked onto true macro-beats (offset 0).
    offset = select_best_downbeat_offset(
        tripled.beat_times_ms,
        3,
        chord_change_ms=(1667, 2667, 3667),
        beat_weights=tripled.beat_weights,
    )
    assert offset == 0
    assert tripled.downbeat_times_ms == (1000, 2000, 3000, 4000)


def test_refine_beats_with_stems_replaces_broken_grid_and_keeps_accurate_grid(
    tmp_path: Path,
) -> None:
    drums_wav = tmp_path / "drums.wav"
    _write_pulse_wav(drums_wav, bpm=60.0, duration_s=12.0)

    # 1) 90 BPM (3:2 wrong tempo) should be replaced with ~60 BPM
    broken_90 = [500 + i * 667 for i in range(16)]
    refined_90 = refine_beats_with_stems_if_needed(
        broken_90, 12_000, [("drums", drums_wav)], beats_per_bar=4
    )
    assert refined_90 is not None
    assert 58 <= refined_90.bpm <= 62

    # 2) Anti-phase (+500ms) 60 BPM should be replaced
    anti_phase = [1000 + i * 1000 for i in range(11)]
    refined_anti = refine_beats_with_stems_if_needed(
        anti_phase, 12_000, [("drums", drums_wav)], beats_per_bar=4
    )
    assert refined_anti is not None
    assert 58 <= refined_anti.bpm <= 62

    # 3) Accurate on-beat 60 BPM grid should be preserved (returns None)
    accurate = [500 + i * 1000 for i in range(11)]
    assert (
        refine_beats_with_stems_if_needed(
            accurate, 12_000, [("drums", drums_wav)], beats_per_bar=4
        )
        is None
    )


def test_auto_analyze_beats_prefers_true_tempo_on_eighth_note_strumming(
    tmp_path: Path,
) -> None:
    sr = 22050
    duration_s = 16.0
    total = int(sr * duration_s)
    audio = np.zeros(total, dtype=np.float32)
    click_len = int(0.025 * sr)
    t = np.arange(click_len, dtype=np.float32) / sr
    click = np.sin(2.0 * np.pi * 220.0 * t) * np.exp(-t * 80.0)
    beat_period_s = 60.0 / 112.0
    eighth_period_s = beat_period_s / 2.0
    idx = 0
    while True:
        start = round((0.4 + idx * eighth_period_s) * sr)
        if start + click_len >= total:
            break
        amp = 0.9 if idx % 2 == 0 else 0.65
        audio[start : start + click_len] += amp * click
        idx += 1
    wav_path = tmp_path / "guitar.wav"
    pcm = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

    cal = auto_analyze_beats_from_stems(
        [("guitar", wav_path)], duration_ms=16_000, beats_per_bar=4
    )
    assert 110 <= cal.bpm <= 114
    accurate_112 = [round(400 + k * (60_000.0 / 112.0)) for k in range(28)]
    assert (
        refine_beats_with_stems_if_needed(
            accurate_112, 16_000, [("guitar", wav_path)], beats_per_bar=4
        )
        is None
    )


def test_select_best_downbeat_offset_prefers_chord_and_accent_alignment() -> None:
    beats = [500 + i * 1000 for i in range(12)]
    # Chord changes land on beat index 2, 6, 10 -> offset 2
    offset = select_best_downbeat_offset(
        beats,
        4,
        chord_change_ms=(2500, 6500, 10500),
    )
    assert offset == 2


def test_adjust_existing_beat_grid_half_and_double_speed() -> None:
    halved = adjust_existing_beat_grid(
        [1000, 1500, 2000, 2500, 3000],
        duration_ms=10_000,
        beats_per_bar=4,
        tempo_ratio=0.5,
    )
    assert halved.bpm == 60
    assert halved.beat_times_ms == (1000, 2000, 3000)

    doubled = adjust_existing_beat_grid(
        [1000, 2000, 3000],
        duration_ms=10_000,
        beats_per_bar=4,
        tempo_ratio=2.0,
    )
    assert doubled.bpm == 120
    assert doubled.beat_times_ms == (1000, 1500, 2000, 2500, 3000)

    tripled = adjust_existing_beat_grid(
        [1000, 2000, 3000],
        duration_ms=10_000,
        beats_per_bar=6,
        tempo_ratio=3.0,
    )
    assert tripled.bpm == 180
    assert tripled.beat_times_ms == (1000, 1333, 1667, 2000, 2333, 2667, 3000)
    div3 = adjust_existing_beat_grid(
        tripled.beat_times_ms,
        duration_ms=10_000,
        beats_per_bar=4,
        tempo_ratio=1.0 / 3.0,
    )
    assert div3.bpm == 60
    assert div3.beat_times_ms == (1000, 2000, 3000)

    sextupled = adjust_existing_beat_grid(
        [1000, 2000, 3000],
        duration_ms=10_000,
        beats_per_bar=6,
        tempo_ratio=6.0,
    )
    assert 359 <= sextupled.bpm <= 360
    assert len(sextupled.beat_times_ms) == 13
    div6 = adjust_existing_beat_grid(
        sextupled.beat_times_ms,
        duration_ms=10_000,
        beats_per_bar=4,
        tempo_ratio=1.0 / 6.0,
    )
    assert div6.bpm == 60
    assert div6.beat_times_ms == (1000, 2000, 3000)


def test_rebar_melody_document_rebuilds_contiguous_bars_and_requantizes_16ths() -> None:
    melody = MelodyDocument(
        tonic_midi=62,
        coverage_end_ms=9000,
        notes=[
            MelodyNote(
                start_ms=1000,
                end_ms=1500,
                midi=64,
                source="vocals",
                start_16th=0,
                duration_16ths=4,
            ),
            MelodyNote(
                start_ms=1500,
                end_ms=2000,
                midi=66,
                source="vocals",
                start_16th=4,
                duration_16ths=4,
            ),
        ],
        chords=[MelodyChord(at_ms=1000, chord="D", start_16th=0)],
        bars=[
            MelodyBar(
                start_ms=1000,
                end_ms=3000,
                beat_times_ms=[1000, 1667, 2333],
                start_16th=0,
                end_16th=12,
            )
        ],
    )
    cal = BeatGridCalibration(
        bpm=60,
        beats_per_bar=4,
        beat_times_ms=(1000, 2000, 3000, 4000, 5000, 6000, 7000, 8000),
        downbeat_times_ms=(1000, 5000),
    )
    rebarred = rebar_melody_document(melody, cal, duration_ms=9000)
    assert rebarred is not None
    assert len(rebarred.bars) == 2
    assert rebarred.bars[0].beat_times_ms == [1000, 2000, 3000, 4000]
    assert rebarred.bars[1].beat_times_ms == [5000, 6000, 7000, 8000]
    assert rebarred.bars[0].start_16th == 0
    assert rebarred.bars[0].end_16th == 16
    assert rebarred.bars[1].start_16th == 16
    assert rebarred.bars[1].end_16th == 32
    assert all(
        note.start_16th is not None and note.duration_16ths is not None
        for note in rebarred.notes
    )
    assert rebarred.notes[0].start_16th == 0
    assert rebarred.notes[0].duration_16ths == 2
    assert rebarred.notes[1].start_16th == 2
    assert rebarred.notes[1].duration_16ths == 2
    assert all(chord.start_16th is not None for chord in rebarred.chords)
    assert rebarred.chords[0].start_16th == 0


def test_quantize_melody_to_bar_grid_repairs_cleared_score_steps() -> None:
    melody = MelodyDocument(
        tonic_midi=60,
        coverage_end_ms=4000,
        notes=[
            MelodyNote(start_ms=1000, end_ms=1250, midi=60, source="vocals"),
            MelodyNote(start_ms=1250, end_ms=1500, midi=62, source="vocals"),
            MelodyNote(start_ms=1500, end_ms=2000, midi=64, source="vocals"),
        ],
        chords=[MelodyChord(at_ms=1000, chord="C")],
        bars=[
            MelodyBar(
                start_ms=1000,
                end_ms=3000,
                beat_times_ms=[1000, 1500, 2000, 2500],
            )
        ],
    )
    quantized = quantize_melody_to_bar_grid(melody, duration_ms=4000)
    assert quantized.bars[0].start_16th == 0
    assert quantized.bars[0].end_16th == 16
    assert [note.start_16th for note in quantized.notes] == [0, 2, 4]
    assert [note.duration_16ths for note in quantized.notes] == [2, 2, 4]
    assert quantized.chords[0].start_16th == 0
