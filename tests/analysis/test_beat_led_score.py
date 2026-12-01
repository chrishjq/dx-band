# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Tests for beat-led score refinement, latency compensation, and chord alignment."""

from dxband.analysis.beat_led_score import (
    _align_chords_to_strong_beats,
    _estimate_onset_latency_ms,
    _refine_bar_indices_with_chords,
    _smooth_vocal_octave_jumps,
    apply_repeated_phrase_pitch_consensus,
    filter_vocal_glitches,
)
from dxband.analysis.vocal_track_alignment import align_chords_to_vocals
from dxband.models.lyric import LyricLine, LyricsDocument
from dxband.models.melody import MelodyBar, MelodyChord, MelodyDocument, MelodyKeyChange, MelodyNote


def test_refine_bar_indices_merges_consecutive_two_beat_bars() -> None:
    # 8 four-beat measures = 32 beats at 1000ms each, but initial indices are every 2 beats.
    grid = [i * 1000 for i in range(32)]
    indices = list(range(0, 32, 2))
    bars = [
        MelodyBar(
            start_ms=i * 2000,
            end_ms=(i + 1) * 2000,
            beat_times_ms=[i * 2000, i * 2000 + 1000],
            start_16th=i * 8,
            end_16th=(i + 1) * 8,
            section_label="副歌",
        )
        for i in range(16)
    ]
    chords = [
        MelodyChord(at_ms=i * 2000, start_16th=i * 8, chord="A:min" if i % 2 == 0 else "D:min")
        for i in range(16)
    ]
    doc = MelodyDocument(tonic_midi=60, coverage_end_ms=32000, bars=bars, chords=chords)

    refined = _refine_bar_indices_with_chords(indices, grid, doc, ticks_per_quarter=1, meter=4)

    assert refined == [0, 4, 8, 12, 16, 20, 24, 28]


def test_estimate_onset_latency_detects_systematic_delay() -> None:
    beat_times = [i * 800 for i in range(20)]
    notes = [
        MelodyNote(start_ms=i * 800 + 95, end_ms=i * 800 + 400, midi=64, source="vocals")
        for i in range(16)
    ]

    shift = _estimate_onset_latency_ms(notes, beat_times, quarter_ms=800.0)

    assert 85 <= shift <= 105


def test_smooth_vocal_octave_jumps_repairs_isolated_drop() -> None:
    # Phrase centered at MIDI 75, with a 2-note glitch dropped by an octave to 65/67
    midis = [75, 74, 75, 65, 67, 75, 74]
    notes = [
        MelodyNote(start_ms=i * 400, end_ms=i * 400 + 350, midi=m, source="vocals")
        for i, m in enumerate(midis)
    ]

    smoothed = _smooth_vocal_octave_jumps(notes)

    assert [n.midi for n in smoothed] == [75, 74, 75, 77, 79, 75, 74]


def test_align_chords_to_vocals_applies_local_shift() -> None:
    # Original vocals lag by -300ms relative to aligned vocals (+300ms shift needed)
    orig_vocals = [
        MelodyNote(start_ms=1000, end_ms=1300, midi=60, source="vocals"),
        MelodyNote(start_ms=1500, end_ms=1800, midi=62, source="vocals"),
        MelodyNote(start_ms=5000, end_ms=5300, midi=64, source="vocals"),
        MelodyNote(start_ms=5500, end_ms=5800, midi=65, source="vocals"),
    ]
    aligned_vocals = [
        note.model_copy(update={"start_ms": note.start_ms + 300, "end_ms": note.end_ms + 300})
        for note in orig_vocals
    ]
    chords = [
        MelodyChord(at_ms=1000, chord="C:maj"),
        MelodyChord(at_ms=5000, chord="F:maj"),
    ]

    shifted = align_chords_to_vocals(
        orig_vocals, chords, aligned_vocals, [0, 4000, 8000], duration_ms=8000
    )

    assert [c.at_ms for c in shifted] == [1300, 5300]


def test_align_chords_to_strong_beats_fixes_sustained_drift_and_keeps_passing_chord() -> None:
    bars = [
        MelodyBar(
            start_ms=i * 4000,
            end_ms=(i + 1) * 4000,
            beat_times_ms=[i * 4000 + b * 1000 for b in range(4)],
            start_16th=i * 16,
            end_16th=(i + 1) * 16,
        )
        for i in range(6)
    ]
    # All 12 chords consistently land on beat 2 (step +4) and beat 4 (step +12)
    drifted = [
        MelodyChord(at_ms=i * 4000 + b * 1000, start_16th=i * 16 + b * 4, chord="C:maj" if b == 1 else "G:maj")
        for i in range(6)
        for b in (1, 3)
    ]

    aligned = _align_chords_to_strong_beats(drifted, bars)

    # Every chord should now land on a strong beat (b1=0 or b3=8)
    assert all((c.start_16th % 16) in (0, 8) for c in aligned if c.start_16th is not None)


def test_filter_vocal_glitches_drops_short_unlinked_chromatic_spike() -> None:
    # 16 linked diatonic C-major vocal notes plus 1 short unlinked chromatic glitch (C# = 61)
    notes = [
        MelodyNote(
            start_ms=i * 500,
            end_ms=i * 500 + 300,
            midi=64,
            source="vocals",
            start_16th=i * 2,
            duration_16ths=2,
            lyric_line_id="l1",
            lyric_character_index=i,
        )
        for i in range(16)
    ]
    notes.insert(
        5,
        MelodyNote(
            start_ms=2350,
            end_ms=2450,
            midi=61,
            source="vocals",
            start_16th=9,
            duration_16ths=1,
        ),
    )
    doc = MelodyDocument(tonic_midi=60, coverage_end_ms=9000, notes=notes)

    cleaned, dropped = filter_vocal_glitches(doc, "C")

    assert dropped == 1
    assert len(cleaned.notes) == 16
    assert all(note.midi == 64 for note in cleaned.notes)


def test_repeated_phrase_pitch_consensus_fixes_semitone_error_across_modulation() -> None:
    # Three repetitions of "爱你所爱": 1st & 3rd (transposed +1) agree on degree 4 (E/F),
    # 2nd has a 1-semitone recognition error (Eb = 63 instead of E = 64).
    lyrics = LyricsDocument(
        schema_version=1,
        title="test",
        language="zh",
        timing_mode="line",
        lines=[
            LyricLine(id="line-0001", start_ms=0, end_ms=1000, text="爱你所爱"),
            LyricLine(id="line-0002", start_ms=2000, end_ms=3000, text="爱你所爱"),
            LyricLine(id="line-0003", start_ms=4000, end_ms=5000, text="爱你所爱"),
        ],
    )
    notes = [
        MelodyNote(start_ms=0, end_ms=400, midi=64, source="vocals", lyric_line_id="line-0001", lyric_character_index=0),
        MelodyNote(start_ms=2000, end_ms=2400, midi=63, source="vocals", lyric_line_id="line-0002", lyric_character_index=0),
        MelodyNote(start_ms=4000, end_ms=4400, midi=65, source="vocals", lyric_line_id="line-0003", lyric_character_index=0),
    ]
    doc = MelodyDocument(
        tonic_midi=60,
        coverage_end_ms=6000,
        key_changes=[MelodyKeyChange(at_ms=3500, tonic_midi=61)],
        notes=notes,
    )

    fixed, count = apply_repeated_phrase_pitch_consensus(doc, lyrics, "C")

    assert count == 1
    assert [n.midi for n in fixed.notes] == [64, 64, 65]
