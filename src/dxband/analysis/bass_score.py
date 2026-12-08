# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Transcribe an isolated bass stem onto a 4-string bass TAB aligned to the beat grid."""

from __future__ import annotations

import math
from bisect import bisect_right
from pathlib import Path

import librosa
import numpy as np
from numpy.typing import NDArray
from scipy.signal import resample_poly

from dxband.analysis.rhythm_grid import SixteenthSlot, load_mono_audio
from dxband.models.bass import BassNote, BassScoreDocument
from dxband.models.chord import ChordTimeline

# Standard 4-string bass tuning (high to low string numbers 1..4): G2, D2, A1, E1.
BASS_STRINGS: tuple[tuple[int, int], ...] = (
    (1, 43),
    (2, 38),
    (3, 33),
    (4, 28),
)
MAX_BASS_FRET = 20

_PITCH_CLASS_MAP: dict[str, int] = {
    "C": 0,
    "B#": 0,
    "C#": 1,
    "Db": 1,
    "D": 2,
    "D#": 3,
    "Eb": 3,
    "E": 4,
    "Fb": 4,
    "F": 5,
    "E#": 5,
    "F#": 6,
    "Gb": 6,
    "G": 7,
    "G#": 8,
    "Ab": 8,
    "A": 9,
    "A#": 10,
    "Bb": 10,
    "B": 11,
    "Cb": 11,
}


def _fold_bass_midi(midi: int) -> int:
    while midi < 28:
        midi += 12
    while midi > 63:
        midi -= 12
    return midi


def _candidates_for_midi(midi: int) -> list[tuple[int, int]]:
    folded = _fold_bass_midi(midi)
    options: list[tuple[int, int]] = []
    for string_no, open_midi in BASS_STRINGS:
        fret = folded - open_midi
        if 0 <= fret <= MAX_BASS_FRET:
            options.append((string_no, fret))
    if not options:
        # Defensive fallback even though [28, 63] always has at least one match.
        return [(4, max(0, min(MAX_BASS_FRET, folded - 28)))]
    return options


def assign_bass_fingering(midis: list[int]) -> list[tuple[int, int]]:
    """Assign smooth 4-string bass (string, fret) fingerings using Viterbi DP."""
    if not midis:
        return []
    candidates = [_candidates_for_midi(midi) for midi in midis]

    def fret_cost(fret: int) -> float:
        if fret == 0:
            return -0.8
        extra = 3.0 * max(0, fret - 12)
        return fret * 0.6 + extra

    prev_costs = [fret_cost(fret) for _, fret in candidates[0]]
    backpointers: list[list[int]] = []

    for step in range(1, len(candidates)):
        current_opts = candidates[step]
        prev_opts = candidates[step - 1]
        cur_costs: list[float] = []
        cur_bp: list[int] = []
        for cur_string, cur_fret in current_opts:
            base = fret_cost(cur_fret)
            best_cost = math.inf
            best_prev = 0
            for prev_idx, (prev_string, prev_fret) in enumerate(prev_opts):
                fret_jump = abs(cur_fret - prev_fret)
                if cur_fret == 0 or prev_fret == 0:
                    fret_jump_cost = 0.2 * fret_jump
                else:
                    fret_jump_cost = float(fret_jump)
                string_cost = 0.4 * abs(cur_string - prev_string)
                total = prev_costs[prev_idx] + base + fret_jump_cost + string_cost
                if total < best_cost:
                    best_cost = total
                    best_prev = prev_idx
            cur_costs.append(best_cost)
            cur_bp.append(best_prev)
        prev_costs = cur_costs
        backpointers.append(cur_bp)

    best_last = int(min(range(len(prev_costs)), key=lambda idx: prev_costs[idx]))
    result: list[tuple[int, int]] = [candidates[-1][best_last]]
    idx = best_last
    for step in range(len(backpointers) - 1, -1, -1):
        idx = backpointers[step][idx]
        result.append(candidates[step][idx])
    result.reverse()
    return result


def _chord_root_pc_at(chords: ChordTimeline | None, at_ms: int) -> int | None:
    if chords is None or not chords.segments:
        return None
    starts = [segment.start_ms for segment in chords.segments]
    pos = bisect_right(starts, at_ms) - 1
    if pos < 0:
        return None
    segment = chords.segments[pos]
    if at_ms >= segment.end_ms or segment.chord == "N":
        return None
    root = segment.chord.split(":", 1)[0].split("/", 1)[0].strip()
    return _PITCH_CLASS_MAP.get(root)


def _correct_octave(midi: int, chord_root_pc: int | None) -> int:
    while midi > 55:
        midi -= 12
    if chord_root_pc is not None and midi >= 48 and (midi - 12) % 12 == chord_root_pc:
        midi -= 12
    return _fold_bass_midi(midi)


def analyze_bass_stem(
    audio_or_path: Path | NDArray[np.float32],
    slots: list[SixteenthSlot],
    *,
    sample_rate: int = 44_100,
    chords: ChordTimeline | None = None,
) -> BassScoreDocument:
    """Transcribe an isolated bass stem onto sixteenth-note slots with 4-string TAB."""
    if not slots:
        return BassScoreDocument()
    target_sr = 11_025
    if isinstance(audio_or_path, Path):
        mono, sr = load_mono_audio(audio_or_path, target_sr=target_sr)
    else:
        raw = np.asarray(audio_or_path, dtype=np.float32).reshape(-1)
        if raw.size == 0:
            return BassScoreDocument()
        if sample_rate != target_sr:
            divisor = math.gcd(sample_rate, target_sr)
            mono = np.asarray(
                resample_poly(raw, target_sr // divisor, sample_rate // divisor),
                dtype=np.float32,
            )
            sr = target_sr
        else:
            mono = raw
            sr = sample_rate

    if mono.size == 0 or float(np.max(np.abs(mono))) < 1e-4:
        return BassScoreDocument()

    frame_length = 2048
    if mono.size < frame_length:
        mono = np.pad(mono, (0, frame_length - mono.size))
    hop_length = 256 if mono.size <= sr * 45 else 512

    f0, voiced_flag, _ = librosa.pyin(
        mono,
        fmin=float(librosa.note_to_hz("E1")),
        fmax=float(librosa.note_to_hz("G4")),
        sr=sr,
        frame_length=frame_length,
        hop_length=hop_length,
    )
    rms = librosa.feature.rms(y=mono, frame_length=frame_length, hop_length=hop_length)[0]
    onset_env = librosa.onset.onset_strength(y=mono, sr=sr, hop_length=hop_length)
    frame_times_ms = librosa.frames_to_time(
        np.arange(len(f0)), sr=sr, hop_length=hop_length
    ) * 1000.0

    rms_gate = max(1e-3, 0.12 * float(np.percentile(rms, 90)))
    med_onset = float(np.median(onset_env))
    mad_onset = float(np.median(np.abs(onset_env - med_onset)))
    onset_gate = max(
        med_onset + 2.5 * mad_onset,
        0.35 * float(np.percentile(onset_env, 95)),
    )

    slot_midis: list[int | None] = []
    slot_reattack: list[bool] = []
    n_frames = len(f0)

    for slot in slots:
        lo = int(np.searchsorted(frame_times_ms, slot.start_ms, side="left"))
        hi = int(np.searchsorted(frame_times_ms, slot.end_ms, side="left"))
        if hi <= lo:
            nearest = min(max(0, lo), n_frames - 1)
            hi = nearest + 1
            lo = nearest
        mean_rms = float(np.mean(rms[lo:hi]))
        if mean_rms < rms_gate:
            slot_midis.append(None)
            slot_reattack.append(False)
            continue

        voiced_vals = [
            float(f0[idx])
            for idx in range(lo, hi)
            if bool(voiced_flag[idx]) and np.isfinite(f0[idx]) and f0[idx] > 0.0
        ]
        if not voiced_vals:
            slot_midis.append(None)
            slot_reattack.append(False)
            continue

        midi = round(float(librosa.hz_to_midi(float(np.median(voiced_vals)))))
        midi = _correct_octave(midi, _chord_root_pc_at(chords, slot.start_ms))
        slot_midis.append(midi)

        b_lo = max(0, lo - 1)
        b_hi = min(len(onset_env), lo + 2)
        slot_reattack.append(float(np.max(onset_env[b_lo:b_hi])) > onset_gate)

    grouped: list[tuple[int, int, int, int, int]] = []
    for idx, slot_midi in enumerate(slot_midis):
        if slot_midi is None:
            continue
        slot = slots[idx]
        if (
            grouped
            and grouped[-1][4] == slot_midi
            and not slot_reattack[idx]
            and grouped[-1][2] + grouped[-1][3] == slot.step_16th
        ):
            s_ms, _, s_16, dur_16, m = grouped[-1]
            grouped[-1] = (s_ms, slot.end_ms, s_16, dur_16 + 1, m)
        else:
            grouped.append((slot.start_ms, slot.end_ms, slot.step_16th, 1, slot_midi))

    if not grouped:
        return BassScoreDocument()

    fingerings = assign_bass_fingering([item[4] for item in grouped])
    notes = [
        BassNote(
            start_ms=start_ms,
            end_ms=end_ms,
            midi=midi,
            string=string_no,
            fret=fret,
            start_16th=start_16th,
            duration_16ths=duration_16ths,
        )
        for (start_ms, end_ms, start_16th, duration_16ths, midi), (string_no, fret) in zip(
            grouped, fingerings, strict=True
        )
    ]
    return BassScoreDocument(notes=notes)
