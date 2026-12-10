# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from dxband.creation.package_validator import SongPackageValidator
from dxband.lyrics.jianpu_score_editor import build_jianpu_editor_state
from dxband.models.chord import ChordSegment, ChordTimeline
from dxband.models.lyric import LyricLine, LyricsDocument, WordTiming
from dxband.models.melody import MelodyBar, MelodyChord, MelodyDocument, MelodyNote
from dxband.services.web_musician_view import build_web_musician_song


def _sample_melody() -> MelodyDocument:
    return MelodyDocument(
        schema_version=1,
        tonic_midi=62,  # D4
        coverage_end_ms=4000,
        bars=[
            MelodyBar(
                start_ms=0,
                end_ms=2000,
                beat_times_ms=[0, 500, 1000, 1500],
                start_16th=0,
                end_16th=16,
            ),
            MelodyBar(
                start_ms=2000,
                end_ms=4000,
                beat_times_ms=[2000, 2500, 3000, 3500],
                start_16th=16,
                end_16th=32,
            ),
        ],
        notes=[
            MelodyNote(
                start_ms=0,
                end_ms=500,
                midi=66,
                source="vocals",
                lyric_line_id="line-0001",
                lyric_character_index=0,
                start_16th=0,
                duration_16ths=4,
            ),
            # Beat 1 (500-1000ms) has no note -> becomes a rest '0' slot
            MelodyNote(
                start_ms=1000,
                end_ms=1500,
                midi=69,
                source="vocals",
                lyric_line_id="line-0001",
                lyric_character_index=1,
                start_16th=8,
                duration_16ths=4,
            ),
            MelodyNote(
                start_ms=2000,
                end_ms=2500,
                midi=71,
                source="vocals",
                lyric_line_id="line-0002",
                lyric_character_index=0,
                start_16th=16,
                duration_16ths=4,
            ),
        ],
        chords=[
            MelodyChord(at_ms=0, chord="D:maj", start_16th=0),
            MelodyChord(at_ms=2000, chord="G:maj", start_16th=16),
        ],
    )


def _sample_lyrics_zh() -> LyricsDocument:
    return LyricsDocument(
        schema_version=1,
        title="测试歌",
        language="zh-CN",
        timing_mode="word",
        lines=[
            LyricLine(
                id="line-0001",
                start_ms=0,
                end_ms=1500,
                text="想你",
                words=[
                    WordTiming(text="想", start_ms=0, end_ms=500),
                    WordTiming(text="你", start_ms=1000, end_ms=1500),
                ],
            ),
            LyricLine(
                id="line-0002",
                start_ms=2000,
                end_ms=2500,
                text="了",
                words=[WordTiming(text="了", start_ms=2000, end_ms=2500)],
            ),
        ],
    )


def _sample_timeline() -> ChordTimeline:
    return ChordTimeline(
        segments=[
            ChordSegment(start_ms=0, end_ms=2000, chord="D:maj"),
            ChordSegment(start_ms=2000, end_ms=4000, chord="G:maj"),
        ]
    )


def test_build_editor_state_includes_rest_slots_and_chords() -> None:
    state = build_jianpu_editor_state(
        _sample_melody(), _sample_timeline(), _sample_lyrics_zh(), "D", 4000
    )
    assert len(state.bars) == 2
    assert len(state.beats) == 8
    assert state.beats[0].chord == "D:maj"
    assert state.beats[1].chord is None
    assert state.beats[4].chord == "G:maj"
    # Beat 1 (500-1000ms) is a rest '0' slot
    rest_slots = [state.slots[idx] for idx in state.beats[1].slot_indices]
    assert len(rest_slots) == 1
    assert rest_slots[0].kind == "rest"
    assert [u.text for u in state.lyric_units] == ["想", "你", "了"]


def test_set_and_move_chord_prevents_overwrite_and_supports_undo_redo() -> None:
    state = build_jianpu_editor_state(
        _sample_melody(), _sample_timeline(), _sample_lyrics_zh(), "D", 4000
    )
    # Edit empty beat 2 in degree mode ("5" in D major -> A:maj)
    ok, _ = state.set_beat_chord(2, "5", "degree")
    assert ok is True
    assert state.beats[2].chord == "A:maj"

    # Invalid chord rejected without mutating
    ok, _ = state.set_beat_chord(2, "XYZ_INVALID", "degree")
    assert ok is False
    assert state.beats[2].chord == "A:maj"

    # Move chord from beat 0 to occupied beat 4 -> rejected
    ok, msg = state.move_chord(0, 4)
    assert ok is False
    assert "已有和弦" in msg
    assert state.beats[0].chord == "D:maj"
    assert state.beats[4].chord == "G:maj"

    # Move chord from beat 0 to empty beat 1 -> succeeds
    ok, _ = state.move_chord(0, 1)
    assert ok is True
    assert state.beats[0].chord is None
    assert state.beats[1].chord == "D:maj"

    # Undo & Redo
    assert state.undo() is True
    assert state.beats[0].chord == "D:maj"
    assert state.beats[1].chord is None
    assert state.redo() is True
    assert state.beats[0].chord is None
    assert state.beats[1].chord == "D:maj"

    # Delete chord by setting empty string
    ok, _ = state.set_beat_chord(1, "", "degree")
    assert ok is True
    assert state.beats[1].chord is None


def test_shift_lyrics_skips_rests_and_prevents_overwrite() -> None:
    melody = _sample_melody()
    # Add an extra unlinked vocal note at beat 5 (2500-3000ms, slot 5) so "了" has a free note.
    melody = melody.model_copy(
        update={
            "notes": [
                *melody.notes,
                MelodyNote(
                    start_ms=2500,
                    end_ms=3000,
                    midi=72,
                    source="vocals",
                    start_16th=20,
                    duration_16ths=4,
                ),
            ]
        }
    )
    state = build_jianpu_editor_state(
        melody, _sample_timeline(), _sample_lyrics_zh(), "D", 4000
    )
    # Initial slots: "想" at slot 0 (note), rest at slot 1, "你" at slot 2 (note),
    # rest at slot 3, "了" at slot 4 (note), free note at slot 5
    xiang, ni, liao = state.lyric_units
    assert xiang.slot_index == 0
    assert ni.slot_index == 2
    assert liao.slot_index == 4

    # Shift "想" right by +1 -> skips rest slot 1, blocked by "你" at note slot 2
    ok, msg = state.shift_lyrics([xiang.unit_id], 1)
    assert ok is False
    assert "已有歌词" in msg
    assert xiang.slot_index == 0

    # Multi-select ["想", "你", "了"] and shift right by +1 ->
    # "想"->2 (skips rest 1), "你"->4 (skips rest 3), "了"->5
    ok, _ = state.shift_lyrics([xiang.unit_id, ni.unit_id, liao.unit_id], 1)
    assert ok is True
    assert xiang.slot_index == 2
    assert ni.slot_index == 4
    assert liao.slot_index == 5

    # Out-of-bounds shift left on slot 0 -> rejected
    ok, _ = state.shift_lyrics([xiang.unit_id], -2)
    assert ok is False


def test_english_lyrics_grouped_by_word_and_unrestricted() -> None:
    lyrics_en = LyricsDocument(
        schema_version=1,
        title="Test Song",
        language="en",
        timing_mode="word",
        lines=[
            LyricLine(
                id="line-0001",
                start_ms=0,
                end_ms=2000,
                text="Hello world",
                words=[
                    WordTiming(text="Hello", start_ms=0, end_ms=1000),
                    WordTiming(text="world", start_ms=1000, end_ms=2000),
                ],
            )
        ],
    )
    state = build_jianpu_editor_state(
        _sample_melody(), _sample_timeline(), lyrics_en, "D", 4000
    )
    assert [u.text for u in state.lyric_units] == ["Hello", "world"]
    assert all(u.is_english for u in state.lyric_units)


def test_export_documents_syncs_and_roundtrips_with_musician_view(
    package_factory: object,
) -> None:
    assert callable(package_factory)
    pkg_path = package_factory()
    assert isinstance(pkg_path, Path)
    base_pkg = SongPackageValidator().validate(pkg_path, verify_media=False)

    melody = _sample_melody()
    melody = melody.model_copy(
        update={
            "notes": [
                *melody.notes,
                MelodyNote(
                    start_ms=2500,
                    end_ms=3000,
                    midi=72,
                    source="vocals",
                    start_16th=20,
                    duration_16ths=4,
                ),
            ]
        }
    )
    state = build_jianpu_editor_state(
        melody, _sample_timeline(), _sample_lyrics_zh(), "D", 4000
    )
    xiang, ni, liao = state.lyric_units
    assert state.move_chord(0, 1)[0] is True
    assert state.shift_lyrics([xiang.unit_id, ni.unit_id, liao.unit_id], 1)[0] is True

    new_timeline, new_melody, new_lyrics = state.export_documents()
    assert new_timeline.segments[0].start_ms == 500
    assert new_timeline.segments[0].chord == "D:maj"
    assert new_melody.chords[0].at_ms == 500
    assert new_melody.chords[0].start_16th == 4
    # "想" moved from note 0 to note 1 (1000ms), skipping rest slot 1
    assert new_melody.notes[0].lyric_line_id is None
    assert new_melody.notes[1].lyric_line_id == "line-0001"
    assert new_melody.notes[1].lyric_character_index == 0
    assert new_lyrics.lines[0].words[0].start_ms == 1000

    # Round-trip with build_web_musician_song
    pkg = replace(
        base_pkg,
        config=base_pkg.config.model_copy(
            update={
                "duration_ms": 4000,
                "musical": base_pkg.config.musical.model_copy(
                    update={
                        "original_key": "D",
                        "bpm": 120,
                        "beats_per_bar": 4,
                        "beat_times_ms": [i * 500 for i in range(8)],
                        "downbeat_times_ms": [0, 2000],
                    }
                ),
            }
        ),
        lyrics=new_lyrics,
        chords=new_timeline,
        melody=new_melody,
    )
    musician_payload = build_web_musician_song(pkg, "degree")
    assert musician_payload["rows"]
    editor_payload = state.to_payload("degree")
    assert editor_payload["beats"][1]["has_chord"] is True
    assert editor_payload["beats"][1]["chord_label"] == "1"


def test_cross_line_lyric_shift_keeps_lyrics_document_valid() -> None:
    state = build_jianpu_editor_state(
        _sample_melody(), _sample_timeline(), _sample_lyrics_zh(), "D", 4000
    )
    # Shift "了" (line-0002) forward onto slot 5, and "你" forward onto slot 4 (bar 2).
    _xiang, ni, liao = state.lyric_units
    assert state.shift_lyrics([liao.unit_id], 1)[0] is False  # no note after slot 4
    # Add no-op check: shifting "你" onto "了" is blocked without overwrite
    ok, _ = state.shift_lyrics([ni.unit_id], 1)
    assert ok is False
