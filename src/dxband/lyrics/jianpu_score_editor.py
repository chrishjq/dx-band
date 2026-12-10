# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Pure-Python domain model for the jianpu chord & lyric score editor."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from dxband.analysis.beat_calibration import quantize_melody_to_bar_grid
from dxband.analysis.chord_notation import (
    chord_for_mode,
    chord_from_mode,
    degree_reference_offset,
)
from dxband.lyrics.character_timing import character_timestamp, is_title_metadata_line
from dxband.lyrics.instrumental_markers import instrumental_marker_label
from dxband.models.chord import ChordSegment, ChordTimeline
from dxband.models.lyric import LyricLine, LyricsDocument, WordTiming
from dxband.models.melody import MelodyChord, MelodyDocument

_MUSICAL_MAJOR_NAMES = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_MUSICAL_MINOR_NAMES = (
    "Cm",
    "C#m",
    "Dm",
    "Ebm",
    "Em",
    "Fm",
    "F#m",
    "Gm",
    "G#m",
    "Am",
    "Bbm",
    "Bm",
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")


@dataclass(slots=True)
class EditorNoteSlot:
    """One sequential note or rest ('0') slot in the jianpu score."""

    slot_index: int
    bar_index: int
    beat_index: int
    kind: Literal["note", "rest"]
    at_ms: int
    end_ms: int
    start_16th: int | None
    duration_16ths: int
    midi: int | None = None
    melody_note_index: int | None = None
    melody_key: int | None = None
    melody_tonic_midi: int | None = None
    tie_id: int | None = None
    tie_in: bool = False
    tie_out: bool = False
    review: str = "candidate"


@dataclass(slots=True)
class EditorBeat:
    """One beat cell in a measure, holding an optional chord slot and note slots."""

    beat_index: int
    bar_index: int
    beat_in_bar: int
    at_ms: int
    end_ms: int
    start_16th: int | None
    chord: str | None = None
    triplet: bool = False
    rest_beat: bool = False
    slot_indices: list[int] = field(default_factory=list)


@dataclass(slots=True)
class EditorBar:
    """One measure in the score."""

    bar_index: int
    start_ms: int
    end_ms: int
    section: str = ""
    meter: str | None = None
    beat_indices: list[int] = field(default_factory=list)


@dataclass(slots=True)
class EditorLyricUnit:
    """A lyric character (Chinese) or word (English) anchored to a note/rest slot."""

    unit_id: str
    slot_index: int
    text: str
    line_id: str
    char_indices: tuple[int, ...]
    is_english: bool


@dataclass(frozen=True, slots=True)
class _EditorSnapshot:
    chords: tuple[str | None, ...]
    lyric_slots: tuple[tuple[str, int], ...]


def _octave_shift_for_vocals(document: MelodyDocument, base_tonic_midi: int) -> int:
    vocal_midis = [note.midi for note in document.notes if note.source == "vocals"]
    if len(vocal_midis) < 8:
        return 0

    def total_dots(tonic: int) -> int:
        return sum(abs((midi - tonic) // 12) for midi in vocal_midis)

    base_dots = total_dots(base_tonic_midi)
    if base_dots == 0:
        return 0
    best_shift = 0
    best_dots = base_dots
    for shift in (12, -12):
        dots = total_dots(base_tonic_midi + shift)
        if dots < best_dots and dots <= base_dots * 0.85:
            best_dots = dots
            best_shift = shift
    return best_shift


def _numbered_tonic_midi(
    document: MelodyDocument, original_key: str, raw_tonic_midi: int
) -> int:
    base = raw_tonic_midi + (degree_reference_offset(original_key) or 0)
    return base + _octave_shift_for_vocals(document, base)


def _raw_tonic_at(document: MelodyDocument, at_ms: int, step: int | None) -> int:
    tonic = document.tonic_midi
    for change in document.key_changes:
        if step is not None and change.start_16th is not None:
            if change.start_16th > step:
                break
        elif change.at_ms > at_ms:
            break
        tonic = change.tonic_midi
    return tonic


def _key_for_raw_tonic(original_key: str, raw_tonic_midi: int) -> str:
    is_minor = bool(re.search(r"(?:m|min)$", original_key.strip()))
    if is_minor:
        return _MUSICAL_MINOR_NAMES[raw_tonic_midi % 12]
    return _MUSICAL_MAJOR_NAMES[raw_tonic_midi % 12]


def _key_at(
    document: MelodyDocument, original_key: str, at_ms: int, step: int | None
) -> str:
    if not document.key_changes:
        return original_key
    raw_tonic = _raw_tonic_at(document, at_ms, step)
    if raw_tonic == document.tonic_midi:
        return original_key
    return _key_for_raw_tonic(original_key, raw_tonic)


def _chord_changes(events: Sequence[Any]) -> list[Any]:
    visible: list[Any] = []
    previous: str | None = None
    for event in events:
        chord = event.chord
        if chord == "N":
            previous = None
        elif chord != previous:
            visible.append(event)
            previous = chord
    return visible


def _is_english_line(line: LyricLine, language: str) -> bool:
    if _CJK_RE.search(line.text):
        return False
    if language.lower().startswith("en"):
        return True
    return bool(re.search(r"[A-Za-z]", line.text))


class JianpuScoreEditorState:
    """Mutable editor state with undo/redo and validated document export."""

    def __init__(
        self,
        *,
        melody: MelodyDocument,
        timeline: ChordTimeline,
        lyrics: LyricsDocument,
        original_key: str,
        duration_ms: int,
        melody_tonic_midi: int,
        bars: list[EditorBar],
        beats: list[EditorBeat],
        slots: list[EditorNoteSlot],
        lyric_units: list[EditorLyricUnit],
        managed_line_ids: set[str],
    ) -> None:
        self.melody = melody
        self.timeline = timeline
        self.lyrics = lyrics
        self.original_key = original_key
        self.duration_ms = duration_ms
        self.melody_tonic_midi = melody_tonic_midi
        self.bars = bars
        self.beats = beats
        self.slots = slots
        self.lyric_units = lyric_units
        self.managed_line_ids = managed_line_ids
        self._undo_stack: list[_EditorSnapshot] = []
        self._redo_stack: list[_EditorSnapshot] = []

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def _capture_snapshot(self) -> _EditorSnapshot:
        return _EditorSnapshot(
            chords=tuple(beat.chord for beat in self.beats),
            lyric_slots=tuple((unit.unit_id, unit.slot_index) for unit in self.lyric_units),
        )

    def _restore_snapshot(self, snapshot: _EditorSnapshot) -> None:
        for beat, chord in zip(self.beats, snapshot.chords, strict=True):
            beat.chord = chord
        slot_by_id = dict(snapshot.lyric_slots)
        for unit in self.lyric_units:
            if unit.unit_id in slot_by_id:
                unit.slot_index = slot_by_id[unit.unit_id]
        self._sort_lyric_units()

    def _sort_lyric_units(self) -> None:
        line_order = {line.id: index for index, line in enumerate(self.lyrics.lines)}
        self.lyric_units.sort(
            key=lambda unit: (
                unit.slot_index,
                line_order.get(unit.line_id, 0),
                unit.char_indices[0] if unit.char_indices else 0,
            )
        )

    def set_beat_chord(
        self, beat_index: int, raw_label: str, mode: str
    ) -> tuple[bool, str]:
        if not 0 <= beat_index < len(self.beats):
            return False, "拍位索引无效"
        trimmed = raw_label.strip()
        beat = self.beats[beat_index]
        if not trimmed:
            if beat.chord is None:
                return True, ""
            self._undo_stack.append(self._capture_snapshot())
            self._redo_stack.clear()
            beat.chord = None
            return True, "已删除和弦"
        beat_key = _key_at(self.melody, self.original_key, beat.at_ms, beat.start_16th)
        try:
            canonical = chord_from_mode(trimmed, beat_key, mode)
        except ValueError as exc:
            return False, str(exc)
        if canonical == beat.chord:
            return True, ""
        self._undo_stack.append(self._capture_snapshot())
        self._redo_stack.clear()
        beat.chord = canonical
        return True, "已更新和弦"

    def move_chord(self, from_beat: int, to_beat: int) -> tuple[bool, str]:
        if not (0 <= from_beat < len(self.beats) and 0 <= to_beat < len(self.beats)):
            return False, "拍位索引无效"
        if from_beat == to_beat:
            return True, ""
        source = self.beats[from_beat]
        target = self.beats[to_beat]
        if source.chord is None:
            return False, "原拍位没有和弦"
        if target.chord is not None:
            return False, "目标拍位已有和弦，不能覆盖"
        self._undo_stack.append(self._capture_snapshot())
        self._redo_stack.clear()
        target.chord = source.chord
        source.chord = None
        return True, "已移动和弦"

    def shift_lyrics(self, unit_ids: Sequence[str], delta_slots: int) -> tuple[bool, str]:
        if not unit_ids or delta_slots == 0:
            return True, ""
        selected_set = set(unit_ids)
        unit_by_id = {unit.unit_id: unit for unit in self.lyric_units}
        selected_units = [unit_by_id[uid] for uid in unit_ids if uid in unit_by_id]
        if len(selected_units) != len(selected_set):
            return False, "选中的歌词无效"
        note_slots = [slot.slot_index for slot in self.slots if slot.kind == "note"]
        if not note_slots:
            return False, "没有可对齐的音符"
        note_pos_by_slot = {slot_idx: pos for pos, slot_idx in enumerate(note_slots)}
        occupied_unselected = {
            unit.slot_index
            for unit in self.lyric_units
            if unit.unit_id not in selected_set
        }
        new_slots: list[tuple[EditorLyricUnit, int]] = []
        for unit in selected_units:
            if unit.slot_index in note_pos_by_slot:
                target_pos = note_pos_by_slot[unit.slot_index] + delta_slots
            elif delta_slots > 0:
                target_pos = bisect_right(note_slots, unit.slot_index) + delta_slots - 1
            else:
                target_pos = bisect_left(note_slots, unit.slot_index) + delta_slots
            if not 0 <= target_pos < len(note_slots):
                return False, "已到达乐谱边界，无法继续移动"
            target_slot = note_slots[target_pos]
            if target_slot in occupied_unselected:
                return False, "目标位置已有歌词，不能覆盖"
            new_slots.append((unit, target_slot))
        self._undo_stack.append(self._capture_snapshot())
        self._redo_stack.clear()
        for unit, target_slot in new_slots:
            unit.slot_index = target_slot
        self._sort_lyric_units()
        return True, "已移动歌词"

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append(self._capture_snapshot())
        self._restore_snapshot(self._undo_stack.pop())
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append(self._capture_snapshot())
        self._restore_snapshot(self._redo_stack.pop())
        return True

    def to_payload(self, mode: str) -> dict[str, Any]:
        slot_by_index = {slot.slot_index: slot for slot in self.slots}
        beats_payload: list[dict[str, Any]] = []
        for beat in self.beats:
            beat_key = _key_at(self.melody, self.original_key, beat.at_ms, beat.start_16th)
            chord_label = ""
            if beat.chord is not None:
                try:
                    chord_label = chord_for_mode(beat.chord, beat_key, mode)
                except ValueError:
                    chord_label = beat.chord
            beat_slots = []
            for slot_idx in beat.slot_indices:
                slot = slot_by_index[slot_idx]
                beat_slots.append(
                    {
                        "slot_index": slot.slot_index,
                        "kind": slot.kind,
                        "at_ms": slot.at_ms,
                        "end_ms": slot.end_ms,
                        "start_16th": slot.start_16th,
                        "duration_16ths": slot.duration_16ths,
                        "midi": slot.midi,
                        "melody_key": slot.melody_key,
                        "melody_tonic_midi": slot.melody_tonic_midi,
                        "tie_id": slot.tie_id,
                        "tie_in": slot.tie_in,
                        "tie_out": slot.tie_out,
                        "review": slot.review,
                    }
                )
            beats_payload.append(
                {
                    "beat_index": beat.beat_index,
                    "bar_index": beat.bar_index,
                    "beat_in_bar": beat.beat_in_bar,
                    "at_ms": beat.at_ms,
                    "end_ms": beat.end_ms,
                    "start_16th": beat.start_16th,
                    "has_chord": beat.chord is not None,
                    "chord_label": chord_label,
                    "triplet": beat.triplet,
                    "rest_beat": beat.rest_beat,
                    "slots": beat_slots,
                }
            )
        bars_payload = [
            {
                "bar_index": bar.bar_index,
                "start_ms": bar.start_ms,
                "end_ms": bar.end_ms,
                "section": bar.section,
                "meter": bar.meter,
                "beat_indices": list(bar.beat_indices),
            }
            for bar in self.bars
        ]
        lyric_payload = [
            {
                "unit_id": unit.unit_id,
                "slot_index": unit.slot_index,
                "text": unit.text,
                "line_id": unit.line_id,
                "char_indices": list(unit.char_indices),
                "is_english": unit.is_english,
            }
            for unit in self.lyric_units
        ]
        return {
            "original_key": self.original_key,
            "mode": mode,
            "melody_key": self.melody_tonic_midi % 12,
            "melody_tonic_midi": self.melody_tonic_midi,
            "can_undo": self.can_undo,
            "can_redo": self.can_redo,
            "bars": bars_payload,
            "beats": beats_payload,
            "lyric_units": lyric_payload,
        }

    def export_documents(self) -> tuple[ChordTimeline, MelodyDocument, LyricsDocument]:
        chord_beats = [beat for beat in self.beats if beat.chord is not None]
        segments: list[ChordSegment] = []
        for idx, beat in enumerate(chord_beats):
            assert beat.chord is not None
            start_ms = max(0, min(beat.at_ms, self.duration_ms - 1))
            if segments and start_ms < segments[-1].end_ms:
                start_ms = segments[-1].end_ms
            if start_ms >= self.duration_ms:
                break
            next_start = (
                chord_beats[idx + 1].at_ms if idx + 1 < len(chord_beats) else self.duration_ms
            )
            end_ms = min(self.duration_ms, max(start_ms + 1, next_start))
            if end_ms <= start_ms:
                continue
            segments.append(
                ChordSegment(start_ms=start_ms, end_ms=end_ms, chord=beat.chord)
            )
        timeline = ChordTimeline(segments=segments)

        coverage_end = self.melody.coverage_end_ms
        melody_chords: list[MelodyChord] = []
        for beat in chord_beats:
            assert beat.chord is not None
            at_ms = max(0, beat.at_ms)
            if coverage_end is not None and at_ms > coverage_end:
                coverage_end = at_ms
            melody_chords.append(
                MelodyChord(at_ms=at_ms, chord=beat.chord, start_16th=beat.start_16th)
            )

        updated_notes = [
            note.model_copy(
                update={"lyric_line_id": None, "lyric_character_index": None}
            )
            if note.lyric_line_id in self.managed_line_ids
            else note
            for note in self.melody.notes
        ]
        slot_by_index = {slot.slot_index: slot for slot in self.slots}
        for unit in self.lyric_units:
            slot = slot_by_index.get(unit.slot_index)
            if (
                slot is None
                or slot.kind != "note"
                or slot.melody_note_index is None
                or not unit.char_indices
            ):
                continue
            note = updated_notes[slot.melody_note_index]
            updated_notes[slot.melody_note_index] = note.model_copy(
                update={
                    "lyric_line_id": unit.line_id,
                    "lyric_character_index": unit.char_indices[0],
                }
            )
        melody = self.melody.model_copy(
            update={
                "chords": melody_chords,
                "notes": updated_notes,
                "coverage_end_ms": coverage_end,
            }
        )

        units_by_line: dict[str, list[EditorLyricUnit]] = {}
        for unit in self.lyric_units:
            units_by_line.setdefault(unit.line_id, []).append(unit)

        new_lines: list[LyricLine] = []
        for line in self.lyrics.lines:
            line_units = units_by_line.get(line.id)
            if not line_units:
                new_lines.append(line)
                continue
            ordered_units = sorted(
                line_units,
                key=lambda item: item.char_indices[0] if item.char_indices else 0,
            )
            words: list[WordTiming] = []
            cursor_ms = 0
            for unit in ordered_units:
                slot = slot_by_index[unit.slot_index]
                w_start = max(cursor_ms, min(slot.at_ms, self.duration_ms - 1))
                w_end = max(w_start + 1, min(slot.end_ms, self.duration_ms))
                if w_end <= w_start:
                    w_start = max(0, self.duration_ms - 1)
                    w_end = self.duration_ms
                words.append(WordTiming(text=unit.text, start_ms=w_start, end_ms=w_end))
                cursor_ms = w_end
            line_start = words[0].start_ms
            line_end = max(words[-1].end_ms, line_start + 1)
            new_lines.append(
                line.model_copy(
                    update={
                        "start_ms": line_start,
                        "end_ms": line_end,
                        "words": words,
                    }
                )
            )

        # Enforce strictly ordered, non-overlapping lines so LyricsDocument validates.
        for index in range(1, len(new_lines)):
            prev = new_lines[index - 1]
            curr = new_lines[index]
            if curr.start_ms < prev.end_ms:
                clamped_prev_end = max(prev.start_ms + 1, curr.start_ms)
                if clamped_prev_end < prev.end_ms:
                    adjusted_words = [
                        word.model_copy(
                            update={
                                "start_ms": min(word.start_ms, clamped_prev_end - 1),
                                "end_ms": min(word.end_ms, clamped_prev_end),
                            }
                        )
                        for word in prev.words
                        if word.start_ms < clamped_prev_end
                    ]
                    new_lines[index - 1] = prev.model_copy(
                        update={"end_ms": clamped_prev_end, "words": adjusted_words}
                    )
                prev = new_lines[index - 1]
                if curr.start_ms < prev.end_ms:
                    shift = prev.end_ms - curr.start_ms
                    shifted_words = [
                        word.model_copy(
                            update={
                                "start_ms": min(
                                    word.start_ms + shift, max(prev.end_ms, self.duration_ms - 1)
                                ),
                                "end_ms": min(
                                    max(word.end_ms + shift, word.start_ms + shift + 1),
                                    self.duration_ms,
                                ),
                            }
                        )
                        for word in curr.words
                    ]
                    new_end = max(
                        prev.end_ms + 1,
                        shifted_words[-1].end_ms if shifted_words else curr.end_ms + shift,
                    )
                    new_lines[index] = curr.model_copy(
                        update={
                            "start_ms": prev.end_ms,
                            "end_ms": min(new_end, max(prev.end_ms + 1, self.duration_ms)),
                            "words": shifted_words,
                        }
                    )

        timing_mode: Literal["line", "word"] = (
            "word" if all(line.words for line in new_lines) else "line"
        )
        lyrics = self.lyrics.model_copy(
            update={"timing_mode": timing_mode, "lines": new_lines}
        )
        return timeline, melody, lyrics


def build_jianpu_editor_state(
    melody: MelodyDocument,
    timeline: ChordTimeline,
    lyrics: LyricsDocument,
    original_key: str,
    duration_ms: int,
) -> JianpuScoreEditorState:
    """Build an editable jianpu score state from melody, chords, and lyrics."""
    if (
        melody.notes
        and melody.bars
        and all(bar.start_16th is None for bar in melody.bars)
        and all(note.start_16th is None for note in melody.notes)
    ):
        melody = quantize_melody_to_bar_grid(melody, duration_ms)

    melody_tonic_midi = _numbered_tonic_midi(melody, original_key, melody.tonic_midi)

    bars: list[EditorBar] = []
    beats: list[EditorBeat] = []
    previous_meter: str | None = None
    for bar_index, bar in enumerate(melody.bars):
        score_span = (
            bar.end_16th - bar.start_16th
            if bar.start_16th is not None and bar.end_16th is not None
            else None
        )
        if score_span is None:
            actual_meter = f"{len(bar.beat_times_ms) + bar.leading_rest_beats}/4"
        elif score_span % 4 == 0:
            actual_meter = f"{score_span // 4}/4"
        elif score_span % 2 == 0:
            actual_meter = f"{score_span // 2}/8"
        else:
            actual_meter = f"{score_span}/16"
        meter = (
            actual_meter
            if previous_meter is not None and actual_meter != previous_meter
            else None
        )
        previous_meter = actual_meter

        beat_starts = list(bar.beat_times_ms)
        if bar.leading_rest_beats:
            interval = (
                beat_starts[1] - beat_starts[0]
                if len(beat_starts) > 1
                else bar.end_ms - beat_starts[0]
            )
            beat_starts = [
                max(0, beat_starts[0] - interval * idx)
                for idx in range(bar.leading_rest_beats, 0, -1)
            ] + beat_starts

        bar_beat_indices: list[int] = []
        for local_idx, start in enumerate(beat_starts):
            end = beat_starts[local_idx + 1] if local_idx + 1 < len(beat_starts) else bar.end_ms
            beat_index = len(beats)
            bar_beat_indices.append(beat_index)
            beats.append(
                EditorBeat(
                    beat_index=beat_index,
                    bar_index=bar_index,
                    beat_in_bar=local_idx,
                    at_ms=start,
                    end_ms=max(start + 1, end),
                    start_16th=(
                        bar.start_16th + 4 * local_idx if bar.start_16th is not None else None
                    ),
                    triplet=(local_idx - bar.leading_rest_beats) in bar.triplet_beats,
                    rest_beat=local_idx < bar.leading_rest_beats,
                )
            )
        bars.append(
            EditorBar(
                bar_index=bar_index,
                start_ms=bar.start_ms,
                end_ms=bar.end_ms,
                section=bar.section_label,
                meter=meter,
                beat_indices=bar_beat_indices,
            )
        )

    # Map chords onto beats
    beat_times = [beat.at_ms for beat in beats]
    scored_beats = [
        (beat.start_16th, beat.beat_index)
        for beat in beats
        if beat.start_16th is not None
    ]
    score_steps = [step for step, _ in scored_beats]
    score_times_by_step = {step: beats[idx].at_ms for step, idx in scored_beats}

    display_model_chords = _chord_changes(melody.chords)
    positioned_chords = [c for c in display_model_chords if c.start_16th is not None]
    if positioned_chords and score_steps and len(score_steps) == len(beats):
        for m_chord in positioned_chords:
            assert m_chord.start_16th is not None
            pos = bisect_right(score_steps, m_chord.start_16th) - 1
            if 0 <= pos < len(beats):
                beats[scored_beats[pos][1]].chord = m_chord.chord
    else:
        for seg in _chord_changes(timeline.segments):
            if seg.chord == "N" or not beat_times:
                continue
            if beat_times[0] - 120 <= seg.start_ms < (bars[-1].end_ms if bars else duration_ms):
                target = max(
                    0,
                    min(len(beat_times) - 1, bisect_right(beat_times, seg.start_ms + 120) - 1),
                )
                if beats[target].chord is None:
                    beats[target].chord = seg.chord

    # Deduplicate adjacent identical chords across beats
    last_chord: str | None = None
    for beat in beats:
        if beat.chord is None:
            continue
        if beat.chord == last_chord:
            beat.chord = None
        else:
            last_chord = beat.chord

    # Populate EditorNoteSlots inside each beat
    best_by_step: dict[int, tuple[int, Any]] = {}
    for index, note in enumerate(melody.notes):
        if note.start_16th is None or note.duration_16ths is None:
            continue
        existing = best_by_step.get(note.start_16th)
        if existing is None:
            best_by_step[note.start_16th] = (index, note)
            continue
        _, prev = existing
        note_prio = (
            note.lyric_line_id is not None,
            note.source == "vocals",
            note.duration_16ths,
            note.end_ms - note.start_ms,
        )
        prev_prio = (
            prev.lyric_line_id is not None,
            prev.source == "vocals",
            prev.duration_16ths,
            prev.end_ms - prev.start_ms,
        )
        if note_prio >= prev_prio:
            best_by_step[note.start_16th] = (index, note)
    deduped_indices = {index for index, _ in best_by_step.values()}
    grid_notes = sorted((step, idx, n) for step, (idx, n) in best_by_step.items())

    occupied_notes: list[tuple[int, int]] = []
    effective_durations: dict[int, int] = {}
    for pos, (step, idx, note) in enumerate(grid_notes):
        dur = int(note.duration_16ths)
        if pos + 1 < len(grid_notes):
            next_step = grid_notes[pos + 1][0]
            dur = min(dur, next_step - step)
        effective_durations[idx] = dur
        if dur > 0:
            occupied_notes.append((step, step + dur))

    bar_boundaries = {
        bar.start_16th: bar.start_ms
        for bar in melody.bars[1:]
        if bar.start_16th is not None
    }
    key_boundaries = [
        change.start_16th for change in melody.key_changes if change.start_16th is not None
    ]

    beat_raw_notes: list[list[dict[str, Any]]] = [[] for _ in beats]
    for note_index, note in enumerate(melody.notes):
        if (
            note.start_16th is not None
            and note.duration_16ths is not None
            and note_index not in deduped_indices
        ):
            continue
        dur_16ths = effective_durations.get(note_index, note.duration_16ths)
        if dur_16ths is not None and dur_16ths <= 0:
            continue
        anchor = note.start_ms if note.source == "vocals" else (note.display_ms or note.start_ms)
        if not beat_times:
            continue
        positions = [note.start_16th] if note.start_16th is not None else []
        if note.start_16th is not None and dur_16ths is not None:
            positions.extend(
                step
                for step in sorted(bar_boundaries)
                if note.start_16th < step < note.start_16th + dur_16ths
            )
            positions.extend(
                step
                for step in key_boundaries
                if note.start_16th < step < note.start_16th + dur_16ths
            )
            note_end = note.start_16th + dur_16ths
            if note.start_16th not in score_times_by_step or (
                note_end not in score_times_by_step and dur_16ths > 4
            ):
                positions.extend(
                    step for step in score_steps if note.start_16th < step < note_end
                )
            positions = sorted(set(positions))
        for part, part_step in enumerate(positions or [None]):
            if part_step is not None and score_steps:
                score_idx = max(0, bisect_right(score_steps, part_step) - 1)
                beat_idx = scored_beats[score_idx][1]
            else:
                beat_idx = max(0, min(len(beat_times) - 1, bisect_right(beat_times, anchor) - 1))
                if beat_idx + 1 < len(beat_times) and beat_times[beat_idx + 1] - anchor <= 80:
                    beat_idx += 1
            seg_end_step = (
                positions[part + 1]
                if part_step is not None and part + 1 < len(positions)
                else (
                    note.start_16th + dur_16ths
                    if (
                        part_step is not None
                        and note.start_16th is not None
                        and dur_16ths is not None
                    )
                    else None
                )
            )
            at_ms = (
                note.start_ms
                if part == 0 or part_step is None
                else score_times_by_step.get(part_step, beats[beat_idx].at_ms)
            )
            raw_tonic = _raw_tonic_at(melody, at_ms, part_step)
            eff_tonic = _numbered_tonic_midi(melody, original_key, raw_tonic)
            item: dict[str, Any] = {
                "kind": "note",
                "midi": note.midi,
                "review": note.review,
                "at_ms": at_ms,
                "end_ms": note.end_ms,
                "melody_note_index": note_index if part == 0 else None,
                "melody_key": eff_tonic % 12,
                "melody_tonic_midi": eff_tonic,
                "start_16th": part_step,
                "duration_16ths": (
                    seg_end_step - part_step
                    if part_step is not None and seg_end_step is not None
                    else 4
                ),
            }
            if len(positions) > 1:
                item["tie_id"] = note_index
                item["tie_in"] = part > 0
                item["tie_out"] = part < len(positions) - 1
            beat_raw_notes[beat_idx].append(item)

    slots: list[EditorNoteSlot] = []
    explicit_note_to_slot: dict[tuple[str, int], int] = {}

    for beat in beats:
        raw_items = beat_raw_notes[beat.beat_index]
        events: list[dict[str, Any]] = []
        if beat.start_16th is not None and all(
            item.get("start_16th") is not None for item in raw_items
        ):
            bar_obj = melody.bars[beat.bar_index]
            b_start = beat.start_16th
            b_end = (
                min(b_start + 4, bar_obj.end_16th)
                if bar_obj.end_16th is not None
                else b_start + 4
            )
            occupied = sorted(
                (max(b_start, ns), min(b_end, ne))
                for ns, ne in occupied_notes
                if ns < b_end and ne > b_start
            )
            events = list(raw_items)
            cursor = b_start
            for occ_start, occ_end in occupied:
                if occ_start > cursor:
                    events.append(
                        {
                            "kind": "rest",
                            "start_16th": cursor,
                            "duration_16ths": occ_start - cursor,
                        }
                    )
                cursor = max(cursor, occ_end)
            if cursor < b_end:
                events.append(
                    {
                        "kind": "rest",
                        "start_16th": cursor,
                        "duration_16ths": b_end - cursor,
                    }
                )
            events.sort(
                key=lambda ev: (
                    ev.get("start_16th", b_start),
                    0 if ev["kind"] == "note" else 1,
                )
            )
        elif raw_items:
            events = sorted(raw_items, key=lambda ev: ev["at_ms"])
        else:
            events = [
                {
                    "kind": "rest",
                    "start_16th": beat.start_16th,
                    "duration_16ths": 4,
                }
            ]

        beat_dur = max(1, beat.end_ms - beat.at_ms)
        for ev in events:
            slot_index = len(slots)
            if ev["kind"] == "rest":
                s_16 = ev.get("start_16th")
                dur_16 = int(ev.get("duration_16ths") or 4)
                if beat.start_16th is not None and s_16 is not None:
                    rel_start = max(0, s_16 - beat.start_16th)
                    rel_end = min(4, rel_start + dur_16)
                    ev_at = beat.at_ms + beat_dur * rel_start // 4
                    ev_end = max(ev_at + 1, beat.at_ms + beat_dur * rel_end // 4)
                else:
                    ev_at = beat.at_ms
                    ev_end = beat.end_ms
                slot = EditorNoteSlot(
                    slot_index=slot_index,
                    bar_index=beat.bar_index,
                    beat_index=beat.beat_index,
                    kind="rest",
                    at_ms=ev_at,
                    end_ms=ev_end,
                    start_16th=s_16,
                    duration_16ths=dur_16,
                )
            else:
                ev_at = int(ev["at_ms"])
                ev_end = max(ev_at + 1, int(ev.get("end_ms") or beat.end_ms))
                note_idx = ev.get("melody_note_index")
                slot = EditorNoteSlot(
                    slot_index=slot_index,
                    bar_index=beat.bar_index,
                    beat_index=beat.beat_index,
                    kind="note",
                    at_ms=ev_at,
                    end_ms=ev_end,
                    start_16th=ev.get("start_16th"),
                    duration_16ths=int(ev.get("duration_16ths") or 4),
                    midi=ev.get("midi"),
                    melody_note_index=note_idx,
                    melody_key=ev.get("melody_key"),
                    melody_tonic_midi=ev.get("melody_tonic_midi"),
                    tie_id=ev.get("tie_id"),
                    tie_in=bool(ev.get("tie_in", False)),
                    tie_out=bool(ev.get("tie_out", False)),
                    review=str(ev.get("review") or "candidate"),
                )
                if note_idx is not None:
                    m_note = melody.notes[note_idx]
                    if (
                        m_note.lyric_line_id is not None
                        and m_note.lyric_character_index is not None
                    ):
                        explicit_note_to_slot[
                            (m_note.lyric_line_id, m_note.lyric_character_index)
                        ] = slot_index
            slots.append(slot)
            beat.slot_indices.append(slot_index)

    # Map lyrics onto slots
    lyric_units: list[EditorLyricUnit] = []
    managed_line_ids: set[str] = set()
    occupied_chinese_slots: set[int] = set()
    slot_times = [slot.at_ms for slot in slots]
    note_slot_indices = [slot.slot_index for slot in slots if slot.kind == "note"]
    note_slot_times = [slots[idx].at_ms for idx in note_slot_indices]

    for line in lyrics.lines:
        if (
            is_title_metadata_line(line, lyrics.title)
            or instrumental_marker_label(line) is not None
        ):
            continue
        managed_line_ids.add(line.id)
        is_english = _is_english_line(line, lyrics.language)
        if is_english:
            tokens: list[tuple[str, tuple[int, ...]]] = [
                (match.group(), tuple(range(match.start(), match.end())))
                for match in re.finditer(r"\S+", line.text)
            ]
        else:
            tokens = [
                (ch, (idx,))
                for idx, ch in enumerate(line.text)
                if not ch.isspace()
            ]
        for text, char_indices in tokens:
            if not slots:
                continue
            first_char = char_indices[0]
            target_slot = explicit_note_to_slot.get((line.id, first_char))
            if target_slot is None:
                ts = character_timestamp(line, first_char)
                search_indices = note_slot_indices if note_slot_indices else list(range(len(slots)))
                search_times = note_slot_times if note_slot_indices else slot_times
                pos = bisect_right(search_times, ts) - 1
                if pos < 0:
                    target_slot = search_indices[0]
                elif pos + 1 < len(search_times) and abs(search_times[pos + 1] - ts) < abs(
                    ts - search_times[pos]
                ):
                    target_slot = search_indices[pos + 1]
                else:
                    target_slot = search_indices[pos]
            if not is_english and target_slot in occupied_chinese_slots:
                candidate_pool = note_slot_indices if note_slot_indices else list(range(len(slots)))
                forward = next(
                    (
                        idx
                        for idx in candidate_pool
                        if idx > target_slot and idx not in occupied_chinese_slots
                    ),
                    None,
                )
                if forward is not None:
                    target_slot = forward
                else:
                    backward = next(
                        (
                            idx
                            for idx in reversed(candidate_pool)
                            if idx < target_slot and idx not in occupied_chinese_slots
                        ),
                        None,
                    )
                    if backward is not None:
                        target_slot = backward
            if not is_english:
                occupied_chinese_slots.add(target_slot)
            unit_id = f"{line.id}:{first_char}"
            lyric_units.append(
                EditorLyricUnit(
                    unit_id=unit_id,
                    slot_index=target_slot,
                    text=text,
                    line_id=line.id,
                    char_indices=char_indices,
                    is_english=is_english,
                )
            )

    state = JianpuScoreEditorState(
        melody=melody,
        timeline=timeline,
        lyrics=lyrics,
        original_key=original_key,
        duration_ms=duration_ms,
        melody_tonic_midi=melody_tonic_midi,
        bars=bars,
        beats=beats,
        slots=slots,
        lyric_units=lyric_units,
        managed_line_ids=managed_line_ids,
    )
    state._sort_lyric_units()
    return state
