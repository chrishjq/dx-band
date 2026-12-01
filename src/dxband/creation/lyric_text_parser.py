# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Turn untimed, one-line-per-phrase lyrics into an alignment reference."""

import re

from dxband.lyrics.instrumental_markers import instrumental_marker_text
from dxband.lyrics.metadata import is_lyric_metadata
from dxband.models.lyric import LyricLine, LyricsDocument

LRC_TIMESTAMP_PATTERN = re.compile(
    r"[\[\［]\s*"
    r"(?:"
    r"(\d{1,2})\s*[:：]\s*(\d{2})\s*[:：]\s*(\d{2})\s*[.]\s*(\d{1,4})"
    r"|"
    r"(\d{1,3})\s*[:：]\s*(\d{2})(?:\s*[.:：]\s*(\d{1,4}))?"
    r")"
    r"\s*[\]\］]"
)
_INLINE_TIMESTAMP_PATTERN = re.compile(
    r"<\s*(?:\d{1,2}\s*[:：]\s*)?\d{1,3}\s*[:：]\s*\d{2}(?:\s*[.:：]\s*\d{1,4})?\s*>"
)
LRC_METADATA_PATTERN = re.compile(r"^[\[\［]([A-Za-z]+)\s*[:：](.*)[\]\］]$")
_HAN_PATTERN = re.compile(r"[\u3400-\u9fff]")
_HAN_AND_CJK_PUNCTUATION = re.compile(r"[\u3400-\u9fff\u3000-\u303f\uff00-\uff65]+")


def timestamp_match_to_ms(match: re.Match[str]) -> int:
    if match.group(1) is not None:
        hours = int(match.group(1))
        minutes = int(match.group(2))
        seconds = int(match.group(3))
        fraction = match.group(4) or "0"
    else:
        hours = 0
        minutes = int(match.group(5))
        seconds = int(match.group(6))
        fraction = match.group(7) or "0"
    if seconds >= 60:
        raise ValueError("秒数必须小于 60")
    fraction_ms = int(fraction.ljust(3, "0")[:3])
    return (hours * 60 + minutes) * 60_000 + seconds * 1000 + fraction_ms


def strip_lrc_timestamps(line: str) -> str:
    without_brackets = LRC_TIMESTAMP_PATTERN.sub("", line)
    return _INLINE_TIMESTAMP_PATTERN.sub("", without_brackets).strip()


def parse_lyric_text(text: str, title: str, language: str, duration_ms: int) -> LyricsDocument:
    phrases: list[str] = []
    english = language.strip().lower().replace("_", "-").split("-", 1)[0] == "en"
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if LRC_METADATA_PATTERN.fullmatch(line) and not LRC_TIMESTAMP_PATTERN.search(line):
            continue
        if line.startswith(("#", ";", "//")):
            continue
        timestamp = LRC_TIMESTAMP_PATTERN.search(line)
        start_ms: int | None = None
        if timestamp is not None:
            try:
                start_ms = timestamp_match_to_ms(timestamp)
            except ValueError:
                start_ms = None
        phrase = strip_lrc_timestamps(line)
        if not phrase:
            continue
        if instrumental_marker_text(phrase) is not None:
            continue
        if is_lyric_metadata(phrase, title, start_ms):
            continue
        if english and _HAN_PATTERN.search(phrase):
            phrase = " ".join(_HAN_AND_CJK_PUNCTUATION.sub(" ", phrase).split())
            if not phrase or not any(char.isalpha() for char in phrase):
                continue
        phrases.append(phrase)
    if not phrases:
        raise ValueError("歌词文本没有可演唱的内容")
    if len(phrases) > duration_ms:
        raise ValueError("歌词行数超过歌曲时长，无法生成对齐参考")
    lines = [
        LyricLine(
            id=f"line-{index + 1:04d}",
            start_ms=index * duration_ms // len(phrases),
            end_ms=(index + 1) * duration_ms // len(phrases),
            text=phrase,
            words=[],
        )
        for index, phrase in enumerate(phrases)
    ]
    return LyricsDocument(
        schema_version=1,
        title=title,
        language=language if language != "auto" else "und",
        timing_mode="line",
        lines=lines,
    )
