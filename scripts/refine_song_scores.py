# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Refine saved song package melody/bar data without re-running audio models."""

from __future__ import annotations

import argparse
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from dxband.analysis.beat_led_score import (
    apply_repeated_phrase_pitch_consensus,
    filter_vocal_glitches,
    refine_existing_melody,
)
from dxband.analysis.sheetsage2_package import melody_rhythm_summary
from dxband.models.lyric import LyricsDocument
from dxband.models.melody import MelodyDocument
from dxband.models.song import SongConfig


def _chord_strong_beat_stats(melody: MelodyDocument) -> tuple[int, int]:
    strong = 0
    total = 0
    for chord in melody.chords:
        if chord.chord == "N" or chord.start_16th is None:
            continue
        bar = next(
            (
                b
                for b in melody.bars
                if b.start_16th is not None
                and b.end_16th is not None
                and b.start_16th <= chord.start_16th < b.end_16th
            ),
            None,
        )
        if bar is None or bar.start_16th is None:
            continue
        total += 1
        if ((chord.start_16th - bar.start_16th) // 4) in (0, 2):
            strong += 1
    return strong, total


def _vocal_grid_stats(melody: MelodyDocument) -> tuple[int, int, int, int]:
    mod4: Counter[int] = Counter()
    bar0 = 0
    bar1 = 0
    for note in melody.notes:
        if note.source != "vocals" or note.start_16th is None:
            continue
        bar = next(
            (
                b
                for b in melody.bars
                if b.start_16th is not None
                and b.end_16th is not None
                and b.start_16th <= note.start_16th < b.end_16th
            ),
            None,
        )
        if bar is None or bar.start_16th is None:
            continue
        rel = note.start_16th - bar.start_16th
        mod4[rel % 4] += 1
        if rel == 0:
            bar0 += 1
        elif rel == 1:
            bar1 += 1
    even = mod4[0] + mod4[2]
    total = sum(mod4.values())
    return even, total, bar0, bar1


def process_song_dir(song_dir: Path, *, apply: bool, backup_root: Path | None) -> None:
    song_path = song_dir / "song.json"
    melody_path = song_dir / "melody.json"
    if not song_path.exists() or not melody_path.exists():
        return
    config = SongConfig.model_validate_json(song_path.read_text(encoding="utf-8"))
    before = MelodyDocument.model_validate_json(melody_path.read_text(encoding="utf-8"))
    lyrics_path = song_dir / "lyrics.json"
    lyrics = (
        LyricsDocument.model_validate_json(lyrics_path.read_text(encoding="utf-8"))
        if lyrics_path.exists()
        else None
    )
    target_meter = (
        config.musical.beats_per_bar if config.musical.beats_per_bar in (3, 4) else None
    )
    after = refine_existing_melody(
        before,
        config.duration_ms,
        lyrics=lyrics,
        original_key=config.musical.original_key,
        meter=target_meter,
    )
    # Also report glitch and consensus counts on the beat-led intermediate for visibility
    mid_doc = refine_existing_melody(before, config.duration_ms, meter=target_meter)
    _, dropped_glitches = filter_vocal_glitches(mid_doc, config.musical.original_key)
    _, consensus_fixes = apply_repeated_phrase_pitch_consensus(
        mid_doc, lyrics, config.musical.original_key
    )

    b_strong, b_total = _chord_strong_beat_stats(before)
    a_strong, a_total = _chord_strong_beat_stats(after)
    b_even, b_vtot, b_b0, b_b1 = _vocal_grid_stats(before)
    a_even, a_vtot, a_b0, a_b1 = _vocal_grid_stats(after)
    b_two = sum(len(b.beat_times_ms) == 2 for b in before.bars)
    a_two = sum(len(b.beat_times_ms) == 2 for b in after.bars)

    print(f"=== {config.title} ({song_dir.name}) ===")
    print(
        f"  bars         : {len(before.bars)} (2/4={b_two}) -> {len(after.bars)} (2/4={a_two})"
    )
    print(
        f"  chord b1/b3  : {b_strong}/{b_total} ({100*b_strong/max(1,b_total):.1f}%) -> "
        f"{a_strong}/{a_total} ({100*a_strong/max(1,a_total):.1f}%)"
    )
    print(
        f"  vocal 8th(%) : {b_even}/{b_vtot} ({100*b_even/max(1,b_vtot):.1f}%) -> "
        f"{a_even}/{a_vtot} ({100*a_even/max(1,a_vtot):.1f}%)"
    )
    print(f"  bar@0 vs @1  : {b_b0}:{b_b1} -> {a_b0}:{a_b1}")
    print(f"  pitch cleanup: dropped_glitches={dropped_glitches}, consensus_fixes={consensus_fixes}")

    if apply:
        if backup_root is not None:
            dst = backup_root / song_dir.name
            dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(melody_path, dst / "melody.json")
            shutil.copy2(song_path, dst / "song.json")
        bpm, beats, downbeats, meter = melody_rhythm_summary(after)
        updated_musical = config.musical.model_copy(
            update={
                "bpm": bpm,
                "beat_times_ms": list(beats),
                "downbeat_times_ms": list(downbeats),
                "beats_per_bar": meter,
            }
        )
        updated_config = config.model_copy(update={"musical": updated_musical})
        melody_path.write_text(
            after.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        song_path.write_text(
            updated_config.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        print("  -> APPLIED (backup saved)")


def _expand_targets(paths: list[Path]) -> list[Path]:
    targets: list[Path] = []
    for path in paths:
        if (path / "song.json").exists():
            targets.append(path)
        elif path.is_dir():
            for child in sorted(path.iterdir()):
                if child.is_dir() and not child.name.startswith(".") and (child / "song.json").exists():
                    targets.append(child)
    return targets


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths",
        nargs="+",
        type=Path,
        help="Song package directories or library root directories",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write refined melody.json and song.json (default is dry-run)",
    )
    args = parser.parse_args()
    targets = _expand_targets(args.paths)
    if not targets:
        print("No song packages found.")
        return
    backup_root: Path | None = None
    if args.apply:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_root = targets[0].parent / f".refine-backups-{stamp}"
    succeeded = 0
    skipped = 0
    for path in targets:
        try:
            if not (path / "melody.json").exists():
                print(f"SKIP {path.name}: no melody.json")
                skipped += 1
                continue
            process_song_dir(path, apply=args.apply, backup_root=backup_root)
            succeeded += 1
        except Exception as exc:
            print(f"ERROR {path.name}: {exc}")
            skipped += 1
    print(f"\nDone: {succeeded} processed, {skipped} skipped.")
    if backup_root is not None and backup_root.exists():
        print(f"Backup directory: {backup_root}")


if __name__ == "__main__":
    main()
