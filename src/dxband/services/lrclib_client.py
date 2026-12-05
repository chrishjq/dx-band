# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""LRCLIB online lyrics search and local LRC cache helper."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dxband.services.application_paths import default_application_data_root
from dxband.version import __version__

LRCLIB_API_BASE_URL = "https://lrclib.net/api"
DEFAULT_TIMEOUT_SECONDS = 12.0
USER_AGENT = f"DX-Band/{__version__} (https://github.com/dx-band)"

_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WHITESPACE_RUNS = re.compile(r"\s+")


class LrclibError(RuntimeError):
    """Raised when querying the LRCLIB API fails or returns malformed data."""


@dataclass(frozen=True, slots=True)
class LrclibTrack:
    """Single song entry returned by LRCLIB search."""

    id: int
    track_name: str
    artist_name: str
    album_name: str = ""
    duration_seconds: float | None = None
    instrumental: bool = False
    synced_lyrics: str | None = None
    plain_lyrics: str | None = None

    @property
    def has_synced_lyrics(self) -> bool:
        return bool(self.synced_lyrics and self.synced_lyrics.strip())

    @property
    def has_plain_lyrics(self) -> bool:
        return bool(self.plain_lyrics and self.plain_lyrics.strip())

    @property
    def has_lyrics(self) -> bool:
        return self.has_synced_lyrics or self.has_plain_lyrics

    @property
    def duration_label(self) -> str:
        if self.duration_seconds is None or self.duration_seconds <= 0:
            return "--:--"
        total_seconds = round(self.duration_seconds)
        minutes, seconds = divmod(total_seconds, 60)
        return f"{minutes:02d}:{seconds:02d}"


def _clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def _clean_optional_lyrics(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _parse_duration(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _parse_track(entry: Any) -> LrclibTrack | None:
    if not isinstance(entry, dict):
        return None
    raw_id = entry.get("id")
    if isinstance(raw_id, bool) or not isinstance(raw_id, int):
        return None
    track = LrclibTrack(
        id=raw_id,
        track_name=_clean_text(entry.get("trackName")) or _clean_text(entry.get("name")),
        artist_name=_clean_text(entry.get("artistName")),
        album_name=_clean_text(entry.get("albumName")),
        duration_seconds=_parse_duration(entry.get("duration")),
        instrumental=bool(entry.get("instrumental", False)),
        synced_lyrics=_clean_optional_lyrics(entry.get("syncedLyrics")),
        plain_lyrics=_clean_optional_lyrics(entry.get("plainLyrics")),
    )
    if not track.has_lyrics:
        return None
    return track


def search_lrclib(
    query: str,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    base_url: str = LRCLIB_API_BASE_URL,
    opener: Callable[..., Any] | None = None,
) -> list[LrclibTrack]:
    """Search LRCLIB for songs matching ``query``, prioritizing synced LRC entries."""
    cleaned_query = query.strip()
    if not cleaned_query:
        raise ValueError("请输入歌名或关键词")

    encoded = urllib.parse.urlencode({"q": cleaned_query})
    url = f"{base_url.rstrip('/')}/search?{encoded}"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )
    open_url = opener if opener is not None else urllib.request.urlopen

    try:
        with open_url(request, timeout=timeout) as response:
            raw_bytes: bytes = response.read()
    except urllib.error.HTTPError as exc:
        raise LrclibError(f"LRCLIB 服务返回错误（HTTP {exc.code}）") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LrclibError("无法连接到 LRCLIB，请检查网络连接") from exc

    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LrclibError("LRCLIB 返回数据格式异常") from exc

    if not isinstance(payload, list):
        raise LrclibError("LRCLIB 返回数据格式异常")

    tracks: list[LrclibTrack] = []
    for entry in payload:
        parsed = _parse_track(entry)
        if parsed is not None:
            tracks.append(parsed)

    tracks.sort(key=lambda item: not item.has_synced_lyrics)
    return tracks


def _sanitize_filename_stem(track: LrclibTrack) -> str:
    parts = [part for part in (track.track_name, track.artist_name) if part.strip()]
    raw_stem = " - ".join(parts)
    cleaned = _INVALID_FILENAME_CHARS.sub("_", raw_stem)
    cleaned = _WHITESPACE_RUNS.sub(" ", cleaned).strip(" ._")
    if not cleaned:
        return "lrclib"
    return cleaned[:80].rstrip(" ._") or "lrclib"


def save_synced_lyrics_lrc(track: LrclibTrack, cache_dir: Path | None = None) -> Path:
    """Persist a track's synced LRC lyrics into the local cache directory."""
    if not track.has_synced_lyrics or track.synced_lyrics is None:
        raise ValueError("所选结果不包含带时间轴的 LRC 歌词")

    target_dir = cache_dir if cache_dir is not None else (
        default_application_data_root() / "cache" / "lrclib"
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    stem = _sanitize_filename_stem(track)
    target_path = target_dir / f"{stem}-{track.id}.lrc"
    target_path.write_text(f"{track.synced_lyrics.strip()}\n", encoding="utf-8")
    return target_path
