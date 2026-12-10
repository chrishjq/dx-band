# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Align isolated vocal notes to ASR times, then move accompaniment with vocals."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np

from dxband.models.chord import ChordSegment, ChordTimeline
from dxband.models.melody import MelodyChord, MelodyNote


def notes_from_events(events: dict[str, Any], duration_ms: int) -> list[MelodyNote]:
    notes = []
    for event in events.get("events", []):
        start = round(float(event["time"]) * 1000)
        for value in event.get("values", {}).get("melody") or []:
            end = min(duration_ms, round(float(value["end_time"]) * 1000))
            if 0 <= start < end - 80 and start < duration_ms:
                notes.append(MelodyNote(
                    start_ms=start, end_ms=end, midi=int(value["pitch"]),
                    source="vocals" if int(value["track"]) == 0 else "other",
                    evidence=["sheetsage2"], review="needs_review",
                ))
    return sorted(notes, key=lambda note: (note.start_ms, note.midi))


def compute_vocal_rms_envelope(
    vocals_path: Path, hop_ms: int = 20
) -> tuple[list[float], int]:
    """Decode `vocals_path` and return per-frame RMS energy and hop size in ms."""
    try:
        import av

        container = av.open(str(vocals_path))
        stream = container.streams.audio[0]
        sample_rate = int(stream.rate)
        chunks: list[np.ndarray] = []
        for frame in container.decode(stream):
            arr = frame.to_ndarray()
            if arr.ndim == 2:
                arr = arr.mean(axis=0)
            chunks.append(arr.astype(np.float32))
        container.close()
    except Exception:
        return [], hop_ms
    if not chunks or sample_rate <= 0:
        return [], hop_ms
    audio = np.concatenate(chunks)
    hop_samples = max(1, round(sample_rate * hop_ms / 1000))
    frame_count = len(audio) // hop_samples
    if frame_count <= 0:
        return [], hop_ms
    trimmed = audio[: frame_count * hop_samples].reshape(frame_count, hop_samples)
    rms = np.sqrt(np.mean(trimmed * trimmed, axis=1))
    return [float(value) for value in rms], hop_ms


def _silence_threshold(envelope: Sequence[float]) -> float:
    non_zero = [value for value in envelope if value > 0.0]
    if not non_zero:
        return 0.002
    p90 = float(np.percentile(non_zero, 90))
    return max(0.002, p90 * 0.08)


def is_vocal_silent(
    at_ms: int,
    envelope: Sequence[float],
    hop_ms: int,
    *,
    window_ms: int = 120,
) -> bool:
    """Return True when `envelope` has no vocal energy around `at_ms`."""
    if not envelope or hop_ms <= 0:
        return False
    half = max(0, window_ms // 2)
    start_idx = max(0, (at_ms - half) // hop_ms)
    end_idx = min(len(envelope), (at_ms + half) // hop_ms + 1)
    if start_idx >= end_idx:
        return True
    threshold = _silence_threshold(envelope)
    return max(envelope[start_idx:end_idx]) < threshold


def align_vocals_to_asr(
    notes: list[MelodyNote],
    tokens: list[dict[str, Any]],
    *,
    vocal_envelope: Sequence[float] | None = None,
    hop_ms: int = 20,
) -> tuple[list[MelodyNote], int]:
    """One token may anchor one note; token timestamps are never moved."""
    vocal = [note for note in notes if note.source == "vocals"]
    timed = sorted((token for token in tokens if token.get("token") and
                    token.get("start_s") is not None),
                   key=lambda token: float(token["start_s"]))
    if vocal_envelope:
        timed = [
            token
            for token in timed
            if not is_vocal_silent(
                round(float(token["start_s"]) * 1000), vocal_envelope, hop_ms
            )
        ]
    rows, columns = len(timed), len(vocal)
    if not rows or not columns:
        return vocal, 0
    skip_token, skip_note, limit = 1.1, .18, 750
    previous = [j * skip_note for j in range(columns + 1)]
    actions = [bytearray(columns + 1) for _ in range(rows + 1)]
    for i, token in enumerate(timed, 1):
        current = [previous[0] + skip_token]
        actions[i][0] = 1
        target = round(float(token["start_s"]) * 1000)
        for j, note in enumerate(vocal, 1):
            best, action = previous[j] + skip_token, 1
            if current[j - 1] + skip_note < best:
                best, action = current[j - 1] + skip_note, 2
            distance = abs(target - note.start_ms)
            paired = previous[j - 1] + distance / 1000 if distance <= limit else float("inf")
            if paired <= best:
                best, action = paired, 3
            current.append(best)
            actions[i][j] = action
        previous = current
    anchors = []
    i, j = rows, columns
    while i and j:
        action = actions[i][j]
        if action == 3:
            anchors.append((j - 1, vocal[j - 1].start_ms,
                            round(float(timed[i - 1]["start_s"]) * 1000)))
            i -= 1
            j -= 1
        elif action == 2:
            j -= 1
        else:
            i -= 1
    anchors.reverse()
    starts = []
    right = 0
    for index, note in enumerate(vocal):
        while right < len(anchors) and anchors[right][0] < index:
            right += 1
        after = anchors[right] if right < len(anchors) else None
        before = anchors[right - 1] if right else None
        if after is not None and after[0] == index:
            start = after[2]
        elif before and after and 0 < after[1] - before[1] <= 3000:
            fraction = (note.start_ms - before[1]) / (after[1] - before[1])
            start = round(note.start_ms + (1 - fraction) * (before[2] - before[1]) +
                          fraction * (after[2] - after[1]))
        else:
            near = min((item for item in (before, after) if item),
                       key=lambda item: abs(note.start_ms - item[1]), default=None)
            start = note.start_ms + (near[2] - near[1]) if near and abs(
                note.start_ms - near[1]) <= 1200 else note.start_ms
        starts.append(max(0, start))
    result = []
    for index, note in enumerate(vocal):
        start = starts[index]
        end = start + max(50, note.end_ms - note.start_ms)
        if index + 1 < len(starts) and starts[index + 1] > start:
            end = min(end, starts[index + 1])
        result.append(note.model_copy(update={"start_ms": start, "end_ms": end}))
    return result, len(anchors)


def repair_vocal_drift_with_envelope(
    notes: list[MelodyNote],
    envelope: Sequence[float],
    hop_ms: int,
    duration_ms: int,
) -> list[MelodyNote]:
    """Shift drifted vocal phrases back onto `envelope` via cross-correlation."""
    if not notes or not envelope or hop_ms <= 0:
        return notes
    env = np.asarray(envelope, dtype=np.float32)
    vocal_indices = [idx for idx, note in enumerate(notes) if note.source == "vocals"]
    if len(vocal_indices) < 4:
        return notes
    vocal_notes = [notes[idx] for idx in vocal_indices]
    phrases = _phrases(vocal_notes)
    max_lag_frames = max(1, 1600 // hop_ms)
    min_shift_ms = 240
    updated_vocal = list(vocal_notes)

    for p_idx, phrase in enumerate(phrases):
        if len(phrase) < 4:
            continue
        first_idx = phrase[0][0]
        p_start_ms = phrase[0][1].start_ms
        p_end_ms = max(n.end_ms for _, n in phrase)
        f0 = max(0, p_start_ms // hop_ms)
        f1 = min(len(env), p_end_ms // hop_ms + 1)
        if f1 - f0 < 10:
            continue
        mask = np.zeros(f1 - f0, dtype=np.float32)
        for _, note in phrase:
            n0 = max(0, note.start_ms // hop_ms - f0)
            n1 = min(len(mask), max(n0 + 1, note.end_ms // hop_ms - f0))
            mask[n0:n1] = 1.0
        mask_centered = mask - mask.mean()
        mask_norm = float(np.linalg.norm(mask_centered))
        if mask_norm <= 1e-6:
            continue

        def corr_at(
            lag_frames: int,
            *,
            f0: int = f0,
            f1: int = f1,
            mask_c: np.ndarray = mask_centered,
            mask_n: float = mask_norm,
        ) -> float:
            j0 = f0 + lag_frames
            j1 = f1 + lag_frames
            if j0 < 0 or j1 > len(env):
                return -1.0
            seg = env[j0:j1]
            seg_c = seg - seg.mean()
            seg_norm = float(np.linalg.norm(seg_c))
            if seg_norm <= 1e-6:
                return -1.0
            return float(np.dot(mask_c, seg_c) / (mask_n * seg_norm))

        zero_corr = corr_at(0)
        best_lag = 0
        best_corr = zero_corr
        for lag in range(-max_lag_frames, max_lag_frames + 1):
            c = corr_at(lag)
            if c > best_corr:
                best_corr = c
                best_lag = lag
        shift_ms = best_lag * hop_ms
        if abs(shift_ms) < min_shift_ms or best_corr < 0.40 or best_corr - zero_corr < 0.15:
            continue

        min_allowed_start = (
            updated_vocal[first_idx - 1].end_ms if p_idx > 0 and first_idx > 0 else 0
        )
        max_allowed_end = (
            phrases[p_idx + 1][0][1].start_ms
            if p_idx + 1 < len(phrases)
            else duration_ms
        )
        if p_start_ms + shift_ms < min_allowed_start:
            shift_ms = min_allowed_start - p_start_ms
        if p_end_ms + shift_ms > max_allowed_end:
            shift_ms = max_allowed_end - p_end_ms
        if abs(shift_ms) < min_shift_ms:
            continue
        for local_idx, note in phrase:
            new_start = max(0, min(duration_ms - 1, note.start_ms + shift_ms))
            new_end = max(new_start + 1, min(duration_ms, note.end_ms + shift_ms))
            updated_vocal[local_idx] = note.model_copy(
                update={"start_ms": new_start, "end_ms": new_end}
            )

    result = list(notes)
    for orig_idx, new_note in zip(vocal_indices, updated_vocal, strict=True):
        result[orig_idx] = new_note
    return sorted(result, key=lambda note: (note.start_ms, note.midi))


def _phrases(notes: list[MelodyNote]) -> list[list[tuple[int, MelodyNote]]]:
    phrases: list[list[tuple[int, MelodyNote]]] = []
    for index, note in enumerate(notes):
        if not phrases or note.start_ms - max(n.end_ms for _, n in phrases[-1]) > 900:
            phrases.append([])
        phrases[-1].append((index, note))
    return phrases


def align_other_to_vocals(
    original_vocals: list[MelodyNote], original_other: list[MelodyNote],
    solo_raw: list[MelodyNote], solo_aligned: list[MelodyNote],
    bar_boundaries: list[int],
) -> list[MelodyNote]:
    """Use phrase endpoints for instrumental gaps and reliable local offsets elsewhere."""
    orange = sorted(original_vocals, key=lambda note: note.start_ms)
    raw = sorted(solo_raw, key=lambda note: note.start_ms)
    aligned = sorted(solo_aligned, key=lambda note: note.start_ms)
    if len(raw) != len(aligned):
        raise ValueError("纯人声音符校准前后数量不一致")
    orange_phrases, raw_phrases = _phrases(orange), _phrases(raw)
    matches: dict[int, list[tuple[int, MelodyNote]]] = {}
    previous_target = -1
    for source_index, source in enumerate(orange_phrases):
        candidates = []
        for target_index, target in enumerate(raw_phrases):
            if target_index <= previous_target:
                continue
            ratio = len(target) / len(source)
            prefix = min(3, len(source), len(target))
            pitch_agreement = sum(source[i][1].midi == target[i][1].midi
                                  for i in range(prefix))
            delta = abs(source[0][1].start_ms - target[0][1].start_ms)
            if delta > 1600 or not .7 <= ratio <= 1.4 or pitch_agreement < min(2, prefix):
                continue
            score = delta + 80 * abs(len(source) - len(target)) + 50 * abs(
                source[-1][1].end_ms - target[-1][1].end_ms) / 1000
            candidates.append((score, target_index))
        if candidates:
            previous_target = min(candidates)[1]
            matches[source_index] = raw_phrases[previous_target]
    gaps = []
    for index, (prior, following) in enumerate(pairwise(orange_phrases)):
        before, after = matches.get(index), matches.get(index + 1)
        if not before or not after:
            continue
        raw_start = prior[-1][1].end_ms
        raw_end = following[0][1].start_ms
        target_start = solo_aligned[before[-1][0]].end_ms
        target_end = solo_aligned[after[0][0]].start_ms
        length = raw_end - raw_start
        ratio = (target_end - target_start) / length if length else 0
        if length > 450 and target_end - target_start > 300 and .7 <= ratio <= 1.4:
            gaps.append((raw_start, raw_end, target_start, ratio))
    anchors = _local_vocal_anchors(orange, aligned, bar_boundaries)

    result = []
    for note in original_other:
        gap = next((item for item in gaps if item[0] <= note.start_ms < item[1]), None)
        if gap:
            source_start, _, target_start, ratio = gap
            start = round(target_start + (note.start_ms - source_start) * ratio)
            end = round(target_start + (note.end_ms - source_start) * ratio)
        else:
            offset = _interpolate_shift(anchors, note.start_ms)
            start, end = note.start_ms + offset, note.end_ms + offset
        result.append(note.model_copy(update={"start_ms": max(0, start),
                                       "end_ms": max(max(0, start) + 1, end)}))
    return result


def _local_vocal_anchors(
    original_vocals: list[MelodyNote],
    aligned_vocals: list[MelodyNote],
    bar_boundaries: list[int],
) -> list[tuple[float, float]]:
    anchors: list[tuple[float, float]] = []
    for start, end in pairwise(bar_boundaries):
        sources = [note for note in original_vocals if start <= note.start_ms < end]
        targets = [note for note in aligned_vocals if start <= note.start_ms < end]
        pairs = [
            (left, right)
            for left in sources
            for right in targets
            if left.midi == right.midi and abs(left.start_ms - right.start_ms) <= 900
        ]
        offsets = [right.start_ms - left.start_ms for left, right in pairs]
        if len(sources) >= 2 and len(targets) >= 2 and offsets:
            center = median(offsets)
            inliers = [item for item in offsets if abs(item - center) <= 220]
            if len(inliers) >= 2 and abs(median(inliers)) <= 450:
                anchors.append(((start + end) / 2, median(inliers)))
    return anchors


def _interpolate_shift(anchors: list[tuple[float, float]], time: int) -> int:
    if not anchors:
        return 0
    before = [item for item in anchors if item[0] <= time]
    after = [item for item in anchors if item[0] > time]
    if before and after:
        left, right = before[-1], after[0]
        fraction = (time - left[0]) / (right[0] - left[0])
        return round(left[1] + fraction * (right[1] - left[1]))
    return round((before[-1] if before else after[0])[1])


def align_chords_to_vocals(
    original_vocals: list[MelodyNote],
    chords: list[MelodyChord],
    solo_aligned: list[MelodyNote],
    bar_boundaries: list[int],
    duration_ms: int,
) -> list[MelodyChord]:
    """Keep score chords synchronized with locally realigned vocals."""
    if not chords:
        return []
    anchors = _local_vocal_anchors(
        sorted(original_vocals, key=lambda note: note.start_ms),
        sorted(solo_aligned, key=lambda note: note.start_ms),
        bar_boundaries,
    )
    if not anchors:
        return chords
    shifted: list[MelodyChord] = []
    for chord in chords:
        offset = _interpolate_shift(anchors, chord.at_ms)
        at_ms = max(0, min(duration_ms - 1, chord.at_ms + offset))
        shifted.append(chord.model_copy(update={"at_ms": at_ms}))
    return sorted(shifted, key=lambda item: item.at_ms)


def align_chord_timeline_to_vocals(
    original_vocals: list[MelodyNote],
    timeline: ChordTimeline,
    solo_aligned: list[MelodyNote],
    bar_boundaries: list[int],
    duration_ms: int,
) -> ChordTimeline:
    """Apply the same local vocal time shift to package chord segments."""
    if not timeline.segments:
        return timeline
    anchors = _local_vocal_anchors(
        sorted(original_vocals, key=lambda note: note.start_ms),
        sorted(solo_aligned, key=lambda note: note.start_ms),
        bar_boundaries,
    )
    if not anchors:
        return timeline
    segments: list[ChordSegment] = []
    for segment in timeline.segments:
        start = max(0, min(duration_ms - 1, segment.start_ms + _interpolate_shift(anchors, segment.start_ms)))
        end = max(start + 1, min(duration_ms, segment.end_ms + _interpolate_shift(anchors, segment.end_ms)))
        if segments and start < segments[-1].end_ms:
            prev = segments[-1]
            if start <= prev.start_ms:
                continue
            segments[-1] = prev.model_copy(update={"end_ms": start})
        segments.append(segment.model_copy(update={"start_ms": start, "end_ms": end}))
    return timeline.model_copy(update={"segments": segments})
