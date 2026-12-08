# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Transcribe an isolated drum stem onto the song's sixteenth-note beat grid."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from scipy.signal import stft

from dxband.analysis.rhythm_grid import SixteenthSlot, load_mono_audio
from dxband.models.drum import (
    CURRENT_DRUM_ANALYZER_VERSION,
    DrumHit,
    DrumPiece,
    DrumScoreDocument,
)


def _adaptive_threshold(
    curve: NDArray[np.float64],
    mad_scale: float,
    percentile: float,
    pct_scale: float,
    floor: float,
) -> float:
    if curve.size == 0:
        return floor
    med = float(np.median(curve))
    mad = float(np.median(np.abs(curve - med)))
    pct = float(np.percentile(curve, percentile)) * pct_scale
    return max(med + mad_scale * max(mad, 1e-6), pct, floor)


def _peak_in_window(
    curve: NDArray[np.float64],
    start_frame: int,
    end_frame: int,
) -> tuple[int, float]:
    n_frames = curve.size
    lo = max(0, start_frame)
    hi = min(n_frames, end_frame)
    if hi <= lo:
        return 0, 0.0
    sub = curve[lo:hi]
    best_offset = int(np.argmax(sub))
    idx = lo + best_offset
    val = float(curve[idx])
    left = float(curve[idx - 1]) if idx > 0 else 0.0
    right = float(curve[idx + 1]) if idx + 1 < n_frames else 0.0
    if val < left or val < right:
        # Look for a genuine local peak inside the window.
        best_local_idx = -1
        best_local_val = -1.0
        for candidate in range(lo, hi):
            c_val = float(curve[candidate])
            c_left = float(curve[candidate - 1]) if candidate > 0 else 0.0
            c_right = float(curve[candidate + 1]) if candidate + 1 < n_frames else 0.0
            if c_val >= c_left and c_val >= c_right and c_val > best_local_val:
                best_local_val = c_val
                best_local_idx = candidate
        if best_local_idx >= 0:
            return best_local_idx, best_local_val
        return idx, 0.0
    return idx, val


def analyze_drum_stem(
    audio_or_path: Path | NDArray[np.float32],
    slots: list[SixteenthSlot],
    *,
    sample_rate: int = 44_100,
) -> DrumScoreDocument:
    """Detect drum kit hits from an isolated drums stem aligned to sixteenth slots."""
    if not slots:
        return DrumScoreDocument()
    if isinstance(audio_or_path, Path):
        mono, sample_rate = load_mono_audio(audio_or_path, target_sr=44_100)
    else:
        mono = np.asarray(audio_or_path, dtype=np.float32).reshape(-1)
    peak = float(np.max(np.abs(mono)))
    if mono.size == 0 or peak < 1e-4:
        return DrumScoreDocument()
    mono = (mono / peak).astype(np.float32)

    nperseg = 2048
    hop = 256
    if mono.size < nperseg:
        mono = np.pad(mono, (0, nperseg - mono.size))
    freqs, times_sec, zxx = stft(
        mono,
        fs=sample_rate,
        nperseg=nperseg,
        noverlap=nperseg - hop,
        boundary="zeros",
        padded=True,
    )
    mag = np.abs(zxx).astype(np.float64)
    if mag.shape[1] < 2:
        return DrumScoreDocument()
    times_ms = np.asarray(times_sec, dtype=np.float64) * 1000.0
    log_mag = np.log1p(12.0 * mag)
    flux = np.maximum(0.0, np.diff(log_mag, axis=1, prepend=log_mag[:, :1]))

    kick_mask = (freqs >= 40.0) & (freqs <= 130.0)
    low_mid_mask = (freqs >= 200.0) & (freqs <= 600.0)
    snare_body_mask = (freqs >= 160.0) & (freqs <= 380.0)
    snare_snap_mask = (freqs >= 1800.0) & (freqs <= 5500.0)
    hihat_mask = (freqs >= 4800.0) & (freqs <= 12500.0)
    hihat_upper_mask = (freqs >= 7000.0) & (freqs <= 12500.0)
    ride_mask = (freqs >= 2800.0) & (freqs <= 6200.0)
    crash_mask = (freqs >= 2800.0) & (freqs <= 11500.0)
    tom_mask = (freqs >= 90.0) & (freqs <= 400.0)

    kick_flux = np.asarray(flux[kick_mask].mean(axis=0), dtype=np.float64)
    kick_energy = np.asarray(mag[kick_mask].mean(axis=0), dtype=np.float64)
    low_mid_energy = np.asarray(mag[low_mid_mask].mean(axis=0), dtype=np.float64) + 1e-9

    snare_body_flux = np.asarray(flux[snare_body_mask].mean(axis=0), dtype=np.float64)
    snare_body_energy = np.asarray(mag[snare_body_mask].mean(axis=0), dtype=np.float64)
    snare_snap_flux = np.asarray(flux[snare_snap_mask].mean(axis=0), dtype=np.float64)
    snare_flux = (
        np.sqrt(np.maximum(0.0, snare_body_flux * snare_snap_flux))
        + 0.35 * snare_snap_flux
    )

    hihat_flux = np.asarray(flux[hihat_mask].mean(axis=0), dtype=np.float64)
    hihat_upper_flux = np.asarray(flux[hihat_upper_mask].mean(axis=0), dtype=np.float64)
    hihat_energy = np.asarray(mag[hihat_mask].mean(axis=0), dtype=np.float64)
    ride_flux = np.asarray(flux[ride_mask].mean(axis=0), dtype=np.float64)
    crash_flux = np.asarray(flux[crash_mask].mean(axis=0), dtype=np.float64)
    crash_energy = np.asarray(mag[crash_mask].mean(axis=0), dtype=np.float64)
    tom_flux = np.asarray(flux[tom_mask].mean(axis=0), dtype=np.float64)
    tom_freqs = freqs[tom_mask].astype(np.float64)
    tom_spec = mag[tom_mask]

    frame_rms = np.sqrt(np.mean(mag**2, axis=0))
    rms_gate = max(1e-5, float(np.percentile(frame_rms, 95)) * 0.05)

    kick_thresh = _adaptive_threshold(kick_flux, 4.0, 95.0, 0.42, 0.004)
    snare_thresh = _adaptive_threshold(snare_flux, 4.2, 95.0, 0.45, 0.0015)
    snare_snap_floor = _adaptive_threshold(snare_snap_flux, 2.5, 95.0, 0.28, 0.0005)
    hihat_thresh = _adaptive_threshold(hihat_flux, 2.4, 92.0, 0.28, 0.0004)
    hihat_upper_thresh = _adaptive_threshold(hihat_upper_flux, 2.2, 92.0, 0.25, 0.0003)
    ride_thresh = _adaptive_threshold(ride_flux, 3.0, 95.0, 0.35, 0.0008)
    crash_thresh = _adaptive_threshold(crash_flux, 8.0, 99.0, 0.78, 0.004)
    tom_thresh = _adaptive_threshold(tom_flux, 5.0, 97.0, 0.55, 0.004)

    kick_ref = max(kick_thresh, float(np.percentile(kick_flux, 95)))
    snare_ref = max(snare_thresh, float(np.percentile(snare_flux, 95)))
    hihat_ref = max(hihat_thresh, float(np.percentile(hihat_flux, 95)))
    ms_per_frame = 1000.0 * hop / sample_rate

    hits: list[DrumHit] = []
    for slot in slots:
        slot_dur = max(20, slot.end_ms - slot.start_ms)
        tol_ms = max(25.0, min(55.0, 0.38 * slot_dur))
        win_start = int(np.searchsorted(times_ms, slot.start_ms - tol_ms, side="left"))
        win_end = int(np.searchsorted(times_ms, slot.start_ms + tol_ms, side="right"))
        if win_end <= win_start:
            continue
        if float(np.max(frame_rms[win_start:win_end])) < rms_gate:
            continue

        pieces: list[DrumPiece] = []
        strengths: list[float] = []

        k_idx, k_val = _peak_in_window(kick_flux, win_start, win_end)
        kick_active = (
            k_val > kick_thresh
            and float(kick_energy[k_idx] / low_mid_energy[k_idx]) > 0.70
        )
        if kick_active:
            pieces.append("kick")
            strengths.append(k_val / max(kick_ref, 1e-6))

        s_idx, s_val = _peak_in_window(snare_flux, win_start, win_end)
        snare_snap_at_peak = float(snare_snap_flux[s_idx])
        snare_active = s_val > snare_thresh and snare_snap_at_peak > snare_snap_floor
        if (
            snare_active
            and kick_active
            and snare_snap_at_peak < 1.35 * snare_snap_floor
            and float(kick_energy[k_idx]) > 2.2 * float(snare_body_energy[s_idx])
        ):
            snare_active = False
        if snare_active:
            pieces.append("snare")
            strengths.append(s_val / max(snare_ref, 1e-6))

        c_idx, c_val = _peak_in_window(crash_flux, win_start, win_end)
        h_idx, h_val = _peak_in_window(hihat_flux, win_start, win_end)
        r_idx, r_val = _peak_in_window(ride_flux, win_start, win_end)

        decay_start = min(mag.shape[1] - 1, c_idx + max(1, round(120.0 / ms_per_frame)))
        decay_end = min(mag.shape[1], c_idx + max(2, round(260.0 / ms_per_frame)))
        crash_tail_ratio = (
            float(np.mean(crash_energy[decay_start:decay_end]))
            / max(float(crash_energy[c_idx]), 1e-9)
            if decay_end > decay_start
            else 0.0
        )
        is_crash = (
            c_val > crash_thresh
            and crash_tail_ratio > 0.36
            and (slot.slot_in_beat == 0 or c_val > 1.4 * crash_thresh)
        )
        if is_crash:
            pieces.append("crash")
            strengths.append(min(1.0, c_val / max(crash_thresh * 1.4, 1e-6)))
        elif h_val > hihat_thresh and (
            not snare_active
            or float(hihat_upper_flux[h_idx]) > hihat_upper_thresh
            or h_val > 1.25 * hihat_thresh
        ):
            if r_val > 1.4 * h_val and h_val < 1.25 * hihat_thresh and r_val > ride_thresh:
                pieces.append("ride")
                strengths.append(r_val / max(ride_thresh * 1.5, 1e-6))
            else:
                hh_d_start = min(mag.shape[1] - 1, h_idx + max(1, round(110.0 / ms_per_frame)))
                hh_d_end = min(mag.shape[1], h_idx + max(2, round(230.0 / ms_per_frame)))
                hh_tail_ratio = (
                    float(np.mean(hihat_energy[hh_d_start:hh_d_end]))
                    / max(float(hihat_energy[h_idx]), 1e-9)
                    if hh_d_end > hh_d_start
                    else 0.0
                )
                pieces.append("open_hihat" if hh_tail_ratio > 0.45 else "hihat")
                strengths.append(h_val / max(hihat_ref, 1e-6))
        elif r_val > ride_thresh and r_val > 1.2 * float(hihat_flux[r_idx]):
            pieces.append("ride")
            strengths.append(r_val / max(ride_thresh * 1.5, 1e-6))

        if not kick_active and not snare_active:
            t_idx, t_val = _peak_in_window(tom_flux, win_start, win_end)
            if t_val > tom_thresh and float(snare_snap_flux[t_idx]) < snare_snap_floor:
                weights = tom_spec[:, t_idx]
                total_weight = float(np.sum(weights))
                if total_weight > 1e-9:
                    centroid = float(np.sum(tom_freqs * weights) / total_weight)
                    if centroid < 150.0:
                        pieces.append("tom_low")
                    elif centroid <= 240.0:
                        pieces.append("tom_mid")
                    else:
                        pieces.append("tom_high")
                    strengths.append(t_val / max(tom_thresh * 1.4, 1e-6))

        if pieces:
            velocity = max(0.25, min(1.0, round(0.35 + 0.65 * max(strengths), 2)))
            hits.append(
                DrumHit(
                    at_ms=slot.start_ms,
                    start_16th=slot.step_16th,
                    pieces=pieces,
                    velocity=velocity,
                )
            )

    return DrumScoreDocument(
        analyzer_version=CURRENT_DRUM_ANALYZER_VERSION,
        hits=hits,
    )
