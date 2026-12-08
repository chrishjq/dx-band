# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

import numpy as np
from scipy.signal import butter, sosfilt

from dxband.analysis.drum_score import analyze_drum_stem
from dxband.analysis.rhythm_grid import build_sixteenth_grid
from dxband.models.drum import CURRENT_DRUM_ANALYZER_VERSION
from dxband.models.song import MusicalConfig


def _synth_kick(sr: int, duration_s: float = 0.14) -> np.ndarray:
    t = np.arange(int(sr * duration_s), dtype=np.float32) / sr
    freq = 115.0 * np.exp(-26.0 * t) + 46.0
    phase = 2.0 * np.pi * np.cumsum(freq) / sr
    env = np.exp(-18.0 * t)
    return (0.9 * np.sin(phase) * env).astype(np.float32)


def _synth_snare(sr: int, rng: np.random.Generator, duration_s: float = 0.14) -> np.ndarray:
    t = np.arange(int(sr * duration_s), dtype=np.float32) / sr
    body = 0.45 * np.sin(2.0 * np.pi * 210.0 * t) * np.exp(-20.0 * t)
    noise = rng.standard_normal(t.size).astype(np.float32)
    sos = butter(4, [2000.0, 5200.0], btype="bandpass", fs=sr, output="sos")
    snap = np.asarray(sosfilt(sos, noise), dtype=np.float32) * np.exp(-24.0 * t)
    return (body + 0.9 * snap).astype(np.float32)


def _synth_hihat(sr: int, rng: np.random.Generator, duration_s: float = 0.06) -> np.ndarray:
    t = np.arange(int(sr * duration_s), dtype=np.float32) / sr
    noise = rng.standard_normal(t.size).astype(np.float32)
    sos = butter(4, 8000.0, btype="highpass", fs=sr, output="sos")
    hat = np.asarray(sosfilt(sos, noise), dtype=np.float32) * np.exp(-55.0 * t)
    return (0.55 * hat).astype(np.float32)


def _place(buf: np.ndarray, hit: np.ndarray, start_ms: int, sr: int) -> None:
    idx = int(sr * start_ms / 1000.0)
    end = min(buf.size, idx + hit.size)
    if end > idx:
        buf[idx:end] += hit[: end - idx]


def test_analyze_drum_stem_detects_kick_snare_and_hihat_on_beat_grid() -> None:
    sr = 44_100
    duration_ms = 4_000
    musical = MusicalConfig(
        original_key="C",
        bpm=120,
        beat_times_ms=[0, 500, 1000, 1500, 2000, 2500, 3000, 3500],
        downbeat_times_ms=[0, 2000],
        beats_per_bar=4,
    )
    slots = build_sixteenth_grid(duration_ms, musical)
    buf = np.zeros(int(sr * duration_ms / 1000.0), dtype=np.float32)
    rng = np.random.default_rng(42)

    kick = _synth_kick(sr)
    snare = _synth_snare(sr, rng)
    hihat = _synth_hihat(sr, rng)

    for bar in range(2):
        base = bar * 2000
        for step in range(8):
            _place(buf, hihat, base + step * 250, sr)
        _place(buf, kick, base + 0, sr)
        _place(buf, snare, base + 500, sr)
        _place(buf, kick, base + 1000, sr)
        _place(buf, snare, base + 1500, sr)

    doc = analyze_drum_stem(buf, slots, sample_rate=sr)
    by_step = {hit.start_16th: set(hit.pieces) for hit in doc.hits}

    assert doc.analyzer_version == CURRENT_DRUM_ANALYZER_VERSION
    assert "kick" in by_step.get(0, set())
    assert "snare" in by_step.get(4, set())
    assert "kick" in by_step.get(8, set())
    assert "snare" in by_step.get(12, set())
    assert "kick" in by_step.get(16, set())
    assert "snare" in by_step.get(20, set())
    hihat_steps = [step for step, pieces in by_step.items() if "hihat" in pieces]
    assert len(hihat_steps) >= 8


def test_analyze_drum_stem_detects_warm_mid_high_hihat_alongside_snare() -> None:
    sr = 44_100
    duration_ms = 2_000
    musical = MusicalConfig(
        original_key="C",
        bpm=120,
        beat_times_ms=[0, 500, 1000, 1500],
        downbeat_times_ms=[0],
        beats_per_bar=4,
    )
    slots = build_sixteenth_grid(duration_ms, musical)
    buf = np.zeros(int(sr * duration_ms / 1000.0), dtype=np.float32)
    rng = np.random.default_rng(7)

    kick = _synth_kick(sr)
    snare = _synth_snare(sr, rng)
    t_hat = np.arange(int(sr * 0.06), dtype=np.float32) / sr
    sos = butter(4, [5200.0, 9000.0], btype="bandpass", fs=sr, output="sos")
    noise = rng.standard_normal(t_hat.size).astype(np.float32)
    warm_hat = (
        np.asarray(sosfilt(sos, noise), dtype=np.float32) * np.exp(-50.0 * t_hat) * 0.55
    )

    for step in range(8):
        _place(buf, warm_hat, step * 250, sr)
    _place(buf, kick, 0, sr)
    _place(buf, snare, 500, sr)
    _place(buf, kick, 1000, sr)
    _place(buf, snare, 1500, sr)

    doc = analyze_drum_stem(buf, slots, sample_rate=sr)
    by_step = {hit.start_16th: set(hit.pieces) for hit in doc.hits}

    assert "kick" in by_step.get(0, set())
    assert "snare" in by_step.get(4, set())
    hihat_steps = [step for step, pieces in by_step.items() if "hihat" in pieces]
    assert len(hihat_steps) >= 4


def test_analyze_drum_stem_returns_empty_on_silent_audio() -> None:
    musical = MusicalConfig(
        original_key="C",
        bpm=120,
        beat_times_ms=[0, 500, 1000, 1500],
        downbeat_times_ms=[0],
        beats_per_bar=4,
    )
    slots = build_sixteenth_grid(2_000, musical)
    silent = np.zeros(44_100 * 2, dtype=np.float32)
    doc = analyze_drum_stem(silent, slots, sample_rate=44_100)
    assert doc.hits == []
