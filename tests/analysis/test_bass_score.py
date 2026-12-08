# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

import numpy as np

from dxband.analysis.bass_score import analyze_bass_stem, assign_bass_fingering
from dxband.analysis.rhythm_grid import build_sixteenth_grid
from dxband.models.chord import ChordSegment, ChordTimeline
from dxband.models.song import MusicalConfig


def _midi_to_hz(midi: int) -> float:
    return float(440.0 * (2.0 ** ((midi - 69) / 12.0)))


def _synth_bass_note(sr: int, midi: int, duration_ms: int) -> np.ndarray:
    n = int(sr * duration_ms / 1000.0)
    t = np.arange(n, dtype=np.float32) / sr
    f0 = _midi_to_hz(midi)
    wave = (
        0.65 * np.sin(2.0 * np.pi * f0 * t)
        + 0.25 * np.sin(2.0 * np.pi * 2.0 * f0 * t)
        + 0.10 * np.sin(2.0 * np.pi * 3.0 * f0 * t)
    )
    fade_in = min(n // 10, int(0.01 * sr))
    fade_out = min(n // 5, int(0.03 * sr))
    env = np.ones(n, dtype=np.float32)
    if fade_in > 0:
        env[:fade_in] = np.linspace(0.0, 1.0, fade_in, dtype=np.float32)
    if fade_out > 0:
        env[-fade_out:] = np.linspace(1.0, 0.0, fade_out, dtype=np.float32)
    return (0.8 * wave * env).astype(np.float32)


def test_assign_bass_fingering_prefers_open_strings_and_smooth_positions() -> None:
    # E1 (28), A1 (33), D2 (38), G2 (43) should map to open strings 4, 3, 2, 1.
    assert assign_bass_fingering([28, 33, 38, 43]) == [(4, 0), (3, 0), (2, 0), (1, 0)]
    # C2 (36) -> string 3 fret 3, G2 (43) -> string 1 fret 0 or string 2 fret 5 (close position).
    fingering = assign_bass_fingering([36, 38, 40, 41])
    assert all(1 <= s <= 4 and 0 <= f <= 20 for s, f in fingering)


def test_analyze_bass_stem_transcribes_pitches_and_aligns_to_grid() -> None:
    sr = 44_100
    duration_ms = 4_000
    musical = MusicalConfig(
        original_key="C",
        bpm=120,
        beat_times_ms=[0, 500, 1000, 1500, 2000, 2500, 3000, 3500],
        downbeat_times_ms=[0, 2000],
        beats_per_bar=4,
    )
    slots = build_sixteenth_grid(duration_ms, musical)
    # 4 notes, one per second: E1(28), A1(33), D2(38), G2(43)
    notes_spec = [(0, 1000, 28), (1000, 2000, 33), (2000, 3000, 38), (3000, 4000, 43)]
    buf = np.zeros(int(sr * duration_ms / 1000.0), dtype=np.float32)
    for start_ms, end_ms, midi in notes_spec:
        seg = _synth_bass_note(sr, midi, end_ms - start_ms)
        i0 = int(sr * start_ms / 1000.0)
        buf[i0 : i0 + seg.size] = seg

    chords = ChordTimeline(
        segments=[
            ChordSegment(start_ms=0, end_ms=1000, chord="E:min"),
            ChordSegment(start_ms=1000, end_ms=2000, chord="A:min"),
            ChordSegment(start_ms=2000, end_ms=3000, chord="D:min"),
            ChordSegment(start_ms=3000, end_ms=4000, chord="G:maj"),
        ]
    )
    doc = analyze_bass_stem(buf, slots, sample_rate=sr, chords=chords)

    assert len(doc.notes) >= 4
    detected_midis = {note.midi for note in doc.notes}
    assert {28, 33, 38, 43}.issubset(detected_midis)
    for note in doc.notes:
        assert note.start_16th is not None
        assert note.duration_16ths is not None
        assert 1 <= note.string <= 4
        assert 0 <= note.fret <= 20


def test_analyze_bass_stem_returns_empty_on_silent_audio() -> None:
    musical = MusicalConfig(
        original_key="C",
        bpm=120,
        beat_times_ms=[0, 500, 1000, 1500],
        downbeat_times_ms=[0],
        beats_per_bar=4,
    )
    slots = build_sixteenth_grid(2_000, musical)
    silent = np.zeros(44_100 * 2, dtype=np.float32)
    doc = analyze_bass_stem(silent, slots, sample_rate=44_100)
    assert doc.notes == []
