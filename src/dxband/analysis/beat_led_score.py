# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Build the score on Beat This! bars while retaining SheetSage2 pitches and chords.

The two models answer different questions: Beat This! supplies the pulse and
bar phase; SheetSage2 supplies note and chord events.  A missing downbeat is
inferred from the surrounding pulse, never turned into a short bar by itself.
"""

from __future__ import annotations

import json
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from statistics import median

from dxband.analysis.beat_this_reconciliation import BeatThisResult
from dxband.analysis.sheetsage2_package import (
    SheetSage2Analysis,
    melody_rhythm_summary,
    read_sheetsage2_chords,
)
from dxband.analysis.sheetsage2_score import build_sheetsage2_melody
from dxband.analysis.vocal_track_alignment import (
    align_chord_timeline_to_vocals,
    align_chords_to_vocals,
    align_other_to_vocals,
    align_vocals_to_asr,
    compute_vocal_rms_envelope,
    notes_from_events,
    repair_vocal_drift_with_envelope,
)
from dxband.models.lyric import LyricsDocument
from dxband.models.melody import MelodyBar, MelodyChord, MelodyDocument, MelodyKeyChange, MelodyNote

_MAJOR_DIATONIC = frozenset({0, 2, 4, 5, 7, 9, 11})
_MINOR_DIATONIC = frozenset({0, 2, 3, 5, 7, 8, 10, 11})  # includes harmonic leading tone


def _pulse_grid(raw: tuple[int, ...], period: float) -> list[int]:
    grid = [raw[0]]
    for arrival in raw[1:]:
        gap = arrival - grid[-1]
        if gap < period * .45:
            continue
        steps = max(1, round(gap / period))
        previous = grid[-1]
        grid.extend(round(previous + gap * step / steps) for step in range(1, steps))
        grid.append(arrival)
    return grid


def _nearest_distance(values: tuple[int, ...], value: int) -> int:
    index = bisect_right(values, value)
    return min(abs(values[min(index, len(values) - 1)] - value),
               abs(values[max(0, index - 1)] - value))


def _bar_starts(
    grid: list[int], rhythm: BeatThisResult, sheet_starts: tuple[int, ...],
    ticks_per_bar: int, period: float, first_note_ms: int,
    chord_times_ms: tuple[int, ...] = (),
) -> list[int]:
    # Select the downbeat phase globally using Beat This! downbeats,
    # SheetSage2 downbeats, and harmonic-change alignment on strong beats.
    phases: list[tuple[float, int]] = []
    half_bar = ticks_per_bar // 2
    eligible_phases = [phase for phase in range(min(ticks_per_bar, len(grid)))
                       if grid[phase] <= first_note_ms + period]
    for phase in eligible_phases or range(min(ticks_per_bar, len(grid))):
        indices = range(phase, len(grid), ticks_per_bar)
        downbeat_score = sum(
            1.0 if _nearest_distance(rhythm.downbeats_ms, grid[index]) < period * .3
            else .35 if sheet_starts and _nearest_distance(sheet_starts, grid[index]) < period * .3
            else 0.0
            for index in indices
        ) / max(1, len(indices))
        chord_score = 0.0
        if chord_times_ms:
            strong_times = tuple(
                grid[idx]
                for base in indices
                for idx in (base, base + half_bar)
                if idx < len(grid)
            )
            if strong_times:
                hits = sum(
                    1.0 if _nearest_distance(strong_times, t_ms) < period * .35 else 0.0
                    for t_ms in chord_times_ms
                )
                chord_score = hits / len(chord_times_ms)
        phases.append((downbeat_score + 0.6 * chord_score, phase))
    phase = max(phases, key=lambda item: (item[0], -item[1]))[1]
    return list(range(phase, len(grid), ticks_per_bar))


def _supported_short_rephase(
    indices: list[int], grid: list[int], rhythm: BeatThisResult,
    source: MelodyDocument, ticks_per_quarter: int, ticks_per_bar: int,
    period: float,
) -> list[int]:
    """Follow a short transition only when both models locate its next downbeat."""
    for bar in source.bars:
        short_beats = len(bar.beat_times_ms)
        if short_beats >= ticks_per_bar // ticks_per_quarter:
            continue
        if (
            abs((bar.end_ms - bar.start_ms) - short_beats * ticks_per_quarter * period)
            > period * .45
        ):
            continue
        before = min(indices, key=lambda index: abs(grid[index] - bar.start_ms))
        if abs(grid[before] - bar.start_ms) > period * .35:
            continue
        after = min(range(before + 1, min(len(grid), before + ticks_per_bar)),
                    key=lambda index: abs(grid[index] - bar.end_ms), default=None)
        if after is None or after - before != short_beats * ticks_per_quarter:
            continue
        if abs(grid[after] - bar.end_ms) > period * .35:
            continue
        if _nearest_distance(rhythm.downbeats_ms, grid[after]) > period * .35:
            continue
        indices = [index for index in indices if index <= before]
        indices.extend(range(after, len(grid), ticks_per_bar))
    return indices


def _refine_bar_indices_with_chords(
    indices: list[int],
    grid: list[int],
    source: MelodyDocument,
    ticks_per_quarter: int,
    meter: int,
) -> list[int]:
    """Use chord-change periodicity and original downbeats to refine 4/4 bar lines.

    Only permits 4/4 and musical 2/4 transitions (never spurious 3/4 bars):
    merges consecutive false 2/4 bars while preserving genuine isolated 2/4
    transitions anchored by original downbeats and section boundaries.
    """
    if meter != 4 or len(indices) < 4:
        return indices
    active_chords = [chord for chord in source.chords if chord.chord != "N"]
    if len(active_chords) < 8:
        return indices

    start_tick = indices[0]
    quarter_ticks = list(range(start_tick, len(grid), ticks_per_quarter))
    if len(quarter_ticks) < 8:
        return indices
    quarter_times = [grid[tick] for tick in quarter_ticks]
    tick_to_quarter = {tick: q_idx for q_idx, tick in enumerate(quarter_ticks)}

    chord_counts = [0] * len(quarter_ticks)
    for chord in active_chords:
        q_idx = min(range(len(quarter_times)), key=lambda i: abs(quarter_times[i] - chord.at_ms))
        chord_counts[q_idx] += 1

    section_at_q: list[str] = []
    for t_ms in quarter_times:
        src_bar = min(source.bars, key=lambda bar: abs(bar.start_ms - t_ms))
        section_at_q.append(src_bar.section_label)

    # Mark genuine 4-beat downbeats from the original score as anchors,
    # excluding runs of >=4 consecutive 2-beat bars (false half-bar splits).
    current_q = [tick_to_quarter[idx] for idx in indices if idx in tick_to_quarter]
    if len(current_q) < 4:
        return indices
    anchor_q: set[int] = set()
    two_run: list[int] = []
    max_consecutive_twos = 0
    for left_q, right_q in pairwise(current_q):
        if right_q - left_q == 2:
            two_run.append(left_q)
            max_consecutive_twos = max(max_consecutive_twos, len(two_run))
        else:
            if len(two_run) < 4:
                anchor_q.update(two_run)
            two_run = []
            anchor_q.add(left_q)
    if len(two_run) < 4:
        anchor_q.update(two_run)
    anchor_q.add(current_q[-1])

    def strong_ratio(bar_q_starts: list[int]) -> float:
        strong = 0
        total = 0
        for s_q, e_q in pairwise([*bar_q_starts, len(quarter_ticks)]):
            for offset in range(e_q - s_q):
                cnt = chord_counts[s_q + offset]
                total += cnt
                if offset in (0, 2):
                    strong += cnt
        return strong / total if total else 1.0

    baseline_ratio = strong_ratio(current_q)

    n_q = len(quarter_ticks)
    dp: list[tuple[float, int]] = [(-1e9, -1)] * (n_q + 1)
    dp[0] = (0.0, -1)
    for i in range(n_q):
        base_score = dp[i][0]
        if base_score < -1e8:
            continue
        sec_bonus = 2.0 if i > 0 and section_at_q[i] != section_at_q[i - 1] else 0.0
        anchor_bonus = 1.4 if i in anchor_q else 0.0
        if i + 4 <= n_q:
            score = (
                3.0 * chord_counts[i]
                - 2.5 * chord_counts[i + 1]
                + 1.5 * chord_counts[i + 2]
                - 2.5 * chord_counts[i + 3]
                + sec_bonus
                + anchor_bonus
            )
            if base_score + score > dp[i + 4][0]:
                dp[i + 4] = (base_score + score, i)
        if i + 2 <= n_q:
            # Allow 2/4 bars primarily at section boundaries or original 2/4 anchors.
            p2 = 3.5 if (sec_bonus > 0 or (i in anchor_q and (i + 2) in anchor_q)) else 8.5
            score = (
                3.0 * chord_counts[i]
                - 2.5 * chord_counts[i + 1]
                - p2
                + sec_bonus
                + anchor_bonus
            )
            if base_score + score > dp[i + 2][0]:
                dp[i + 2] = (base_score + score, i)
        if i + 4 > n_q and n_q - i in (1, 2, 3):
            if base_score > dp[n_q][0]:
                dp[n_q] = (base_score, i)

    if dp[n_q][1] < 0:
        return indices
    refined_q: list[int] = []
    cursor = n_q
    while cursor > 0:
        prev = dp[cursor][1]
        refined_q.append(prev)
        cursor = prev
    refined_q.reverse()
    refined_ratio = strong_ratio(refined_q)
    if refined_ratio >= baseline_ratio + 0.08 or (
        max_consecutive_twos >= 4 and refined_ratio >= baseline_ratio - 0.02
    ):
        return [quarter_ticks[q_idx] for q_idx in refined_q]
    return indices


def _estimate_onset_latency_ms(
    notes: list[MelodyNote], beat_times: list[int], quarter_ms: float
) -> int:
    """Estimate systematic positive onset latency relative to the beat grid."""
    if len(notes) < 12 or not beat_times:
        return 0
    window_low = -round(quarter_ms * 0.2)
    window_high = round(quarter_ms * 0.35)
    deltas: list[int] = []
    for note in notes:
        index = bisect_right(beat_times, note.start_ms)
        candidates = []
        if index > 0:
            candidates.append(beat_times[index - 1])
        if index < len(beat_times):
            candidates.append(beat_times[index])
        if not candidates:
            continue
        nearest = min(candidates, key=lambda beat: abs(note.start_ms - beat))
        diff = note.start_ms - nearest
        if window_low <= diff <= window_high:
            deltas.append(diff)
    if len(deltas) < 12:
        return 0
    center = float(median(deltas))
    if center < 35.0:
        return 0
    max_shift = min(130, round(quarter_ms * 0.16))
    return min(max_shift, round(center))


def _smooth_vocal_octave_jumps(notes: list[MelodyNote]) -> list[MelodyNote]:
    """Repair isolated 1-3 note octave glitches inside a continuous vocal phrase."""
    vocal_indices = [idx for idx, note in enumerate(notes) if note.source == "vocals"]
    if len(vocal_indices) < 6:
        return notes
    result = list(notes)
    idx_pos = 2
    while idx_pos < len(vocal_indices) - 2:
        prev_two = [result[vocal_indices[idx_pos - 2]], result[vocal_indices[idx_pos - 1]]]
        cur = result[vocal_indices[idx_pos]]
        if cur.start_ms - prev_two[-1].end_ms > 600:
            idx_pos += 1
            continue
        prev_pitch = median([note.midi for note in prev_two])
        repaired = False
        for run_len in (1, 2, 3):
            if idx_pos + run_len + 1 >= len(vocal_indices):
                break
            run_indices = [vocal_indices[idx_pos + offset] for offset in range(run_len)]
            run_notes = [result[i] for i in run_indices]
            after_note = result[vocal_indices[idx_pos + run_len]]
            if after_note.start_ms - run_notes[-1].end_ms > 600:
                continue
            if abs(after_note.midi - prev_pitch) > 7:
                continue
            anchor_pitch = (prev_pitch + after_note.midi) / 2
            run_median = float(median([note.midi for note in run_notes]))
            if abs(run_median - anchor_pitch) >= 7.5:
                direction = -12 if run_median > anchor_pitch else 12
                old_dist = sum(abs(note.midi - anchor_pitch) for note in run_notes) / run_len
                new_dists = [abs((note.midi + direction) - anchor_pitch) for note in run_notes]
                new_dist = sum(new_dists) / run_len
                if new_dist + 4.0 <= old_dist and max(new_dists) <= 7.0:
                    for run_i in run_indices:
                        result[run_i] = result[run_i].model_copy(
                            update={"midi": result[run_i].midi + direction}
                        )
                    idx_pos += run_len
                    repaired = True
                    break
        if not repaired:
            idx_pos += 1
    return result


def _align_chords_to_strong_beats(
    chords: list[MelodyChord],
    bars: list[MelodyBar],
) -> list[MelodyChord]:
    """Correct sustained +-1-beat harmonic drift via a 3-state Viterbi decoder.

    Isolated passing chords on beats 2/4 are preserved (high switch penalty),
    while multi-bar runs where chords consistently land on beats 2/4 are
    shifted by -1 or +1 beat back onto strong beats (b1/b3).
    """
    active_indices = [
        idx
        for idx, chord in enumerate(chords)
        if chord.chord != "N" and chord.start_16th is not None
    ]
    if len(active_indices) < 6 or not bars:
        return chords

    # Build a flat list of (beat_start_16th, beat_in_bar, bar_beats) for all score beats.
    beat_grid: list[tuple[int, int, int]] = []
    for bar in bars:
        if bar.start_16th is None:
            continue
        n_beats = len(bar.beat_times_ms)
        for beat_offset in range(n_beats):
            beat_grid.append((bar.start_16th + beat_offset * 4, beat_offset, n_beats))
    if len(beat_grid) < 8:
        return chords
    beat_steps = [item[0] for item in beat_grid]

    # Map each active chord to its index in beat_grid.
    chord_beat_idx: list[int] = []
    for idx in active_indices:
        step = chords[idx].start_16th
        assert step is not None
        pos = max(0, min(len(beat_steps) - 1, bisect_right(beat_steps, step) - 1))
        chord_beat_idx.append(pos)

    states = (-1, 0, 1)
    switch_penalty = 5.5
    n_obs = len(active_indices)
    dp: list[list[float]] = [[-1e9] * 3 for _ in range(n_obs)]
    back: list[list[int]] = [[1] * 3 for _ in range(n_obs)]

    def emit_score(beat_pos: int, shift: int) -> float:
        target = beat_pos + shift
        if not 0 <= target < len(beat_grid):
            return -4.0
        _, beat_in_bar, n_beats = beat_grid[target]
        base = 0.25 if shift == 0 else 0.0
        if n_beats == 4:
            if beat_in_bar == 0:
                return base + 2.2
            if beat_in_bar == 2:
                return base + 1.8
            return base - 2.0
        return base + (1.5 if beat_in_bar == 0 else -1.5)

    for s_idx, shift in enumerate(states):
        dp[0][s_idx] = emit_score(chord_beat_idx[0], shift) - (2.0 if shift != 0 else 0.0)

    for obs in range(1, n_obs):
        for s_idx, shift in enumerate(states):
            em = emit_score(chord_beat_idx[obs], shift)
            best_val = -1e9
            best_prev = 1
            for p_idx in range(3):
                trans = 0.0 if p_idx == s_idx else -switch_penalty
                val = dp[obs - 1][p_idx] + trans + em
                if val > best_val:
                    best_val = val
                    best_prev = p_idx
            dp[obs][s_idx] = best_val
            back[obs][s_idx] = best_prev

    best_last = max(range(3), key=lambda s_idx: dp[n_obs - 1][s_idx])
    chosen_shifts = [0] * n_obs
    cur = best_last
    for obs in range(n_obs - 1, -1, -1):
        chosen_shifts[obs] = states[cur]
        cur = back[obs][cur]

    if not any(shift != 0 for shift in chosen_shifts):
        return chords

    # Apply shifts while preserving monotonic order.
    updated = list(chords)
    prev_step = -1
    for obs, idx in enumerate(active_indices):
        shift = chosen_shifts[obs]
        target_pos = max(0, min(len(beat_grid) - 1, chord_beat_idx[obs] + shift))
        new_step = beat_steps[target_pos]
        if new_step < prev_step:
            new_step = prev_step
        prev_step = new_step
        if shift != 0:
            # Also update at_ms to the target beat's timestamp so millisecond fallback stays consistent.
            target_bar_ms = next(
                (
                    bar.beat_times_ms[(new_step - bar.start_16th) // 4]
                    for bar in bars
                    if bar.start_16th is not None
                    and bar.end_16th is not None
                    and bar.start_16th <= new_step < bar.end_16th
                ),
                updated[idx].at_ms,
            )
            updated[idx] = updated[idx].model_copy(
                update={"start_16th": new_step, "at_ms": target_bar_ms}
            )
    # Deduplicate chords that collapsed onto the same score step while preserving
    # original transition order (keep the later/newer chord transition).
    indexed = sorted(
        enumerate(updated),
        key=lambda pair: (pair[1].start_16th if pair[1].start_16th is not None else -1, pair[0]),
    )
    deduped: list[MelodyChord] = []
    for _, chord in indexed:
        if (
            deduped
            and chord.start_16th is not None
            and deduped[-1].start_16th == chord.start_16th
            and chord.chord != "N"
            and deduped[-1].chord != "N"
        ):
            deduped[-1] = chord
        else:
            deduped.append(chord)
    # Ensure at_ms stays monotonically non-decreasing for MelodyDocument validation.
    normalized: list[MelodyChord] = []
    for chord in deduped:
        if normalized and chord.at_ms < normalized[-1].at_ms:
            chord = chord.model_copy(update={"at_ms": normalized[-1].at_ms})
        normalized.append(chord)
    return normalized


def beat_led_melody(
    source: MelodyDocument, rhythm: BeatThisResult, duration_ms: int,
    *, meter: int | None = None,
) -> MelodyDocument:
    """Replace score-derived bar lines and score steps with a continuous pulse grid."""
    intervals = [right - left for left, right in pairwise(rhythm.beats_ms)
                 if 180 <= right - left <= 3200]
    if len(intervals) < 6:
        raise ValueError("Beat This! 没有足够的稳定拍点")
    observed = float(median(sorted(intervals)[:max(6, round(len(intervals) * .6))]))
    source_bpm, _, _, score_meter = melody_rhythm_summary(source)
    meter = meter or (score_meter if score_meter in {3, 4} else 4)
    # Beat This! can mark eighth-note subdivisions as beats.  Keep its timing
    # and phase, but use the source score's quarter-note scale when its bars
    # and tempo independently agree on a 2:1 relationship.  Otherwise a full
    # bar of sixteen sixteenths becomes two bars of eighths.
    source_quarter = 60_000 / source_bpm
    source_bar_lengths = [bar.end_ms - bar.start_ms for bar in source.bars
                          if len(bar.beat_times_ms) == meter]
    half_pulse = (
        source_bar_lengths
        and 1.8 <= source_quarter / observed <= 2.2
        and 1.8 <= median(source_bar_lengths) / (meter * observed) <= 2.2
    )
    ticks_per_quarter = 2 if half_pulse else 1
    period = observed
    quarter_ms = ticks_per_quarter * period
    grid = _pulse_grid(rhythm.beats_ms, period)
    sheet_starts = tuple(bar.start_ms for bar in source.bars)
    chord_times_ms = tuple(chord.at_ms for chord in source.chords if chord.chord != "N")
    indices = _bar_starts(grid, rhythm, sheet_starts,
                          meter * ticks_per_quarter, period,
                          min((note.start_ms for note in source.notes), default=grid[0]),
                          chord_times_ms=chord_times_ms)
    indices = _supported_short_rephase(
        indices, grid, rhythm, source, ticks_per_quarter,
        meter * ticks_per_quarter, period,
    )
    indices = _refine_bar_indices_with_chords(indices, grid, source, ticks_per_quarter, meter)
    if len(indices) < 2:
        raise ValueError("Beat This! 无法形成连续小节")
    boundaries = [grid[index] for index in indices]
    # Keep a final full bar only while there is audible score material.  Do
    # not render trailing all-rest measures produced by the audio container.
    audible_end = min(duration_ms, max((note.end_ms for note in source.notes), default=0))
    while len(boundaries) > 2 and boundaries[-2] >= audible_end:
        boundaries.pop()
    while boundaries[-1] < audible_end and boundaries[-1] < duration_ms:
        boundaries.append(min(duration_ms, round(
            boundaries[-1] + meter * ticks_per_quarter * period)))
    if boundaries[-1] <= boundaries[-2]:
        boundaries.pop()
    bars: list[MelodyBar] = []
    next_step = 0
    for start, end in pairwise(boundaries):
        if start >= duration_ms:
            break
        end = min(end, duration_ms)
        if end <= start:
            break
        bar_meter = min(meter, max(1, round((end - start) / quarter_ms)))
        beats = [round(start + (end - start) * part / bar_meter) for part in range(bar_meter)]
        source_bar = min(source.bars, key=lambda bar: abs(bar.start_ms - start))
        bars.append(MelodyBar(
            start_ms=start, end_ms=end, beat_times_ms=beats,
            section_label=source_bar.section_label, start_16th=next_step,
            end_16th=next_step + bar_meter * 4,
        ))
        next_step += bar_meter * 4
    if not bars:
        raise ValueError("Beat This! 小节超出歌曲范围")

    all_beat_times = [beat for bar in bars for beat in bar.beat_times_ms]
    smoothed_notes = _smooth_vocal_octave_jumps(source.notes)
    vocal_latency = _estimate_onset_latency_ms(
        [note for note in smoothed_notes if note.source == "vocals"],
        all_beat_times,
        quarter_ms,
    )
    other_latency = _estimate_onset_latency_ms(
        [note for note in smoothed_notes if note.source != "vocals"],
        all_beat_times,
        quarter_ms,
    )

    def position(at_ms: int, shift_ms: int = 0) -> int:
        adjusted = max(0, at_ms - shift_ms)
        index = max(0, min(len(bars) - 1,
                           bisect_right([bar.start_ms for bar in bars],
                                        adjusted + min(80, round(period * .2))) - 1))
        bar = bars[index]
        assert bar.start_16th is not None
        bar_steps = len(bar.beat_times_ms) * 4
        exact = (adjusted - bar.start_ms) * bar_steps / (bar.end_ms - bar.start_ms)
        snapped = round(exact)
        # Gently pull near-eighth-note onsets onto the eighth grid to avoid
        # spurious sixteenth rests at strong beats.
        if snapped % 2 == 1:
            nearest_even = round(exact / 2) * 2
            if abs(exact - nearest_even) <= 0.62:
                snapped = nearest_even
        return bar.start_16th + max(0, min(bar_steps - 1, snapped))

    notes = []
    for note in smoothed_notes:
        if note.start_ms >= bars[-1].end_ms:
            continue
        end_ms = min(note.end_ms, bars[-1].end_ms)
        if end_ms <= note.start_ms:
            continue
        shift = vocal_latency if note.source == "vocals" else other_latency
        start_step = position(note.start_ms, shift)
        end_step = max(start_step + 1, position(min(end_ms, bars[-1].end_ms - 1), shift))
        notes.append(note.model_copy(update={
            "end_ms": end_ms,
            "start_16th": start_step,
            "duration_16ths": max(1, end_step - start_step),
        }))
    def chord_position(at_ms: int) -> int:
        # Snap chords near a bar boundary to the nearest quarter-beat boundary
        # so slight anticipation does not drop a downbeat chord into beat 4.
        snap_tolerance = min(150, round(quarter_ms * 0.18))
        index = max(
            0,
            min(
                len(bars) - 1,
                bisect_right([bar.start_ms for bar in bars], at_ms + snap_tolerance) - 1,
            ),
        )
        bar = bars[index]
        assert bar.start_16th is not None
        bar_beats = len(bar.beat_times_ms)
        beat_offset = round((at_ms - bar.start_ms) * bar_beats / (bar.end_ms - bar.start_ms))
        beat_offset = max(0, min(bar_beats - 1, beat_offset))
        return bar.start_16th + beat_offset * 4

    chords = [chord.model_copy(update={"start_16th": chord_position(chord.at_ms)})
              for chord in source.chords if chord.at_ms < bars[-1].end_ms]
    chords = _align_chords_to_strong_beats(chords, bars)
    changes = [change.model_copy(update={"start_16th": position(change.at_ms)})
               for change in source.key_changes if change.at_ms < bars[-1].end_ms]
    return MelodyDocument(
        tonic_midi=source.tonic_midi, coverage_end_ms=bars[-1].end_ms,
        notes=notes, chords=chords, key_changes=changes, bars=bars,
    )


def read_beat_led_analysis(
    score_output: Path, beat_output: Path, duration_ms: int,
    source_sha256: str | None = None,
    *,
    solo_output: Path | None = None,
    asr_output: Path | None = None,
    vocals_path: Path | None = None,
) -> SheetSage2Analysis:
    # Read model events directly.  The legacy SheetSage2 package reader
    # normalizes and re-bars its score before returning, which would bring
    # the superseded meter decisions into this Beat This! led path.
    raw = json.loads((score_output / "events.json").read_text(encoding="utf-8"))
    source_melody = build_sheetsage2_melody(raw)
    source_bpm, source_beats, source_downbeats, source_meter = melody_rhythm_summary(
        source_melody,
    )
    key_line = (score_output / "key.lab").read_text(encoding="utf-8").splitlines()[0]
    tonic, mode = key_line.split()[-1].split(":", 1)
    key = tonic + ("m" if mode.startswith("minor") else "")
    base = SheetSage2Analysis(
        original_key=key, bpm=source_bpm, beat_times_ms=source_beats,
        downbeat_times_ms=source_downbeats, beats_per_bar=source_meter,
        chords=read_sheetsage2_chords(score_output, duration_ms),
        melody=source_melody,
    )
    rhythm = BeatThisResult.read(beat_output, source_sha256)
    melody = beat_led_melody(base.melody, rhythm, duration_ms)
    aligned_chords_timeline = base.chords
    if solo_output is not None:
        solo_raw = [note for note in notes_from_events(
            json.loads((solo_output / "events.json").read_text(encoding="utf-8")),
            duration_ms,
        ) if note.source == "vocals"]
        if not solo_raw:
            raise ValueError("纯人声 SheetSage2 没有可用音符")
        asr_tokens = [] if asr_output is None else json.loads(
            asr_output.read_text(encoding="utf-8")
        ).get("tokens", [])
        vocal_env: list[float] = []
        hop_ms = 20
        if vocals_path is not None and vocals_path.is_file():
            vocal_env, hop_ms = compute_vocal_rms_envelope(vocals_path)
        solo_aligned, _matched = align_vocals_to_asr(
            solo_raw, asr_tokens, vocal_envelope=vocal_env, hop_ms=hop_ms,
        )
        if vocal_env:
            solo_aligned = repair_vocal_drift_with_envelope(
                solo_aligned, vocal_env, hop_ms, duration_ms
            )
        original_vocals = [note for note in base.melody.notes if note.source == "vocals"]
        original_other = [note for note in base.melody.notes if note.source == "other"]
        bar_boundaries = [bar.start_ms for bar in melody.bars] + [melody.bars[-1].end_ms]
        shifted_other = align_other_to_vocals(
            original_vocals, original_other, solo_raw, solo_aligned,
            bar_boundaries,
        )
        shifted_chords = align_chords_to_vocals(
            original_vocals, base.melody.chords, solo_aligned, bar_boundaries, duration_ms
        )
        aligned_chords_timeline = align_chord_timeline_to_vocals(
            original_vocals, base.chords, solo_aligned, bar_boundaries, duration_ms
        )
        shifted = sorted([*solo_aligned, *shifted_other],
                         key=lambda note: (note.start_ms, note.midi))
        melody = beat_led_melody(
            base.melody.model_copy(update={"notes": shifted, "chords": shifted_chords}),
            rhythm,
            duration_ms,
        )
    bpm, beats, downbeats, meter = melody_rhythm_summary(melody)
    return replace(base, melody=melody, chords=aligned_chords_timeline, bpm=bpm,
                   beat_times_ms=beats, downbeat_times_ms=downbeats, beats_per_bar=meter)


def _tonic_at_note(
    tonic_midi: int, key_changes: list[MelodyKeyChange], note: MelodyNote
) -> int:
    tonic = tonic_midi
    for change in key_changes:
        if note.start_16th is not None and change.start_16th is not None:
            if change.start_16th > note.start_16th:
                break
        elif change.at_ms > note.start_ms:
            break
        tonic = change.tonic_midi
    return tonic


def _is_minor_key(original_key: str) -> bool:
    return bool(re.search(r"(?:m|min)$", original_key.strip()))


def filter_vocal_glitches(
    document: MelodyDocument, original_key: str = ""
) -> tuple[MelodyDocument, int]:
    """Drop very short unlinked out-of-scale vocal glitch notes."""
    linked_vocals = sum(
        1 for note in document.notes if note.source == "vocals" and note.lyric_line_id is not None
    )
    if linked_vocals < 16:
        return document, 0
    diatonic = _MINOR_DIATONIC if _is_minor_key(original_key) else _MAJOR_DIATONIC
    vocal_indices = [idx for idx, note in enumerate(document.notes) if note.source == "vocals"]
    drop_indices: set[int] = set()
    for pos, idx in enumerate(vocal_indices):
        note = document.notes[idx]
        if note.lyric_line_id is not None:
            continue
        short_dur = (note.end_ms - note.start_ms) <= 160 or note.duration_16ths == 1
        if not short_dur:
            continue
        tonic = _tonic_at_note(document.tonic_midi, document.key_changes, note)
        if (note.midi - tonic) % 12 in diatonic:
            continue
        neighbors = []
        if pos > 0:
            neighbors.append(document.notes[vocal_indices[pos - 1]].midi)
        if pos + 1 < len(vocal_indices):
            neighbors.append(document.notes[vocal_indices[pos + 1]].midi)
        if neighbors and all(abs(note.midi - n_midi) >= 3 for n_midi in neighbors):
            drop_indices.add(idx)
    if not drop_indices:
        return document, 0
    kept = [note for idx, note in enumerate(document.notes) if idx not in drop_indices]
    return document.model_copy(update={"notes": kept}), len(drop_indices)


def apply_repeated_phrase_pitch_consensus(
    document: MelodyDocument,
    lyrics: LyricsDocument | None,
    original_key: str = "",
) -> tuple[MelodyDocument, int]:
    """Use repeated identical lyric lines to correct 1-2 semitone pitch errors.

    Operates on scale-relative pitch classes so transposed choruses (e.g. +1
    semitone modulation) still contribute to the same consensus.
    """
    if lyrics is None or not document.notes:
        return document, 0
    diatonic = _MINOR_DIATONIC if _is_minor_key(original_key) else _MAJOR_DIATONIC
    text_by_line = {
        line.id: re.sub(r"\s+", "", line.text)
        for line in lyrics.lines
        if line.text.strip()
    }
    # Group (note_index, scale_degree_pc) by (normalized_line_text, character_index)
    buckets: dict[tuple[str, int], list[tuple[int, int, int]]] = defaultdict(list)
    for idx, note in enumerate(document.notes):
        if (
            note.source != "vocals"
            or note.lyric_line_id is None
            or note.lyric_character_index is None
        ):
            continue
        norm_text = text_by_line.get(note.lyric_line_id)
        if not norm_text or len(norm_text) < 3:
            continue
        tonic = _tonic_at_note(document.tonic_midi, document.key_changes, note)
        rel_pc = (note.midi - tonic) % 12
        buckets[(norm_text, note.lyric_character_index)].append((idx, rel_pc, tonic))

    updated = list(document.notes)
    fixes = 0
    for entries in buckets.values():
        if len(entries) < 2:
            continue
        counts = Counter(pc for _, pc, _ in entries)
        if len(counts) <= 1:
            continue
        top_pc, top_count = counts.most_common(1)[0]
        target_pc: int | None = None
        if len(entries) >= 3 and top_count >= 2 and top_count > len(entries) / 2:
            target_pc = top_pc
        elif len(entries) == 2:
            pc_a, pc_b = entries[0][1], entries[1][1]
            diff = min((pc_a - pc_b) % 12, (pc_b - pc_a) % 12)
            if diff == 1:
                a_in = pc_a in diatonic
                b_in = pc_b in diatonic
                if a_in and not b_in:
                    target_pc = pc_a
                elif b_in and not a_in:
                    target_pc = pc_b
        if target_pc is None:
            continue
        for idx, rel_pc, _tonic in entries:
            if rel_pc == target_pc:
                continue
            delta = (target_pc - rel_pc) % 12
            if delta > 6:
                delta -= 12
            if abs(delta) <= 2:
                updated[idx] = updated[idx].model_copy(
                    update={"midi": updated[idx].midi + delta}
                )
                fixes += 1
    if not fixes:
        return document, 0
    return document.model_copy(update={"notes": updated}), fixes


def refine_existing_melody(
    document: MelodyDocument,
    duration_ms: int,
    *,
    lyrics: LyricsDocument | None = None,
    original_key: str = "",
    meter: int | None = None,
) -> MelodyDocument:
    """Refine an already-saved MelodyDocument without re-running audio models.

    Applies chord-guided bar phase/meter refinement (merging false consecutive
    2/4 bars and fixing 1-beat phase shifts), vocal octave-jump smoothing,
    systematic onset-latency compensation, glitch filtering, and repeated-phrase
    pitch consensus on the existing beat grid.
    """
    if len(document.bars) < 4:
        return document
    beat_times = tuple(
        beat for bar in document.bars for beat in bar.beat_times_ms
    )
    downbeats = tuple(bar.start_ms for bar in document.bars)
    if len(beat_times) < 8 or len(downbeats) < 2:
        return document
    # Deduplicate and ensure strictly increasing timestamps for BeatThisResult.
    clean_beats: list[int] = []
    for ts in sorted(beat_times):
        if ts >= 0 and (not clean_beats or ts > clean_beats[-1]):
            clean_beats.append(ts)
    clean_downbeats: list[int] = []
    for ts in sorted(downbeats):
        if ts >= 0 and (not clean_downbeats or ts > clean_downbeats[-1]):
            clean_downbeats.append(ts)
    if len(clean_beats) < 8 or len(clean_downbeats) < 2:
        return document
    rhythm = BeatThisResult(
        beats_ms=tuple(clean_beats),
        downbeats_ms=tuple(clean_downbeats),
    )
    refined = beat_led_melody(document, rhythm, duration_ms, meter=meter)
    refined, _ = filter_vocal_glitches(refined, original_key)
    refined, _ = apply_repeated_phrase_pitch_consensus(refined, lyrics, original_key)
    return refined
