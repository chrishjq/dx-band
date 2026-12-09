# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Automatic stem-based beat analysis and simple meter/tempo calibration."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from statistics import median

import librosa
import numpy as np

from dxband.analysis.rhythm_grid import SixteenthSlot, build_sixteenth_grid
from dxband.models.melody import MelodyBar, MelodyDocument
from dxband.models.song import MusicalConfig

_STEM_WEIGHTS: dict[str, float] = {
    "drums": 1.5,
    "bass": 1.0,
    "piano": 1.0,
    "guitar": 0.7,
}
_HARMONIC_STEMS: frozenset[str] = frozenset({"bass", "piano", "guitar"})


@dataclass(frozen=True, slots=True)
class BeatGridCalibration:
    """Calibrated beat and downbeat timeline for a song."""

    bpm: int
    beats_per_bar: int
    beat_times_ms: tuple[int, ...]
    downbeat_times_ms: tuple[int, ...]
    beat_weights: tuple[float, ...] = ()


def _clamp_bpm(bpm: float) -> int:
    return max(20, min(400, round(bpm)))


def _normalize_beats_and_weights(
    beats: Sequence[int],
    weights: Sequence[float],
    duration_ms: int,
) -> tuple[tuple[int, ...], tuple[float, ...]]:
    limit = max(1, duration_ms)
    has_weights = len(weights) == len(beats)
    cleaned_beats: list[int] = []
    cleaned_weights: list[float] = []
    for idx, raw in enumerate(beats):
        value = round(raw)
        if 0 <= value < limit and (not cleaned_beats or value > cleaned_beats[-1]):
            cleaned_beats.append(value)
            if has_weights:
                cleaned_weights.append(float(weights[idx]))
    return tuple(cleaned_beats), tuple(cleaned_weights)


def estimate_bpm_from_beats(beat_times_ms: Sequence[int]) -> float:
    """Estimate BPM from the median consecutive beat interval."""
    intervals = [right - left for left, right in pairwise(beat_times_ms) if right > left]
    if not intervals:
        return 120.0
    period_ms = float(median(intervals))
    if period_ms <= 0:
        return 120.0
    return 60_000.0 / period_ms


def build_downbeats(
    beat_times_ms: Sequence[int],
    beats_per_bar: int,
    downbeat_offset: int = 0,
) -> tuple[int, ...]:
    """Select bar downbeats every `beats_per_bar` beats starting at `downbeat_offset`."""
    if not beat_times_ms:
        return ()
    meter = max(1, min(12, beats_per_bar))
    offset = downbeat_offset % meter
    return tuple(beat_times_ms[offset::meter])


def select_best_downbeat_offset(
    beat_times_ms: Sequence[int],
    beats_per_bar: int,
    *,
    chord_change_ms: Sequence[int] = (),
    beat_weights: Sequence[float] = (),
) -> int:
    """Pick the bar-start offset (0..beats_per_bar-1) that best aligns accents/chords."""
    meter = max(1, min(12, beats_per_bar))
    if len(beat_times_ms) < meter:
        return 0

    has_weights = len(beat_weights) == len(beat_times_ms) and sum(beat_weights) > 0.0
    mean_weight = sum(beat_weights) / len(beat_weights) if has_weights else 0.0
    # Only use chord_change_ms when audio beat_weights are unavailable (stale chords
    # quantized to a previous wrong beat grid can otherwise pull downbeats onto subdivisions).
    changes = [] if has_weights else sorted(t for t in chord_change_ms if t >= 0)

    best_offset = 0
    best_score = -1.0
    for offset in range(meter):
        downbeats = beat_times_ms[offset::meter]
        if not downbeats:
            continue

        chord_score = 0.0
        if changes:
            hits = 0
            for change_ms in changes:
                pos = bisect_left(downbeats, change_ms)
                near = (
                    pos < len(downbeats) and abs(downbeats[pos] - change_ms) <= 120
                ) or (
                    pos > 0 and abs(downbeats[pos - 1] - change_ms) <= 120
                )
                if near:
                    hits += 1
            chord_score = hits / len(changes)

        accent_score = 0.0
        if has_weights and mean_weight > 0.0:
            subset = beat_weights[offset::meter]
            if subset:
                accent_score = (sum(subset) / len(subset)) / mean_weight

        total_score = 2.0 * chord_score + accent_score
        if total_score > best_score:
            best_score = total_score
            best_offset = offset
    return best_offset


def _resample_beats_and_weights(
    beats: Sequence[int],
    weights: Sequence[float],
    tempo_ratio: float,
) -> tuple[list[int], list[float]]:
    has_weights = len(weights) == len(beats)
    base_weights = [float(w) for w in weights] if has_weights else [1.0] * len(beats)
    if len(beats) < 2 or abs(tempo_ratio - 1.0) < 1e-6:
        return [int(t) for t in beats], (base_weights if has_weights else [])

    for factor in (2, 3, 6):
        if abs(tempo_ratio - float(factor)) < 1e-3:
            sub_beats: list[int] = []
            sub_weights: list[float] = []
            for idx, (left, right) in enumerate(pairwise(beats)):
                span = right - left
                for step in range(factor):
                    sub_beats.append(round(left + (span * step) / factor))
                    # Only the macro-beat anchor (step == 0) is eligible as a downbeat.
                    sub_weights.append(base_weights[idx] if step == 0 else 0.0)
            sub_beats.append(int(beats[-1]))
            sub_weights.append(base_weights[-1])
            return sub_beats, sub_weights
        if abs(tempo_ratio - (1.0 / factor)) < 1e-3:
            dec_beats = [int(t) for t in beats[::factor]]
            dec_weights = base_weights[::factor] if has_weights else []
            return dec_beats, dec_weights

    if abs(tempo_ratio - (2.0 / 3.0)) < 1e-3:
        rescaled: list[int] = []
        idx = 0
        total = len(beats)
        while idx + 3 < total:
            t0 = beats[idx]
            t3 = beats[idx + 3]
            rescaled.append(int(t0))
            rescaled.append(round((t0 + t3) / 2.0))
            idx += 3
        if idx < total:
            rescaled.append(int(beats[idx]))
            if idx + 2 < total:
                rescaled.append(round((beats[idx] + beats[-1]) / 2.0))
        return rescaled, []

    if abs(tempo_ratio - 1.5) < 1e-3:
        expanded: list[int] = []
        idx = 0
        total = len(beats)
        while idx + 2 < total:
            t0 = beats[idx]
            t2 = beats[idx + 2]
            span = t2 - t0
            expanded.append(int(t0))
            expanded.append(round(t0 + span / 3.0))
            expanded.append(round(t0 + 2.0 * span / 3.0))
            idx += 2
        if idx < total:
            expanded.append(int(beats[idx]))
            if idx + 1 < total:
                span = beats[idx + 1] - beats[idx]
                expanded.append(round(beats[idx] + (2.0 * span) / 3.0))
        return expanded, []

    anchor = float(beats[0])
    return [round(anchor + (float(t) - anchor) / tempo_ratio) for t in beats], []


def adjust_existing_beat_grid(
    beat_times_ms: Sequence[int],
    duration_ms: int,
    *,
    beats_per_bar: int,
    shift_ms: int = 0,
    tempo_ratio: float = 1.0,
    downbeat_offset: int | None = None,
    beat_weights: Sequence[float] = (),
) -> BeatGridCalibration:
    """Apply tempo-ratio resampling, phase shift, and meter downbeat selection."""
    meter = max(1, min(12, beats_per_bar))
    resampled, resampled_weights = _resample_beats_and_weights(
        beat_times_ms, beat_weights, tempo_ratio
    )
    if len(resampled) < 2 and len(beat_times_ms) >= 2:
        resampled = [int(t) for t in beat_times_ms]
        resampled_weights = [float(w) for w in beat_weights]
    shifted = [t + shift_ms for t in resampled]
    beats, weights = _normalize_beats_and_weights(shifted, resampled_weights, duration_ms)
    bpm = _clamp_bpm(estimate_bpm_from_beats(beats))
    chosen_offset = (
        downbeat_offset
        if downbeat_offset is not None
        else select_best_downbeat_offset(beats, meter, beat_weights=weights)
    )
    downbeats = build_downbeats(beats, meter, chosen_offset)
    return BeatGridCalibration(
        bpm=bpm,
        beats_per_bar=meter,
        beat_times_ms=beats,
        downbeat_times_ms=downbeats,
        beat_weights=weights,
    )


def _interval_cv(beats_ms: Sequence[int]) -> float:
    if len(beats_ms) < 3:
        return 0.0
    diffs = np.diff(np.array(beats_ms, dtype=float))
    med = float(np.median(diffs))
    if med <= 0.0:
        return 1.0
    return float(np.std(diffs) / med)


def _score_beats_against_envelope(
    beats_ms: Sequence[int],
    env: np.ndarray,
    sample_rate: int,
    hop_length: int,
    *,
    raw_cv: float | None = None,
) -> float:
    if len(beats_ms) < 4 or env.size == 0:
        return float("-inf")
    scale = sample_rate / (1000.0 * hop_length)
    env_len = int(env.size)
    env_mean = float(np.mean(env)) + 1e-6

    on_vals: list[float] = []
    for beat_ms in beats_ms:
        center = max(0, min(env_len - 1, round(beat_ms * scale)))
        lo = max(0, center - 3)
        hi = min(env_len, center + 4)
        on_vals.append(float(np.max(env[lo:hi])))

    if not on_vals:
        return float("-inf")
    on_ratio = (sum(on_vals) / len(on_vals)) / env_mean

    diffs = [right - left for left, right in pairwise(beats_ms) if right > left]
    if not diffs:
        return float("-inf")
    lag = max(1, round(float(median(diffs)) * scale))
    if lag < env_len:
        a = env[:-lag]
        b = env[lag:]
        ac = max(0.0, min(1.0, float(np.dot(a, b) / (np.dot(a, a) + 1e-6))))
    else:
        ac = 0.0

    cv = _interval_cv(beats_ms) if raw_cv is None else raw_cv
    stability = max(0.5, 1.0 - 5.0 * cv)
    return on_ratio * (0.5 + ac) * stability


def _smooth_beats_locally(
    beats_ms: Sequence[int],
    env: np.ndarray,
    sample_rate: int,
    hop_length: int,
    duration_ms: int,
    first_audible_ms: int,
) -> tuple[int, ...]:
    """Reject syncopation jumps via onset-weighted local linear regression."""
    if len(beats_ms) < 8:
        cleaned, _ = _normalize_beats_and_weights(beats_ms, (), duration_ms)
        return cleaned

    b = np.array(beats_ms, dtype=float)
    n = int(b.size)
    scale = sample_rate / (1000.0 * hop_length)
    env_len = int(env.size)
    weights = np.array(
        [
            max(
                0.05,
                float(
                    np.max(
                        env[
                            max(0, round(t * scale) - 3) : min(
                                env_len, round(t * scale) + 4
                            )
                        ]
                    )
                ),
            )
            for t in b
        ],
        dtype=float,
    )

    win = min(n, 25)
    half = win // 2
    for _pass in range(2):
        smoothed = np.empty_like(b)
        for idx in range(n):
            lo = max(0, min(n - win, idx - half))
            hi = lo + win
            indices = np.arange(lo, hi, dtype=float)
            vals = b[lo:hi]
            w = weights[lo:hi]
            med_dt = float(np.median(np.diff(vals)))
            strong = w >= float(np.median(w))
            ic = float(np.median(vals[strong] - indices[strong] * med_dt))
            resid = np.abs(vals - (ic + indices * med_dt))
            inliers = resid <= max(40.0, med_dt * 0.055)
            if int(np.sum(inliers)) >= 6:
                slope, ic2 = np.polyfit(
                    indices[inliers],
                    vals[inliers],
                    1,
                    w=np.sqrt(w[inliers]),
                )
                smoothed[idx] = ic2 + idx * slope
            else:
                smoothed[idx] = ic + idx * med_dt
        b = smoothed

    open_dt = float(np.median(np.diff(b[: min(12, n)])))
    close_dt = float(np.median(np.diff(b[max(0, n - 12) :])))
    min_start = max(0, first_audible_ms - 80)
    b_list = [float(t) for t in b if t >= min_start]
    while b_list and open_dt > 0 and b_list[0] - open_dt >= min_start:
        b_list.insert(0, b_list[0] - open_dt)
    while b_list and close_dt > 0 and b_list[-1] + close_dt < duration_ms - 100:
        b_list.append(b_list[-1] + close_dt)

    cleaned, _ = _normalize_beats_and_weights(
        [round(t) for t in b_list], (), duration_ms
    )
    return cleaned


def _compute_downbeat_weights(
    beats_ms: Sequence[int],
    env: np.ndarray,
    harmonic_mix: np.ndarray | None,
    sample_rate: int,
    hop_length: int,
) -> tuple[float, ...]:
    """Score each beat's likelihood of being a bar downbeat via chroma flux + accent."""
    if not beats_ms:
        return ()
    env_len = int(env.size)
    scale_env = sample_rate / (1000.0 * hop_length)

    chroma: np.ndarray | None = None
    chroma_hop = hop_length * 2
    if harmonic_mix is not None and harmonic_mix.size > sample_rate:
        chroma = librosa.feature.chroma_stft(
            y=harmonic_mix,
            sr=sample_rate,
            hop_length=chroma_hop,
        )
    scale_chroma = sample_rate / (1000.0 * chroma_hop)

    weights: list[float] = []
    for beat_ms in beats_ms:
        fe = max(0, min(env_len - 1, round(beat_ms * scale_env)))
        accent = float(np.max(env[max(0, fe - 2) : min(env_len, fe + 3)]))
        c_flux = 0.0
        if chroma is not None and chroma.shape[1] >= 4:
            fc = max(1, min(int(chroma.shape[1]) - 2, round(beat_ms * scale_chroma)))
            prev_c = np.mean(chroma[:, max(0, fc - 6) : fc], axis=1)
            next_c = np.mean(
                chroma[:, fc : min(int(chroma.shape[1]), fc + 6)], axis=1
            )
            c_flux = float(np.linalg.norm(next_c - prev_c))
        weights.append(max(0.01, c_flux * 3.0 + accent * 0.2))
    return tuple(weights)


def _analyze_stems_with_envelope(
    stem_paths: Sequence[tuple[str, Path]],
    duration_ms: int,
    *,
    beats_per_bar: int = 4,
    chord_change_ms: Sequence[int] = (),
) -> tuple[BeatGridCalibration, np.ndarray, int, int]:
    """Track, smooth, and score beat candidates from stems, returning the onset envelope."""
    meter = max(1, min(12, beats_per_bar))
    sample_rate = 22050
    hop_length = 256

    loaded: list[tuple[str, float, np.ndarray]] = []
    for stem_name, path in stem_paths:
        if not path.is_file():
            continue
        wave, _ = librosa.load(str(path), sr=sample_rate, mono=True)
        if wave.size > 0:
            weight = _STEM_WEIGHTS.get(stem_name, 0.7)
            loaded.append((stem_name, weight, wave))

    if not loaded:
        raise RuntimeError("未找到可用于自动分析拍点的音轨文件")

    min_len = min(wave.size for _, _, wave in loaded)
    env_len = 1 + min_len // hop_length
    env = np.zeros(env_len, dtype=np.float32)
    full_mix = np.zeros(min_len, dtype=np.float32)
    harmonic_mix = np.zeros(min_len, dtype=np.float32)
    has_harmonic = False

    for stem_name, weight, wave in loaded:
        trimmed = wave[:min_len].astype(np.float32)
        full_mix += trimmed
        if stem_name in _HARMONIC_STEMS:
            harmonic_mix += trimmed
            has_harmonic = True
        rms = float(np.sqrt(np.mean(np.square(trimmed)))) + 1e-6
        onset_env = librosa.onset.onset_strength(
            y=trimmed / rms,
            sr=sample_rate,
            hop_length=hop_length,
        )
        usable = min(env_len, int(onset_env.size))
        env[:usable] += np.float32(weight) * onset_env[:usable].astype(np.float32)

    rms_frames = librosa.feature.rms(y=full_mix, hop_length=hop_length)[0]
    peak_rms = float(np.max(rms_frames)) if rms_frames.size > 0 else 0.0
    active_frames = (
        np.where(rms_frames > peak_rms * 0.001)[0]
        if peak_rms > 0.0
        else np.empty(0, dtype=int)
    )
    first_audible_ms = (
        round(
            float(
                librosa.frames_to_time(
                    int(active_frames[0]), sr=sample_rate, hop_length=hop_length
                )
            )
            * 1000.0
        )
        if active_frames.size > 0
        else 0
    )

    best_beats: tuple[int, ...] = ()
    best_score = float("-inf")
    for start_bpm in (60.0, 80.0, 100.0, 120.0, 140.0):
        _, beat_frames = librosa.beat.beat_track(
            onset_envelope=env,
            sr=sample_rate,
            hop_length=hop_length,
            start_bpm=start_bpm,
            tightness=400,
            trim=False,
        )
        raw_beats_ms = [
            round(float(sec) * 1000.0)
            for sec in librosa.frames_to_time(
                beat_frames, sr=sample_rate, hop_length=hop_length
            )
        ]
        raw_cv = _interval_cv(raw_beats_ms)
        candidate = _smooth_beats_locally(
            raw_beats_ms,
            env,
            sample_rate,
            hop_length,
            duration_ms,
            first_audible_ms,
        )
        if len(candidate) < 4:
            continue
        score = _score_beats_against_envelope(
            candidate, env, sample_rate, hop_length, raw_cv=raw_cv
        )
        if score > best_score:
            best_score = score
            best_beats = candidate

    if len(best_beats) < 4:
        raise RuntimeError("未能从分轨中识别出稳定的拍点序列")

    beat_weights = _compute_downbeat_weights(
        best_beats,
        env,
        harmonic_mix if has_harmonic else None,
        sample_rate,
        hop_length,
    )
    offset = select_best_downbeat_offset(
        best_beats,
        meter,
        chord_change_ms=chord_change_ms,
        beat_weights=beat_weights,
    )
    bpm = _clamp_bpm(estimate_bpm_from_beats(best_beats))
    downbeats = build_downbeats(best_beats, meter, offset)
    calibration = BeatGridCalibration(
        bpm=bpm,
        beats_per_bar=meter,
        beat_times_ms=best_beats,
        downbeat_times_ms=downbeats,
        beat_weights=beat_weights,
    )
    return calibration, env, sample_rate, hop_length


def auto_analyze_beats_from_stems(
    stem_paths: Sequence[tuple[str, Path]],
    duration_ms: int,
    *,
    beats_per_bar: int = 4,
    chord_change_ms: Sequence[int] = (),
) -> BeatGridCalibration:
    """Automatically track, smooth, and score beat candidates from rhythm stems."""
    calibration, _, _, _ = _analyze_stems_with_envelope(
        stem_paths,
        duration_ms,
        beats_per_bar=beats_per_bar,
        chord_change_ms=chord_change_ms,
    )
    return calibration


def refine_beats_with_stems_if_needed(
    existing_beats_ms: Sequence[int],
    duration_ms: int,
    stem_paths: Sequence[tuple[str, Path]],
    *,
    beats_per_bar: int = 4,
) -> BeatGridCalibration | None:
    """Return a stem-calibrated beat grid only when the existing grid is clearly off."""
    candidate, env, sample_rate, hop_length = _analyze_stems_with_envelope(
        stem_paths,
        duration_ms,
        beats_per_bar=beats_per_bar,
        chord_change_ms=(),
    )
    candidate_score = _score_beats_against_envelope(
        candidate.beat_times_ms, env, sample_rate, hop_length
    )
    if candidate_score <= 1.0:
        return None
    if len(existing_beats_ms) < 4:
        return candidate
    existing_score = _score_beats_against_envelope(
        existing_beats_ms, env, sample_rate, hop_length
    )
    if existing_score <= 1.0 or candidate_score >= existing_score * 1.5:
        return candidate
    return None


def _step_for_ms(at_ms: int, slots: Sequence[SixteenthSlot]) -> int:
    starts = [slot.start_ms for slot in slots]
    index = bisect_left(starts, at_ms)
    if index <= 0:
        return slots[0].step_16th
    if index >= len(slots):
        return slots[-1].step_16th
    before, after = slots[index - 1], slots[index]
    if abs(at_ms - before.start_ms) <= abs(after.start_ms - at_ms):
        return before.step_16th
    return after.step_16th


def quantize_melody_to_bar_grid(
    melody: MelodyDocument,
    duration_ms: int,
) -> MelodyDocument:
    """Assign contiguous sixteenth indices to bars and snap events onto that grid.

    Beat-calibration rebars keep millisecond note timings but previously cleared
    score-grid fields. Rebuilding those fields from each bar's beat anchors lets
    the musician screen draw duration underlines for keyboard/guitar again.
    """
    if not melody.bars:
        return melody

    bars: list[MelodyBar] = []
    step = 0
    for bar in melody.bars:
        beat_count = max(1, len(bar.beat_times_ms) + bar.leading_rest_beats)
        start_16th = step
        end_16th = step + beat_count * 4
        bars.append(bar.model_copy(update={"start_16th": start_16th, "end_16th": end_16th}))
        step = end_16th

    grid_duration_ms = max(duration_ms, bars[-1].end_ms, 1)
    slotted = melody.model_copy(update={"bars": bars})
    slots = build_sixteenth_grid(
        grid_duration_ms,
        MusicalConfig(original_key="C", bpm=120),
        slotted,
    )
    if not slots:
        return slotted

    grid_end = slots[-1].step_16th + 1
    notes = []
    for note in melody.notes:
        start = min(grid_end - 1, _step_for_ms(note.start_ms, slots))
        end = min(grid_end, max(start + 1, _step_for_ms(note.end_ms, slots)))
        notes.append(note.model_copy(update={"start_16th": start, "duration_16ths": end - start}))
    chords = [
        chord.model_copy(update={"start_16th": min(grid_end - 1, _step_for_ms(chord.at_ms, slots))})
        for chord in melody.chords
    ]
    key_changes = [
        change.model_copy(
            update={"start_16th": min(grid_end - 1, _step_for_ms(change.at_ms, slots))}
        )
        for change in melody.key_changes
    ]
    return slotted.model_copy(update={"notes": notes, "chords": chords, "key_changes": key_changes})


def rebar_melody_document(
    melody: MelodyDocument | None,
    calibration: BeatGridCalibration,
    duration_ms: int,
) -> MelodyDocument | None:
    """Rebuild `melody.bars` on `calibration` while preserving millisecond note timings."""
    if melody is None:
        return None
    beats = calibration.beat_times_ms
    if not beats:
        return melody

    downbeats = list(calibration.downbeat_times_ms)
    if not downbeats:
        downbeats = list(build_downbeats(beats, calibration.beats_per_bar, 0))

    intervals = [right - left for left, right in pairwise(beats) if right > left]
    median_period_ms = round(float(median(intervals))) if intervals else max(
        250, round(60_000.0 / max(20, calibration.bpm))
    )

    downbeat_set = set(downbeats)
    bar_groups: list[list[int]] = []
    current_group: list[int] = []
    for beat_ms in beats:
        if beat_ms in downbeat_set and current_group:
            bar_groups.append(current_group)
            current_group = [beat_ms]
        else:
            current_group.append(beat_ms)
    if current_group:
        bar_groups.append(current_group)

    bars: list[MelodyBar] = []
    for index, group in enumerate(bar_groups):
        start_ms = group[0]
        if index + 1 < len(bar_groups):
            end_ms = bar_groups[index + 1][0]
        else:
            last_beat = group[-1]
            proposed_end = last_beat + max(1, median_period_ms)
            end_ms = min(max(last_beat + 1, duration_ms), proposed_end)
            if end_ms <= last_beat:
                end_ms = last_beat + 1
        bars.append(
            MelodyBar(
                start_ms=start_ms,
                end_ms=end_ms,
                beat_times_ms=group,
                leading_rest_beats=0,
                triplet_beats=[],
                review="reviewed",
                start_16th=None,
                end_16th=None,
            )
        )

    coverage_end_ms = melody.coverage_end_ms
    if coverage_end_ms is not None and bars:
        coverage_end_ms = max(coverage_end_ms, bars[-1].end_ms)
        if duration_ms > 0:
            coverage_end_ms = min(max(duration_ms, bars[-1].end_ms), coverage_end_ms)

    # Keep millisecond timings from the decoder; score-grid indices are rebuilt
    # from the calibrated bar anchors so duration underlines stay available.
    payload = melody.model_dump(mode="python")
    payload.update(
        coverage_end_ms=coverage_end_ms,
        notes=[
            note.model_copy(update={"start_16th": None, "duration_16ths": None}).model_dump(
                mode="python"
            )
            for note in melody.notes
        ],
        chords=[
            chord.model_copy(update={"start_16th": None}).model_dump(mode="python")
            for chord in melody.chords
        ],
        key_changes=[
            change.model_copy(update={"start_16th": None}).model_dump(mode="python")
            for change in melody.key_changes
        ],
        bars=[bar.model_dump(mode="python") for bar in bars],
    )
    rebarred = MelodyDocument.model_validate(payload, strict=True)
    return quantize_melody_to_bar_grid(rebarred, duration_ms)
