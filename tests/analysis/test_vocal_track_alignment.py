# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from __future__ import annotations

from dxband.analysis.vocal_track_alignment import (
    align_chords_to_vocals,
    align_vocals_to_asr,
    repair_vocal_drift_with_envelope,
)
from dxband.models.melody import MelodyChord, MelodyNote


def test_align_vocals_to_asr_ignores_silent_asr_tokens() -> None:
    # 5 seconds at 20ms hop = 250 frames. Vocal energy is only present in [2000ms, 3200ms).
    hop_ms = 20
    envelope = [0.0001] * 250
    for idx in range(2000 // hop_ms, 3200 // hop_ms):
        envelope[idx] = 0.08

    notes = [
        MelodyNote(start_ms=2100, end_ms=2350, midi=64, source="vocals"),
        MelodyNote(start_ms=2500, end_ms=2750, midi=66, source="vocals"),
    ]
    # Drifted ASR token at 1500ms sits in silence -> must be ignored so notes stay at 2100/2500ms.
    tokens = [
        {"token": "没", "start_s": 1.50},
        {"token": "人", "start_s": 2.48},
    ]

    aligned, matched = align_vocals_to_asr(
        notes, tokens, vocal_envelope=envelope, hop_ms=hop_ms
    )

    assert matched == 1
    assert aligned[0].start_ms == 2080
    assert aligned[1].start_ms == 2480


def test_repair_vocal_drift_with_envelope_fixes_early_phrase_and_preserves_aligned() -> None:
    hop_ms = 20
    duration_ms = 10_000
    envelope = [0.0001] * (duration_ms // hop_ms)
    # Phrase 1 sung at 1000..2000ms (aligned)
    for idx in range(1000 // hop_ms, 2000 // hop_ms):
        envelope[idx] = 0.08
    # Phrase 2 actually sung at 6000..7000ms, but notes drifted 1000ms early to 5000..6000ms
    for idx in range(6000 // hop_ms, 7000 // hop_ms):
        envelope[idx] = 0.08

    notes = [
        MelodyNote(start_ms=1000, end_ms=1250, midi=60, source="vocals"),
        MelodyNote(start_ms=1250, end_ms=1500, midi=62, source="vocals"),
        MelodyNote(start_ms=1500, end_ms=1750, midi=64, source="vocals"),
        MelodyNote(start_ms=1750, end_ms=2000, midi=65, source="vocals"),
        # Drifted phrase 2 (1000ms early)
        MelodyNote(start_ms=5000, end_ms=5250, midi=67, source="vocals"),
        MelodyNote(start_ms=5250, end_ms=5500, midi=69, source="vocals"),
        MelodyNote(start_ms=5500, end_ms=5750, midi=71, source="vocals"),
        MelodyNote(start_ms=5750, end_ms=6000, midi=72, source="vocals"),
    ]

    repaired = repair_vocal_drift_with_envelope(notes, envelope, hop_ms, duration_ms)

    assert [n.start_ms for n in repaired[:4]] == [1000, 1250, 1500, 1750]
    assert [n.start_ms for n in repaired[4:]] == [6000, 6250, 6500, 6750]


def test_align_chords_to_vocals_rejects_large_multi_beat_shift() -> None:
    orig_vocals = [
        MelodyNote(start_ms=2000, end_ms=2300, midi=60, source="vocals"),
        MelodyNote(start_ms=2500, end_ms=2800, midi=62, source="vocals"),
    ]
    # 700ms shift exceeds the 450ms safety cap and must not drag chords
    drifted_vocals = [
        note.model_copy(update={"start_ms": note.start_ms - 700, "end_ms": note.end_ms - 700})
        for note in orig_vocals
    ]
    chords = [MelodyChord(at_ms=2000, chord="C:maj")]

    shifted = align_chords_to_vocals(
        orig_vocals, chords, drifted_vocals, [0, 4000], duration_ms=4000
    )

    assert [c.at_ms for c in shifted] == [2000]
