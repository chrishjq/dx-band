# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from dxband.ui.lyrics_preview_sync import (
    find_active_preview_line,
    format_preview_time_ms,
    parse_timed_preview_lines,
    timestamp_for_preview_line,
)


def test_parse_timed_preview_lines_handles_standard_multi_and_offset_tags() -> None:
    lrc = "\n".join(
        [
            "[ar:Beyond]",
            "[offset:500]",
            "[00:10.00][00:25.00]第一句重复",
            "[00:15.50]第二句歌词",
            "[00:99.00]无效秒数行",
        ]
    )
    entries = parse_timed_preview_lines(lrc)
    assert [(item.line_index, item.start_ms) for item in entries] == [
        (2, 10_500),
        (3, 16_000),
        (2, 25_500),
    ]


def test_parse_timed_preview_lines_clamps_negative_offset_to_zero() -> None:
    lrc = "[offset:-5000]\n[00:02.00]开场白"
    entries = parse_timed_preview_lines(lrc)
    assert [(item.line_index, item.start_ms) for item in entries] == [(1, 0)]


def test_find_active_preview_line_returns_matching_line_index() -> None:
    lrc = "\n".join(
        [
            "[ti:灰色轨迹]",
            "[00:16.17]酒一再沉溺",
            "[00:23.45]过去了一切",
            "[00:29.69]冲不破墙壁",
        ]
    )
    entries = parse_timed_preview_lines(lrc)
    assert find_active_preview_line(entries, 0) is None
    assert find_active_preview_line(entries, 16_169) is None
    assert find_active_preview_line(entries, 16_170) == 1
    assert find_active_preview_line(entries, 23_449) == 1
    assert find_active_preview_line(entries, 23_450) == 2
    assert find_active_preview_line(entries, 60_000) == 3
    assert find_active_preview_line((), 10_000) is None


def test_timestamp_for_preview_line_and_time_formatting() -> None:
    lrc = "[ti:测试]\n[offset:250]\n[00:12.50]测试歌词\n纯文本行"
    assert timestamp_for_preview_line(lrc, 0) is None
    assert timestamp_for_preview_line(lrc, 2) == 12_750
    assert timestamp_for_preview_line(lrc, 3) is None
    assert timestamp_for_preview_line(lrc, 99) is None

    assert format_preview_time_ms(-100) == "00:00"
    assert format_preview_time_ms(29_900) == "00:29"
    assert format_preview_time_ms(326_000) == "05:26"
    assert format_preview_time_ms(3_665_000) == "01:01:05"
