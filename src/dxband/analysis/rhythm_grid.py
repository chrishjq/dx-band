# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Shared sixteenth-note beat grid and mono audio loading helpers."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from scipy.signal import resample_poly

from dxband.audio.audio_decoder import AudioDecoder
from dxband.lyrics.musician_bar_rows import complete_beat_grid
from dxband.models.melody import MelodyDocument
from dxband.models.song import MusicalConfig


@dataclass(frozen=True, slots=True)
class SixteenthSlot:
    start_ms: int
    end_ms: int
    step_16th: int
    beat_in_bar: int
    slot_in_beat: int


def load_mono_audio(path: Path, target_sr: int | None = None) -> tuple[NDArray[np.float32], int]:
    """Decode an audio file with PyAV and optionally resample to target_sr."""
    pcm = AudioDecoder().decode(path)
    mono = np.asarray(pcm.mean(axis=1), dtype=np.float32)
    source_sr = 44_100
    if target_sr is None or target_sr == source_sr:
        return mono, source_sr
    divisor = math.gcd(source_sr, target_sr)
    up = target_sr // divisor
    down = source_sr // divisor
    resampled = resample_poly(mono, up, down)
    return np.asarray(resampled, dtype=np.float32), target_sr


def _append_beat_slots(
    slots: list[SixteenthSlot],
    beat_start_ms: int,
    beat_end_ms: int,
    base_step: int,
    beat_in_bar: int,
    duration_ms: int,
) -> None:
    clamped_start = max(0, min(beat_start_ms, duration_ms - 1))
    clamped_end = min(duration_ms, max(clamped_start + 1, beat_end_ms))
    span = clamped_end - clamped_start
    for sub in range(4):
        slot_start = clamped_start + round(span * sub / 4)
        slot_end = clamped_start + round(span * (sub + 1) / 4)
        if slot_start >= duration_ms:
            break
        slot_end = min(duration_ms, max(slot_start + 1, slot_end))
        slots.append(
            SixteenthSlot(
                start_ms=slot_start,
                end_ms=slot_end,
                step_16th=base_step + sub,
                beat_in_bar=beat_in_bar,
                slot_in_beat=sub,
            )
        )


def build_sixteenth_grid(
    duration_ms: int,
    musical: MusicalConfig,
    melody: MelodyDocument | None = None,
) -> list[SixteenthSlot]:
    """Build sixteenth-note slots aligned to melody bars or the song beat grid."""
    if duration_ms <= 0:
        return []
    slots: list[SixteenthSlot] = []
    if melody is not None and melody.bars:
        for bar in melody.bars:
            if bar.start_ms >= duration_ms:
                break
            beats = bar.beat_times_ms
            for beat_index, beat_start in enumerate(beats):
                if beat_start >= duration_ms:
                    break
                beat_end = beats[beat_index + 1] if beat_index + 1 < len(beats) else bar.end_ms
                base_step = (
                    bar.start_16th + (bar.leading_rest_beats + beat_index) * 4
                    if bar.start_16th is not None
                    else len(slots)
                )
                _append_beat_slots(
                    slots,
                    beat_start,
                    beat_end,
                    base_step,
                    beat_index,
                    duration_ms,
                )
        return slots

    beat_times, downbeat_times = complete_beat_grid(
        tuple(musical.beat_times_ms),
        tuple(musical.downbeat_times_ms),
        musical.beats_per_bar,
        duration_ms,
    )
    if not beat_times:
        beat_ms = max(150, round(60_000 / max(20, musical.bpm)))
        beat_times = tuple(range(0, duration_ms, beat_ms))
    downbeat_set = set(downbeat_times)
    beats_per_bar = musical.beats_per_bar or 4
    beat_in_bar = 0
    for index, beat_start in enumerate(beat_times):
        if beat_start >= duration_ms:
            break
        if beat_start in downbeat_set:
            beat_in_bar = 0
        next_beat = beat_times[index + 1] if index + 1 < len(beat_times) else duration_ms
        _append_beat_slots(
            slots,
            beat_start,
            next_beat,
            index * 4,
            beat_in_bar,
            duration_ms,
        )
        beat_in_bar = (beat_in_bar + 1) % beats_per_bar
    return slots
