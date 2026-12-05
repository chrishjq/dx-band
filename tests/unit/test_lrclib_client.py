# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

import io
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from dxband.services.lrclib_client import (
    LrclibError,
    LrclibTrack,
    save_synced_lyrics_lrc,
    search_lrclib,
)


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def test_search_lrclib_parses_tracks_filters_empty_and_prioritizes_synced() -> None:
    captured: list[urllib.request.Request] = []
    payload = [
        {
            "id": 10,
            "trackName": "纯文本版",
            "artistName": "测试歌手",
            "albumName": "测试专辑",
            "duration": 205.0,
            "instrumental": False,
            "plainLyrics": "第一行\n第二行",
            "syncedLyrics": None,
        },
        {
            "id": 11,
            "trackName": "纯音乐伴奏",
            "artistName": "测试歌手",
            "duration": 180.0,
            "instrumental": True,
            "plainLyrics": "",
            "syncedLyrics": "",
        },
        {
            "id": 12,
            "trackName": "晴天",
            "artistName": "周杰伦",
            "albumName": "叶惠美",
            "duration": 269.4,
            "instrumental": False,
            "plainLyrics": "故事的小黄花",
            "syncedLyrics": "[00:29.30] 故事的小黄花",
        },
    ]

    def fake_opener(request: urllib.request.Request, timeout: float = 0) -> _FakeResponse:
        assert timeout == 8.0
        captured.append(request)
        return _FakeResponse(json.dumps(payload).encode("utf-8"))

    results = search_lrclib(" 晴天 周杰伦 ", timeout=8.0, opener=fake_opener)

    assert len(captured) == 1
    assert "q=%E6%99%B4%E5%A4%A9+%E5%91%A8%E6%9D%B0%E4%BC%A6" in captured[0].full_url
    assert captured[0].get_header("Accept") == "application/json"
    assert [track.id for track in results] == [12, 10]
    assert results[0].has_synced_lyrics is True
    assert results[0].duration_label == "04:29"
    assert results[1].has_synced_lyrics is False
    assert results[1].has_plain_lyrics is True


def test_search_lrclib_rejects_blank_query() -> None:
    with pytest.raises(ValueError, match="请输入歌名或关键词"):
        search_lrclib("   ")


def test_search_lrclib_wraps_http_network_and_json_errors() -> None:
    def http_error_opener(request: urllib.request.Request, timeout: float = 0) -> Any:
        raise urllib.error.HTTPError(
            request.full_url,
            503,
            "Service Unavailable",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b""),
        )

    with pytest.raises(LrclibError, match="HTTP 503"):
        search_lrclib("晴天", opener=http_error_opener)

    def url_error_opener(_request: urllib.request.Request, timeout: float = 0) -> Any:
        raise urllib.error.URLError("offline")

    with pytest.raises(LrclibError, match="无法连接到 LRCLIB"):
        search_lrclib("晴天", opener=url_error_opener)

    def invalid_json_opener(_request: urllib.request.Request, timeout: float = 0) -> _FakeResponse:
        return _FakeResponse(b"{not-json")

    with pytest.raises(LrclibError, match="格式异常"):
        search_lrclib("晴天", opener=invalid_json_opener)

    def non_list_json_opener(_request: urllib.request.Request, timeout: float = 0) -> _FakeResponse:
        return _FakeResponse(b'{"message": "error"}')

    with pytest.raises(LrclibError, match="格式异常"):
        search_lrclib("晴天", opener=non_list_json_opener)


def test_save_synced_lyrics_lrc_sanitizes_filename_and_writes_utf8(tmp_path: Path) -> None:
    track = LrclibTrack(
        id=9527,
        track_name='A/B:C*?"<Test>',
        artist_name="Singer|Name",
        synced_lyrics="  [00:01.00] 第一句歌词  \n[00:05.00] 第二句歌词  ",
    )

    saved = save_synced_lyrics_lrc(track, cache_dir=tmp_path)

    assert saved.parent == tmp_path
    assert saved.suffix == ".lrc"
    assert saved.name.endswith("-9527.lrc")
    assert all(ch not in saved.name for ch in '<>:"/\\|?*')
    assert saved.read_text(encoding="utf-8") == "[00:01.00] 第一句歌词  \n[00:05.00] 第二句歌词\n"


def test_save_synced_lyrics_lrc_requires_synced_content(tmp_path: Path) -> None:
    track = LrclibTrack(id=1, track_name="无时间轴", artist_name="歌手", plain_lyrics="纯文本")
    with pytest.raises(ValueError, match="不包含带时间轴"):
        save_synced_lyrics_lrc(track, cache_dir=tmp_path)
