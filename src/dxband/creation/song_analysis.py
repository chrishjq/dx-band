# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""The shared score/lyric assembly used by creation and full reanalysis."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from dxband.analysis.bass_score import analyze_bass_stem
from dxband.analysis.beat_calibration import (
    rebar_melody_document,
    refine_beats_with_stems_if_needed,
)
from dxband.analysis.beat_led_score import (
    apply_repeated_phrase_pitch_consensus,
    filter_vocal_glitches,
    read_beat_led_analysis,
)
from dxband.analysis.drum_score import analyze_drum_stem
from dxband.analysis.rhythm_grid import build_sixteenth_grid
from dxband.analysis.sheetsage2_package import SheetSage2Analysis
from dxband.creation.asr_lyrics import correct_asr_lyrics
from dxband.creation.score_lyric_alignment import (
    align_lyrics_to_score,
    link_lyrics_to_score_without_retiming,
)
from dxband.creation.score_notation import refine_vocal_notation
from dxband.models.bass import BassScoreDocument
from dxband.models.chord import ChordTimeline
from dxband.models.drum import DrumScoreDocument
from dxband.models.lyric import LyricsDocument
from dxband.models.melody import MelodyDocument
from dxband.models.song import MusicalConfig


@dataclass(frozen=True, slots=True)
class SongAnalysis:
    score: SheetSage2Analysis
    lyrics: LyricsDocument
    melody: MelodyDocument
    drums: DrumScoreDocument | None = None
    bass: BassScoreDocument | None = None


def analyze_rhythm_stems(
    drums_path: Path | None,
    bass_path: Path | None,
    duration_ms: int,
    musical: MusicalConfig,
    melody: MelodyDocument | None,
    chords: ChordTimeline | None,
) -> tuple[DrumScoreDocument | None, BassScoreDocument | None]:
    """Analyze isolated drums and bass stems onto the shared song beat grid."""
    slots = build_sixteenth_grid(duration_ms, musical, melody)
    if not slots:
        return None, None
    drums = (
        analyze_drum_stem(drums_path, slots)
        if drums_path is not None and drums_path.is_file()
        else None
    )
    bass = (
        analyze_bass_stem(bass_path, slots, chords=chords)
        if bass_path is not None and bass_path.is_file()
        else None
    )
    return drums, bass


def assemble_song_analysis(
    score_output: Path, solo_output: Path, beat_output: Path,
    reference: LyricsDocument, duration_ms: int,
    *, asr_output: Path | None = None, source_sha256: str | None = None,
    corrected_lyrics: LyricsDocument | None = None,
    drums_path: Path | None = None,
    bass_path: Path | None = None,
    rhythm_stem_paths: Sequence[tuple[str, Path]] = (),
    vocals_path: Path | None = None,
) -> SongAnalysis:
    resolved_vocals_path = vocals_path
    if resolved_vocals_path is None:
        for candidate in (
            *(path for name, path in rhythm_stem_paths if name == "vocals"),
            *(
                path.parent / "vocals.mp3"
                for path in (drums_path, bass_path)
                if path is not None
            ),
        ):
            if candidate.is_file():
                resolved_vocals_path = candidate
                break
    score = read_beat_led_analysis(
        score_output, beat_output, duration_ms, source_sha256,
        solo_output=solo_output, asr_output=asr_output,
        vocals_path=resolved_vocals_path,
    )
    if asr_output is not None:
        tokens = json.loads(asr_output.read_text(encoding="utf-8")).get("tokens", [])
        lyrics = corrected_lyrics or correct_asr_lyrics(reference, tokens, duration_ms)
        lyrics, melody = link_lyrics_to_score_without_retiming(lyrics, score.melody)
    else:
        lyrics, melody = align_lyrics_to_score(reference, score.melody)
    melody, _ = filter_vocal_glitches(melody, score.original_key)
    melody, _ = apply_repeated_phrase_pitch_consensus(melody, lyrics, score.original_key)
    refined_melody = refine_vocal_notation(melody, lyrics)
    if any(path.is_file() for _, path in rhythm_stem_paths):
        try:
            calibrated = refine_beats_with_stems_if_needed(
                score.beat_times_ms,
                duration_ms,
                rhythm_stem_paths,
                beats_per_bar=score.beats_per_bar or 4,
            )
        except Exception:
            calibrated = None
        if calibrated is not None:
            refined_melody = (
                rebar_melody_document(refined_melody, calibrated, duration_ms)
                or refined_melody
            )
            score = replace(
                score,
                bpm=calibrated.bpm,
                beat_times_ms=list(calibrated.beat_times_ms),
                downbeat_times_ms=list(calibrated.downbeat_times_ms),
                beats_per_bar=calibrated.beats_per_bar,
                melody=refined_melody,
            )
    drums: DrumScoreDocument | None = None
    bass: BassScoreDocument | None = None
    if drums_path is not None or bass_path is not None:
        musical = MusicalConfig(
            original_key=score.original_key,
            bpm=score.bpm,
            beat_times_ms=score.beat_times_ms,
            downbeat_times_ms=score.downbeat_times_ms,
            beats_per_bar=score.beats_per_bar,
        )
        drums, bass = analyze_rhythm_stems(
            drums_path, bass_path, duration_ms, musical, refined_melody, score.chords
        )
    return SongAnalysis(score, lyrics, refined_melody, drums=drums, bass=bass)
