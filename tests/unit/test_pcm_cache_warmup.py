# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from pathlib import Path

import numpy as np
from pytest import MonkeyPatch

from dxband.audio.pcm_cache import PcmCacheService
from dxband.constants import TrackKind


def test_pcm_cache_warms_playback_head_after_decode(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    sample_rate_hz = 1_000
    frames = 20_000
    warm_calls: list[tuple[int, float]] = []

    def fake_decode(path: Path) -> np.ndarray:
        del path
        return np.full((frames, 2), 0.25, dtype=np.float32)

    original_warm = PcmCacheService._warm_playback_head

    def capture_warm(
        tracks: dict[TrackKind, np.ndarray],
        rate: int,
        *,
        head_seconds: float = 12.0,
    ) -> None:
        warm_calls.append((rate, head_seconds))
        original_warm(tracks, rate, head_seconds=head_seconds)

    cache = PcmCacheService()
    monkeypatch.setattr(cache.decoder, "sample_rate_hz", sample_rate_hz)
    monkeypatch.setattr(cache.decoder, "decode", fake_decode)
    monkeypatch.setattr(PcmCacheService, "_warm_playback_head", staticmethod(capture_warm))

    paths = {
        TrackKind.VOCALS: tmp_path / "vocals.wav",
        TrackKind.DRUMS: tmp_path / "drums.wav",
        TrackKind.BASS: tmp_path / "bass.wav",
        TrackKind.OTHER: tmp_path / "other.wav",
    }
    for path in paths.values():
        path.write_bytes(b"")

    pcm = cache.load(paths)

    assert warm_calls == [(sample_rate_hz, 12.0)]
    assert pcm.canonical_frames == frames
    assert set(pcm.tracks) == set(paths)


def test_warm_playback_head_accepts_empty_and_short_stems() -> None:
    PcmCacheService._warm_playback_head({}, 44_100)
    PcmCacheService._warm_playback_head(
        {TrackKind.VOCALS: np.zeros((0, 2), dtype=np.float32)},
        44_100,
    )
    PcmCacheService._warm_playback_head(
        {TrackKind.VOCALS: np.ones((128, 2), dtype=np.float32)},
        44_100,
        head_seconds=12.0,
    )
