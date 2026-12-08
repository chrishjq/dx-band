# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Pure timestamp parsing and active-line lookup for LRC lyrics preview."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

from dxband.creation.lyric_text_parser import (
    LRC_METADATA_PATTERN,
    LRC_TIMESTAMP_PATTERN,
    timestamp_match_to_ms,
)


@dataclass(frozen=True, slots=True)
class TimedPreviewLine:
    line_index: int
    start_ms: int


def _parse_lrc_offset_ms(text: str) -> int:
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        metadata_match = LRC_METADATA_PATTERN.fullmatch(stripped)
        if metadata_match and not LRC_TIMESTAMP_PATTERN.search(stripped):
            if metadata_match.group(1).strip().lower() == "offset":
                try:
                    return int(metadata_match.group(2).strip())
                except ValueError:
                    return 0
    return 0


def parse_timed_preview_lines(text: str) -> tuple[TimedPreviewLine, ...]:
    """Parse LRC text into sorted (line_index, start_ms) entries for live highlighting."""
    if not text:
        return ()
    offset_ms = _parse_lrc_offset_ms(text)
    entries: list[TimedPreviewLine] = []
    for line_index, raw_line in enumerate(text.splitlines()):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if LRC_METADATA_PATTERN.fullmatch(stripped) and not LRC_TIMESTAMP_PATTERN.search(stripped):
            continue
        for match in LRC_TIMESTAMP_PATTERN.finditer(raw_line):
            try:
                raw_ms = timestamp_match_to_ms(match)
            except ValueError:
                continue
            entries.append(
                TimedPreviewLine(
                    line_index=line_index,
                    start_ms=max(0, raw_ms + offset_ms),
                )
            )
    entries.sort(key=lambda item: (item.start_ms, item.line_index))
    return tuple(entries)


def find_active_preview_line(
    entries: Sequence[TimedPreviewLine],
    position_ms: int,
) -> int | None:
    """Return the line index whose timestamp is active at position_ms, if any."""
    if not entries or position_ms < entries[0].start_ms:
        return None
    starts = [entry.start_ms for entry in entries]
    idx = bisect_right(starts, position_ms) - 1
    if idx < 0:
        return None
    return entries[idx].line_index


def timestamp_for_preview_line(text: str, line_index: int) -> int | None:
    """Return the first valid timestamp in ms for a line, or None if unavailable."""
    lines = text.splitlines()
    if line_index < 0 or line_index >= len(lines):
        return None
    raw_line = lines[line_index]
    stripped = raw_line.strip()
    if not stripped:
        return None
    if LRC_METADATA_PATTERN.fullmatch(stripped) and not LRC_TIMESTAMP_PATTERN.search(stripped):
        return None
    offset_ms = _parse_lrc_offset_ms(text)
    for match in LRC_TIMESTAMP_PATTERN.finditer(raw_line):
        try:
            raw_ms = timestamp_match_to_ms(match)
        except ValueError:
            continue
        return max(0, raw_ms + offset_ms)
    return None


def format_preview_time_ms(position_ms: int) -> str:
    """Format milliseconds as MM:SS, or HH:MM:SS for one hour or longer."""
    total_seconds = max(0, position_ms) // 1000
    hours, remainder = divmod(total_seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"
