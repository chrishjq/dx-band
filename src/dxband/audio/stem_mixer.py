# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

import logging
import math
import queue
import threading
from collections.abc import Sequence
from enum import StrEnum
from itertools import pairwise
from statistics import median
from typing import Any, Literal

import numpy as np
import sounddevice as sd
from numpy.typing import NDArray
from PySide6.QtCore import QObject, Qt, QTimer, Signal

from dxband.audio.audio_clock import AudioMasterClock
from dxband.audio.gain_ramp import GainRamp
from dxband.audio.pcm_cache import PcmSongData
from dxband.constants import TrackKind

LOGGER = logging.getLogger(__name__)


class PlaybackState(StrEnum):
    EMPTY = "empty"
    STOPPED = "stopped"
    PLAYING = "playing"
    PAUSED = "paused"
    ENDED = "ended"
    ERROR = "error"


class StemMixerEngine(QObject):
    position_changed = Signal(int)
    guide_countdown_changed = Signal(int, int)
    duration_changed = Signal(int)
    state_changed = Signal(object)
    track_mute_changed = Signal(str, bool)
    error_raised = Signal(str)

    def __init__(
        self,
        output_device: int | str | None = None,
        block_size_frames: int = 2048,
        parent: QObject | None = None,
        *,
        output_latency_seconds: float = 0.15,
        cue_output_device: int | str | None = None,
    ) -> None:
        super().__init__(parent)
        self.output_device = output_device
        self.cue_output_device = cue_output_device
        self._output_device_name: str | None = None
        self._output_device_hostapi: int | None = None
        self._cue_output_device_name: str | None = None
        self._cue_output_device_hostapi: int | None = None
        self.block_size_frames = block_size_frames
        self.output_latency_seconds = output_latency_seconds
        self._lock = threading.RLock()
        # 音频时钟单独加锁，避免界面读取声卡时间时阻塞实时混音回调。
        self._clock_lock = threading.Lock()
        self._errors: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._retired_streams: queue.SimpleQueue[sd.OutputStream] = queue.SimpleQueue()
        self._pcm: PcmSongData | None = None
        self._stream: sd.OutputStream | None = None
        self._cue_stream: sd.OutputStream | None = None
        self._stream_generation = 0
        self._cue_stream_generation = 0
        self._state = PlaybackState.EMPTY
        self._position_frames = 0.0
        # 耳返独立读指针，避免两次回调读到同一主输出提交位置而重复出声。
        self._cue_read_frames: float | None = None
        self._playback_rate = 1.0
        self._master_gain = 0.85
        self._mute_fade_ms = 12
        self._muted = {track: False for track in TrackKind}
        self._base_gains = {track: (1.0, 1.0) for track in TrackKind}
        self._ramps = {
            track: (
                GainRamp(block_size_frames, initial_gain=1.0),
                GainRamp(block_size_frames, initial_gain=1.0),
            )
            for track in TrackKind
        }
        self._main_tracks: frozenset[TrackKind] = frozenset(TrackKind)
        self._cue_tracks: frozenset[TrackKind] = frozenset({TrackKind.VOCALS})
        self._metronome_to_main = True
        self._metronome_to_cue = True
        self._cue_gain = 0.85
        self._cue_metronome_gain = 0.85
        self._mix_buffer = np.zeros((block_size_frames, 2), dtype=np.float32)
        self._cue_mix_buffer = np.zeros((block_size_frames, 2), dtype=np.float32)
        self._track_buffer = np.zeros((block_size_frames, 2), dtype=np.float32)
        self._cue_track_buffer = np.zeros((block_size_frames, 2), dtype=np.float32)
        self._mono_buffer = np.zeros(block_size_frames, dtype=np.float32)
        self._cue_mono_buffer = np.zeros(block_size_frames, dtype=np.float32)
        self._gain_buffer = {
            track: np.ones((block_size_frames, 2), dtype=np.float32) for track in TrackKind
        }
        self._cue_gain_buffer = {
            track: np.ones((block_size_frames, 2), dtype=np.float32) for track in TrackKind
        }
        self._guide_enabled = False
        self._metronome_mode: Literal["off", "count_in", "full"] = "off"
        self._metronome_gains = (1.0, 1.0)
        self._count_in_beat_frames = np.empty(0, dtype=np.int64)
        self._count_in_downbeat_frames = np.empty(0, dtype=np.int64)
        self._song_beat_frames = np.empty(0, dtype=np.int64)
        self._song_downbeat_frames = np.empty(0, dtype=np.int64)
        self._beat_click = np.empty(0, dtype=np.float32)
        self._downbeat_click = np.empty(0, dtype=np.float32)
        self._count_in_start_frame = 0
        self._count_in_target_frame = 0
        self._count_in_active = False
        self._count_in_session = False
        self._clock = AudioMasterClock(sample_rate_hz=44_100)
        self._underflow_count = 0
        self._last_logged_underflow_count = 0
        self._last_emitted_state = self._state
        self._last_emitted_position_ms = -1
        self._last_emitted_guide_countdown = (0, 0)
        self._publish_timer = QTimer(self)
        # 以接近显示器刷新率发布可听位置，预备拍与歌曲使用同一音频时钟。
        self._publish_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._publish_timer.setInterval(16)
        self._publish_timer.timeout.connect(self._publish_state)
        self._publish_timer.start()

    def load_pcm(
        self,
        pcm: PcmSongData,
        default_muted: dict[TrackKind, bool] | None = None,
        gain_db: dict[TrackKind, float | tuple[float, float]] | None = None,
        mute_fade_ms: int = 12,
        master_volume: float = 0.85,
        metronome_gain_db: float | tuple[float, float] = 0.0,
    ) -> None:
        self.close_stream()
        with self._lock:
            self._pcm = pcm
            self._position_frames = 0.0
            self._cue_read_frames = None
            self._state = PlaybackState.STOPPED
            self._count_in_start_frame = 0
            self._count_in_target_frame = 0
            self._count_in_active = False
            self._count_in_session = False
            self._count_in_beat_frames = np.empty(0, dtype=np.int64)
            self._count_in_downbeat_frames = np.empty(0, dtype=np.int64)
            self._song_beat_frames = np.empty(0, dtype=np.int64)
            self._song_downbeat_frames = np.empty(0, dtype=np.int64)
            self._mute_fade_ms = max(5, min(20, mute_fade_ms))
            self._master_gain = max(0.0, min(1.0, master_volume))
            left_click_db, right_click_db = self._normalize_channel_gains_db(metronome_gain_db)
            self._metronome_gains = (
                math.pow(10.0, left_click_db / 20.0),
                math.pow(10.0, right_click_db / 20.0),
            )
            with self._clock_lock:
                self._clock = AudioMasterClock(sample_rate_hz=pcm.sample_rate_hz)
                self._clock.set_playback_rate(self._playback_rate)
                self._clock.reset(0)
            self._underflow_count = 0
            self._last_logged_underflow_count = 0
            for track in TrackKind:
                muted = (default_muted or {}).get(track, False)
                left_db, right_db = self._normalize_channel_gains_db((gain_db or {}).get(track, 0.0))
                left = math.pow(10.0, left_db / 20.0)
                right = math.pow(10.0, right_db / 20.0)
                self._muted[track] = muted
                self._base_gains[track] = (left, right)
                initial_left = 0.0 if muted else left
                initial_right = 0.0 if muted else right
                self._ramps[track] = (
                    GainRamp(self.block_size_frames, initial_gain=initial_left),
                    GainRamp(self.block_size_frames, initial_gain=initial_right),
                )
        self.duration_changed.emit(pcm.duration_ms)
        self.state_changed.emit(self._state)

    def play(self) -> None:
        stale_stream: sd.OutputStream | None = None
        with self._lock:
            # PortAudio streams cannot be reused after CoreAudio removes their
            # device.  In particular, restarting a stale AUHAL stream keeps
            # returning kAudioUnitErr_InvalidPropertyValue even after a
            # Bluetooth output reconnects.
            if self._state == PlaybackState.ERROR:
                stale_stream = self._stream
                self._stream = None
        if stale_stream is not None:
            self._dispose_stream(stale_stream)
        self._dispose_retired_streams()

        stream_to_start: sd.OutputStream | None = None
        cue_stream_to_start: sd.OutputStream | None = None
        failed_stream: sd.OutputStream | None = None
        failed_cue_stream: sd.OutputStream | None = None
        startup_failed = False
        with self._lock:
            if self._pcm is None:
                self._errors.put("尚未加载歌曲")
                return
            if self._state == PlaybackState.ENDED or (
                self._state == PlaybackState.STOPPED and self._position_frames == 0
            ):
                self._position_frames = self._count_in_start_frame
                self._cue_read_frames = self._position_frames
                self._count_in_active = self._guide_enabled and bool(
                    self._count_in_beat_frames.size
                )
                self._count_in_session = self._count_in_active
                with self._clock_lock:
                    self._clock.reset(self._position_frames)
            try:
                self._ensure_stream()
                self._state = PlaybackState.PLAYING
                if self._stream is not None and not self._stream.active:
                    stream_to_start = self._stream
                if self._cue_stream is not None and not self._cue_stream.active:
                    cue_stream_to_start = self._cue_stream
            except Exception as exc:
                startup_failed = True
                failed_stream = self._stream
                failed_cue_stream = self._cue_stream
                self._stream = None
                self._cue_stream = None
                self._state = PlaybackState.ERROR
                self._errors.put(f"音频输出设备不可用：{exc}")
        if startup_failed:
            if failed_stream is not None:
                self._dispose_stream(failed_stream)
            if failed_cue_stream is not None:
                self._dispose_stream(failed_cue_stream)
            return

        if stream_to_start is not None:
            try:
                # PortAudio may wait for its first callback in start(); that
                # callback needs _lock, so start outside the mixer lock.
                stream_to_start.start()
            except Exception as exc:
                dispose_failed_stream = False
                cue_to_drop: sd.OutputStream | None = None
                with self._lock:
                    if self._stream is stream_to_start:
                        self._stream = None
                        self._state = PlaybackState.ERROR
                        self._errors.put(f"音频输出设备不可用：{exc}")
                        dispose_failed_stream = True
                    cue_to_drop = self._cue_stream
                    self._cue_stream = None
                if dispose_failed_stream:
                    self._dispose_stream(stream_to_start)
                if cue_to_drop is not None:
                    self._dispose_stream(cue_to_drop)
                return
        if cue_stream_to_start is not None:
            try:
                cue_stream_to_start.start()
            except Exception as exc:
                dispose_failed_cue = False
                with self._lock:
                    if self._cue_stream is cue_stream_to_start:
                        self._cue_stream = None
                        dispose_failed_cue = True
                    self._errors.put(f"耳返输出设备不可用：{exc}")
                if dispose_failed_cue:
                    self._dispose_stream(cue_stream_to_start)

    def pause(self) -> None:
        with self._lock:
            if self._state != PlaybackState.PLAYING:
                return
            self._position_frames = self._audible_frames_locked()
            self._cue_read_frames = self._position_frames
            self._count_in_active = (
                self._count_in_session and self._position_frames < self._count_in_target_frame
            )
            with self._clock_lock:
                self._clock.reset(self._position_frames)
            self._state = PlaybackState.PAUSED

    def stop(self) -> None:
        with self._lock:
            if self._pcm is None:
                return
            self._position_frames = 0
            self._cue_read_frames = None
            with self._clock_lock:
                self._clock.reset(0)
            self._state = PlaybackState.STOPPED
            self._count_in_active = False
            self._count_in_session = False

    def seek_ms(self, position_ms: int) -> None:
        with self._lock:
            if self._pcm is None:
                return
            target_frames = round(position_ms * self._pcm.sample_rate_hz / 1000)
            self._position_frames = max(0, min(self._pcm.canonical_frames, target_frames))
            self._cue_read_frames = self._position_frames
            self._count_in_active = False
            self._count_in_session = False
            with self._clock_lock:
                self._clock.reset(self._position_frames)
            if self._position_frames >= self._pcm.canonical_frames:
                self._state = PlaybackState.ENDED
            elif self._state == PlaybackState.ENDED:
                self._state = PlaybackState.PAUSED

    def set_master_volume(self, value: float) -> None:
        with self._lock:
            self._master_gain = max(0.0, min(1.0, value))

    def set_cue_volume(self, value: float) -> None:
        with self._lock:
            self._cue_gain = max(0.0, min(1.0, value))

    def set_cue_metronome_volume(self, value: float) -> None:
        with self._lock:
            self._cue_metronome_gain = max(0.0, min(1.0, value))

    def set_bus_routing(
        self,
        *,
        main_tracks: frozenset[TrackKind] | set[TrackKind],
        cue_tracks: frozenset[TrackKind] | set[TrackKind],
        metronome_to_main: bool,
        metronome_to_cue: bool,
        cue_volume: float | None = None,
        cue_metronome_volume: float | None = None,
    ) -> None:
        with self._lock:
            # 主输出始终送全轨与拍子机；静音/音量/拍子机由播放页控制。
            self._main_tracks = frozenset(TrackKind)
            del main_tracks
            self._cue_tracks = frozenset(cue_tracks)
            self._metronome_to_main = True
            del metronome_to_main
            self._metronome_to_cue = metronome_to_cue
            if cue_volume is not None:
                self._cue_gain = max(0.0, min(1.0, cue_volume))
            if cue_metronome_volume is not None:
                self._cue_metronome_gain = max(0.0, min(1.0, cue_metronome_volume))

    def set_metronome_gain_db(
        self,
        value_db: float,
        *,
        channel: Literal["left", "right"] | None = None,
    ) -> None:
        with self._lock:
            gain = math.pow(10.0, max(-96.0, min(24.0, value_db)) / 20.0)
            left, right = self._metronome_gains
            if channel is None:
                left = right = gain
            elif channel == "left":
                left = gain
            else:
                right = gain
            self._metronome_gains = (left, right)

    def set_playback_rate(self, value: float) -> None:
        if not math.isfinite(value) or not 0.2 <= value <= 2.0:
            raise ValueError(f"不支持的播放速度：{value:g}x")
        with self._lock:
            if self._playback_rate == value:
                return
            if self._state == PlaybackState.PLAYING:
                self._position_frames = self._audible_frames_locked()
            self._playback_rate = value
            with self._clock_lock:
                self._clock.set_playback_rate(value)
                self._clock.reset(self._position_frames)

    def playback_rate(self) -> float:
        with self._lock:
            return self._playback_rate

    def set_track_gain_db(
        self,
        track: TrackKind,
        value_db: float,
        *,
        channel: Literal["left", "right"] | None = None,
    ) -> None:
        with self._lock:
            gain = math.pow(10.0, max(-96.0, min(24.0, value_db)) / 20.0)
            left, right = self._base_gains[track]
            if channel is None:
                left = right = gain
            elif channel == "left":
                left = gain
            else:
                right = gain
            self._base_gains[track] = (left, right)
            fade = self._fade_frames_locked()
            if self._muted[track]:
                self._ramps[track][0].set_target(0.0, fade)
                self._ramps[track][1].set_target(0.0, fade)
            else:
                self._ramps[track][0].set_target(left, fade)
                self._ramps[track][1].set_target(right, fade)

    def set_track_muted(self, track: TrackKind, muted: bool) -> None:
        with self._lock:
            if self._muted[track] == muted:
                return
            self._muted[track] = muted
            left, right = self._base_gains[track]
            fade = self._fade_frames_locked()
            self._ramps[track][0].set_target(0.0 if muted else left, fade)
            self._ramps[track][1].set_target(0.0 if muted else right, fade)
        self.track_mute_changed.emit(track.value, muted)

    @staticmethod
    def _normalize_channel_gains_db(
        value: float | tuple[float, float],
    ) -> tuple[float, float]:
        if isinstance(value, tuple):
            left_db, right_db = value
        else:
            left_db = right_db = value
        return (
            max(-96.0, min(24.0, float(left_db))),
            max(-96.0, min(24.0, float(right_db))),
        )

    def set_guide_beats(
        self,
        enabled: bool,
        *,
        mode: Literal["off", "count_in", "full"] | None = None,
        bpm: int | None = None,
        beats_per_bar: int | None = None,
        count_in_bars: int = 2,
        first_beat_ms: int | None = None,
        beat_times_ms: Sequence[int] | None = None,
        downbeat_times_ms: Sequence[int] | None = None,
    ) -> None:
        """Configure count-in guide clicks and optional full-song metronome clicks."""
        effective_mode: Literal["off", "count_in", "full"] = (
            mode if mode is not None else ("count_in" if enabled else "off")
        )
        if not enabled:
            effective_mode = "off"
        with self._lock:
            self._metronome_mode = effective_mode
            self._guide_enabled = effective_mode != "off"
            self._count_in_start_frame = 0
            self._count_in_target_frame = 0
            if not self._guide_enabled:
                self._count_in_active = False
                self._count_in_session = False
                if self._position_frames < 0:
                    self._position_frames = 0
                    with self._clock_lock:
                        self._clock.reset(0)
            if (
                self._pcm is None
                or not self._guide_enabled
                or not bpm
                or not beats_per_bar
                or count_in_bars <= 0
            ):
                self._count_in_session = False
                self._count_in_beat_frames = np.empty(0, dtype=np.int64)
                self._count_in_downbeat_frames = np.empty(0, dtype=np.int64)
                self._song_beat_frames = np.empty(0, dtype=np.int64)
                self._song_downbeat_frames = np.empty(0, dtype=np.int64)
                self._beat_click = np.empty(0, dtype=np.float32)
                self._downbeat_click = np.empty(0, dtype=np.float32)
                return
            sample_rate_hz = self._pcm.sample_rate_hz
            count = beats_per_bar * count_in_bars
            opening_intervals_ms = (
                [
                    right - left
                    for left, right in pairwise(beat_times_ms[:9])
                    if right > left
                ]
                if beat_times_ms
                else []
            )
            beat_period_frames = (
                sample_rate_hz * median(opening_intervals_ms) / 1000.0
                if opening_intervals_ms
                else sample_rate_hz * 60 / bpm
            )
            anchor_ms = (
                first_beat_ms
                if first_beat_ms is not None
                else (beat_times_ms[0] if beat_times_ms else 0)
            )
            first_beat_frame = max(0, round(anchor_ms * sample_rate_hz / 1000))
            if first_beat_frame >= self._pcm.canonical_frames:
                first_beat_frame = 0
            self._count_in_target_frame = first_beat_frame
            self._count_in_beat_frames = np.asarray(
                tuple(
                    first_beat_frame - round((count - index) * beat_period_frames)
                    for index in range(count)
                ),
                dtype=np.int64,
            )
            self._count_in_start_frame = min(0, int(self._count_in_beat_frames[0]))
            self._count_in_downbeat_frames = self._count_in_beat_frames[::beats_per_bar]
            if effective_mode == "full":
                canonical_frames = self._pcm.canonical_frames
                if beat_times_ms:
                    song_beats = sorted(
                        {
                            frame
                            for t_ms in beat_times_ms
                            if 0
                            <= (frame := round(t_ms * sample_rate_hz / 1000))
                            < canonical_frames
                        }
                    )
                    self._song_beat_frames = np.asarray(song_beats, dtype=np.int64)
                    if downbeat_times_ms:
                        song_downbeats = sorted(
                            {
                                frame
                                for t_ms in downbeat_times_ms
                                if 0
                                <= (frame := round(t_ms * sample_rate_hz / 1000))
                                < canonical_frames
                            }
                        )
                        self._song_downbeat_frames = np.asarray(song_downbeats, dtype=np.int64)
                    else:
                        self._song_downbeat_frames = self._song_beat_frames[::beats_per_bar]
                else:
                    fallback_period = max(1.0, sample_rate_hz * 60 / bpm)
                    generated: list[int] = []
                    idx = 0
                    while True:
                        frame = first_beat_frame + round(idx * fallback_period)
                        if frame >= canonical_frames:
                            break
                        generated.append(frame)
                        idx += 1
                    self._song_beat_frames = np.asarray(generated, dtype=np.int64)
                    self._song_downbeat_frames = self._song_beat_frames[::beats_per_bar]
            else:
                self._song_beat_frames = np.empty(0, dtype=np.int64)
                self._song_downbeat_frames = np.empty(0, dtype=np.int64)
            self._beat_click = self._create_beat_click(
                sample_rate_hz,
                fundamental_hz=920.0,
                overtone_hz=1_480.0,
                gain=1.0,
            )
            self._downbeat_click = self._create_beat_click(
                sample_rate_hz,
                fundamental_hz=1_560.0,
                overtone_hz=2_340.0,
                gain=1.25,
            )

    def is_track_muted(self, track: TrackKind) -> bool:
        with self._lock:
            return self._muted[track]

    def available_tracks(self) -> frozenset[TrackKind]:
        with self._lock:
            if self._pcm is None:
                return frozenset()
            return frozenset(self._pcm.tracks)

    def position_ms(self) -> int:
        """读取可听位置，读取声卡时钟时不占用实时混音锁。"""
        with self._lock:
            if self._pcm is None:
                return 0
            sample_rate_hz = self._pcm.sample_rate_hz
            state = self._state
            submitted_frames = self._position_frames
            stream = self._stream
            clock = self._clock
        if state == PlaybackState.PLAYING:
            stream_time = self._stream_time(stream)
            with self._clock_lock:
                frames = clock.audible_frames(stream_time)
        else:
            frames = submitted_frames
        return max(0, round(frames * 1000 / sample_rate_hz))

    def guide_countdown(self) -> tuple[int, int]:
        """Return audible guide beats remaining and total beats (zero outside the guide)."""
        with self._lock:
            if self._pcm is None or not self._guide_enabled:
                return 0, 0
            beat_frames = self._count_in_beat_frames
            target_frame = self._count_in_target_frame
            total = len(beat_frames)
            if not total:
                return 0, 0
            state = self._state
            submitted_frames = self._position_frames
            stream = self._stream
            clock = self._clock
            count_in_session = self._count_in_session
        if state == PlaybackState.STOPPED and submitted_frames == 0:
            return total, total
        if not count_in_session:
            return 0, 0
        if state not in {PlaybackState.PLAYING, PlaybackState.PAUSED}:
            return 0, 0
        if state == PlaybackState.PLAYING:
            stream_time = self._stream_time(stream)
            with self._clock_lock:
                frames = clock.audible_frames(stream_time)
        else:
            frames = submitted_frames
        if frames >= target_frame or frames < int(beat_frames[0]):
            return 0, 0
        elapsed = int(np.searchsorted(beat_frames, frames, side="right"))
        return total - elapsed + 1, total

    @property
    def underflow_count(self) -> int:
        """返回当前歌曲播放期间声卡报告的输出欠载次数。"""
        return self._underflow_count

    def duration_ms(self) -> int:
        with self._lock:
            return self._pcm.duration_ms if self._pcm is not None else 0

    def state(self) -> PlaybackState:
        with self._lock:
            return self._state

    def close_stream(self) -> None:
        stream: sd.OutputStream | None
        cue_stream: sd.OutputStream | None
        with self._lock:
            stream = self._stream
            cue_stream = self._cue_stream
            self._stream = None
            self._cue_stream = None
        if stream is not None:
            self._dispose_stream(stream)
        if cue_stream is not None:
            self._dispose_stream(cue_stream)

    def release_for_device_rescan(self) -> None:
        """Pause playback and close streams so PortAudio can re-enumerate devices."""
        self.pause()
        self.close_stream()
        self._dispose_retired_streams()

    def close(self) -> None:
        self._publish_timer.stop()
        self.close_stream()
        self._dispose_retired_streams()

    def _cue_channel_split(self) -> Literal["left", "right"] | None:
        if self.cue_output_device in {"left", "right"}:
            return self.cue_output_device  # type: ignore[return-value]
        return None

    def _uses_shared_output(self) -> bool:
        """耳返未单独开流：不使用、左右声道拆分，或与主输出同一设备。"""
        return (
            self.cue_output_device is None
            or self._cue_channel_split() is not None
            or self.cue_output_device == self.output_device
        )

    def _ensure_stream(self) -> None:
        if self._pcm is None:
            return
        if self._stream is None:
            device, channels = self._resolve_output_device(
                self.output_device,
                cached_name=self._output_device_name,
                cached_hostapi=self._output_device_hostapi,
                role="主输出",
            )
            if isinstance(device, int):
                raw = sd.query_devices(device)
                self._output_device_name = str(raw["name"])
                self._output_device_hostapi = int(raw["hostapi"])
                self.output_device = device
            self._stream_generation += 1
            generation = self._stream_generation
            self._stream = sd.OutputStream(
                samplerate=self._pcm.sample_rate_hz,
                channels=channels,
                dtype="float32",
                blocksize=self.block_size_frames,
                # 显示器重绘会短暂争用 Python 运行时间；显式留出输出缓冲，
                # 避免部分声卡默认约 20 ms 的“高延迟”缓冲仍然欠载。
                latency=self.output_latency_seconds,
                device=device,
                callback=self._audio_callback,
                finished_callback=lambda: self._stream_finished(generation),
            )
        if self._uses_shared_output():
            if self._cue_stream is not None:
                cue = self._cue_stream
                self._cue_stream = None
                self._dispose_stream(cue)
            return
        if self._cue_stream is not None:
            return
        if not isinstance(self.cue_output_device, int) and self.cue_output_device is not None:
            return
        cue_device, cue_channels = self._resolve_output_device(
            self.cue_output_device,
            cached_name=self._cue_output_device_name,
            cached_hostapi=self._cue_output_device_hostapi,
            role="耳返",
        )
        if cue_device is not None:
            raw = sd.query_devices(cue_device)
            self._cue_output_device_name = str(raw["name"])
            self._cue_output_device_hostapi = int(raw["hostapi"])
            if isinstance(cue_device, int):
                self.cue_output_device = cue_device
        self._cue_stream_generation += 1
        cue_generation = self._cue_stream_generation
        # 耳返单独开流时多留一点缓冲，降低与主输出抢锁时的欠载概率。
        cue_latency = max(self.output_latency_seconds, 0.22)
        self._cue_stream = sd.OutputStream(
            samplerate=self._pcm.sample_rate_hz,
            channels=cue_channels,
            dtype="float32",
            blocksize=self.block_size_frames,
            latency=cue_latency,
            device=cue_device,
            callback=self._cue_audio_callback,
            finished_callback=lambda: self._cue_stream_finished(cue_generation),
        )

    def _resolve_output_device(
        self,
        configured_device: int | str | None,
        *,
        cached_name: str | None,
        cached_hostapi: int | None,
        role: str,
    ) -> tuple[int | str | None, int]:
        """Resolve a reconnected device by identity instead of its volatile index."""
        if configured_device is None:
            return None, 2

        if cached_name is not None:
            for index, raw in enumerate(sd.query_devices()):
                if (
                    str(raw["name"]) == cached_name
                    and int(raw["hostapi"]) == cached_hostapi
                    and int(raw["max_output_channels"]) > 0
                ):
                    resolved_index = int(raw.get("index", index))
                    return resolved_index, min(2, int(raw["max_output_channels"]))
            raise RuntimeError(f"所选{role}设备“{cached_name}”尚未连接")

        raw = sd.query_devices(configured_device)
        output_channels = int(raw["max_output_channels"])
        if output_channels <= 0:
            raise RuntimeError(f"所选{role}设备不是音频输出设备，请在设置中重新选择")
        return configured_device, min(2, output_channels)

    def _audio_callback(
        self,
        outdata: NDArray[np.float32],
        frames: int,
        time_info: Any,
        status: Any,
    ) -> None:
        outdata.fill(0.0)
        if getattr(status, "output_underflow", False):
            self._underflow_count += 1
        try:
            # 短锁：推进播放头与 GainRamp；混音在锁外，避免堵住耳返回调。
            with self._lock:
                if self._pcm is None or self._state != PlaybackState.PLAYING:
                    return
                pcm = self._pcm
                start_frames = self._position_frames
                playback_rate = self._playback_rate
                available_frames = min(
                    frames,
                    math.ceil((pcm.canonical_frames - start_frames) / playback_rate),
                )
                if available_frames <= 0:
                    self._state = PlaybackState.ENDED
                    return
                # 主输出始终全轨；拍子机开闭/音量由播放页控制。
                tracks = self._main_tracks
                include_metronome = True
                master_gain = self._master_gain
                cue_channel = self._cue_channel_split()
                cue_tracks = self._cue_tracks if cue_channel is not None else frozenset()
                cue_master_gain = self._cue_gain
                cue_include_metronome = self._metronome_to_cue
                cue_metronome_gain = self._cue_metronome_gain
                music_offset = min(available_frames, max(0, math.ceil(-start_frames)))
                music_frames = available_frames - music_offset
                if music_frames > 0:
                    for track in pcm.tracks:
                        gain = self._gain_buffer[track][:music_frames]
                        self._ramps[track][0].render_into(gain[:, 0], music_frames)
                        self._ramps[track][1].render_into(gain[:, 1], music_frames)
                self._position_frames = min(
                    float(pcm.canonical_frames),
                    start_frames + available_frames * playback_rate,
                )
                dac_time_raw = getattr(time_info, "outputBufferDacTime", None)
                dac_time = float(dac_time_raw) if dac_time_raw is not None else None
                with self._clock_lock:
                    self._clock.update_submission(start_frames, self._position_frames, dac_time)
                if self._position_frames >= pcm.canonical_frames:
                    self._state = PlaybackState.ENDED
                if (
                    include_metronome
                    and self._count_in_active
                    and start_frames + available_frames * playback_rate
                    >= self._count_in_target_frame
                ):
                    self._count_in_active = False
                guide_snapshot = self._guide_mix_snapshot() if include_metronome else None
                cue_guide_snapshot = None
                if cue_channel is not None and cue_include_metronome:
                    cue_guide_snapshot = self._guide_mix_snapshot()
                    if cue_guide_snapshot is not None:
                        cue_guide_snapshot = {
                            **cue_guide_snapshot,
                            "master_gain": cue_metronome_gain,
                            "metronome_gains": (1.0, 1.0),
                        }

            mix = self._mix_buffer[:available_frames]
            mix.fill(0.0)
            if playback_rate == 1.0:
                self._mix_pcm_normal(
                    pcm,
                    mix,
                    start_frames,
                    available_frames,
                    tracks=tracks,
                    master_gain=master_gain,
                    gain_buffer=self._gain_buffer,
                    track_buffer=self._track_buffer,
                    gains_pre_rendered=True,
                )
            else:
                self._mix_pcm_slow(
                    pcm,
                    mix,
                    start_frames,
                    available_frames,
                    playback_rate=playback_rate,
                    tracks=tracks,
                    master_gain=master_gain,
                    gain_buffer=self._gain_buffer,
                    track_buffer=self._track_buffer,
                    gains_pre_rendered=True,
                )
            if guide_snapshot is not None:
                self._mix_guide_beats_snapshot(
                    mix,
                    start_frames,
                    available_frames,
                    playback_rate,
                    guide_snapshot,
                    advance_count_in=True,
                )
            np.clip(mix, -1.0, 1.0, out=mix)

            if cue_channel is not None:
                cue_mix = self._cue_mix_buffer[:available_frames]
                cue_mix.fill(0.0)
                cue_gains = self._cue_gain_buffer
                if music_frames > 0:
                    for track in cue_tracks:
                        if track not in pcm.tracks:
                            continue
                        gain = cue_gains[track][:music_frames]
                        gain[:, 0].fill(1.0)
                        gain[:, 1].fill(1.0)
                if playback_rate == 1.0:
                    self._mix_pcm_normal(
                        pcm,
                        cue_mix,
                        start_frames,
                        available_frames,
                        tracks=cue_tracks,
                        master_gain=cue_master_gain,
                        gain_buffer=cue_gains,
                        track_buffer=self._cue_track_buffer,
                        gains_pre_rendered=True,
                    )
                else:
                    self._mix_pcm_slow(
                        pcm,
                        cue_mix,
                        start_frames,
                        available_frames,
                        playback_rate=playback_rate,
                        tracks=cue_tracks,
                        master_gain=cue_master_gain,
                        gain_buffer=cue_gains,
                        track_buffer=self._cue_track_buffer,
                        gains_pre_rendered=True,
                    )
                if cue_guide_snapshot is not None:
                    self._mix_guide_beats_snapshot(
                        cue_mix,
                        start_frames,
                        available_frames,
                        playback_rate,
                        cue_guide_snapshot,
                        advance_count_in=False,
                    )
                np.clip(cue_mix, -1.0, 1.0, out=cue_mix)
                main_mono = self._mono_buffer[:available_frames]
                cue_mono = self._cue_mono_buffer[:available_frames]
                np.add(mix[:, 0], mix[:, 1], out=main_mono)
                np.multiply(main_mono, 0.5, out=main_mono)
                np.add(cue_mix[:, 0], cue_mix[:, 1], out=cue_mono)
                np.multiply(cue_mono, 0.5, out=cue_mono)
                if outdata.shape[1] == 1:
                    np.add(main_mono, cue_mono, out=main_mono)
                    np.multiply(main_mono, 0.5, out=main_mono)
                    outdata[:available_frames, 0] = main_mono
                elif cue_channel == "left":
                    outdata[:available_frames, 0] = cue_mono
                    outdata[:available_frames, 1] = main_mono
                else:
                    outdata[:available_frames, 0] = main_mono
                    outdata[:available_frames, 1] = cue_mono
            elif outdata.shape[1] == 1:
                mono = self._mono_buffer[:available_frames]
                np.add(mix[:, 0], mix[:, 1], out=mono)
                np.multiply(mono, 0.5, out=mono)
                outdata[:available_frames, 0] = mono
            else:
                outdata[:available_frames] = mix
        except Exception as exc:
            outdata.fill(0.0)
            with self._lock:
                self._state = PlaybackState.ERROR
            self._errors.put(f"音频回调失败：{exc}")

    def _cue_audio_callback(
        self,
        outdata: NDArray[np.float32],
        frames: int,
        time_info: Any,
        status: Any,
    ) -> None:
        """耳返从流：短锁快照后在锁外混音，避免与主输出互相卡住。"""
        del time_info
        outdata.fill(0.0)
        if getattr(status, "output_underflow", False):
            self._underflow_count += 1
        try:
            with self._lock:
                if (
                    self._pcm is None
                    or self._state != PlaybackState.PLAYING
                    or self._uses_shared_output()
                ):
                    return
                pcm = self._pcm
                playback_rate = self._playback_rate
                main_frames = self._position_frames
                if self._cue_read_frames is None:
                    self._cue_read_frames = main_frames
                else:
                    # 主从设备时钟会漂；偏离过大时拉回主输出提交位置。
                    drift = self._cue_read_frames - main_frames
                    if abs(drift) > self.block_size_frames * 3:
                        self._cue_read_frames = main_frames
                start_frames = self._cue_read_frames
                available_frames = min(
                    frames,
                    math.ceil((pcm.canonical_frames - start_frames) / playback_rate),
                )
                if available_frames <= 0:
                    return
                self._cue_read_frames = min(
                    float(pcm.canonical_frames),
                    start_frames + available_frames * playback_rate,
                )
                tracks = self._cue_tracks
                # 耳返不受播放页轨静音 / 轨音量 / 主音量影响，仅用耳返音量。
                master_gain = self._cue_gain
                include_metronome = self._metronome_to_cue
                constant_gains = {
                    track: (1.0, 1.0)
                    for track in tracks
                    if track in pcm.tracks
                }
                guide_snapshot = self._guide_mix_snapshot() if include_metronome else None
                if guide_snapshot is not None:
                    # 耳返拍子机音量独立于轨道音量，也不跟播放页主音量/拍子机音量。
                    guide_snapshot = {
                        **guide_snapshot,
                        "master_gain": self._cue_metronome_gain,
                        "metronome_gains": (1.0, 1.0),
                    }

            mix = self._cue_mix_buffer[:available_frames]
            mix.fill(0.0)
            gains = self._cue_gain_buffer
            music_offset = min(available_frames, max(0, math.ceil(-start_frames)))
            music_frames = available_frames - music_offset
            if music_frames > 0:
                for track, (left_gain, right_gain) in constant_gains.items():
                    gain = gains[track][:music_frames]
                    gain[:, 0].fill(left_gain)
                    gain[:, 1].fill(right_gain)
            if playback_rate == 1.0:
                self._mix_pcm_normal(
                    pcm,
                    mix,
                    start_frames,
                    available_frames,
                    tracks=tracks,
                    master_gain=master_gain,
                    gain_buffer=gains,
                    track_buffer=self._cue_track_buffer,
                    gains_pre_rendered=True,
                )
            else:
                self._mix_pcm_slow(
                    pcm,
                    mix,
                    start_frames,
                    available_frames,
                    playback_rate=playback_rate,
                    tracks=tracks,
                    master_gain=master_gain,
                    gain_buffer=gains,
                    track_buffer=self._cue_track_buffer,
                    gains_pre_rendered=True,
                )
            if guide_snapshot is not None:
                self._mix_guide_beats_snapshot(
                    mix,
                    start_frames,
                    available_frames,
                    playback_rate,
                    guide_snapshot,
                    advance_count_in=False,
                )
            np.clip(mix, -1.0, 1.0, out=mix)
            if outdata.shape[1] == 1:
                mono = self._cue_mono_buffer[:available_frames]
                np.add(mix[:, 0], mix[:, 1], out=mono)
                np.multiply(mono, 0.5, out=mono)
                outdata[:available_frames, 0] = mono
            else:
                outdata[:available_frames] = mix
        except Exception as exc:
            outdata.fill(0.0)
            self._errors.put(f"耳返回调失败：{exc}")

    def _guide_mix_snapshot(self) -> dict[str, Any] | None:
        if not self._guide_enabled or self._beat_click.size == 0:
            return None
        return {
            "count_in_active": self._count_in_active,
            "count_in_session": self._count_in_session,
            "count_in_target": self._count_in_target_frame,
            "count_in_beats": self._count_in_beat_frames,
            "count_in_downbeats": self._count_in_downbeat_frames,
            "metronome_mode": self._metronome_mode,
            "song_beats": self._song_beat_frames,
            "song_downbeats": self._song_downbeat_frames,
            "beat_click": self._beat_click,
            "downbeat_click": self._downbeat_click,
            "metronome_gains": self._metronome_gains,
            "master_gain": self._master_gain,
        }

    def _mix_pcm_normal(
        self,
        pcm: PcmSongData,
        mix: NDArray[np.float32],
        start_frame: float,
        frame_count: int,
        *,
        tracks: frozenset[TrackKind],
        master_gain: float,
        gain_buffer: dict[TrackKind, NDArray[np.float32]],
        track_buffer: NDArray[np.float32],
        gains_pre_rendered: bool,
    ) -> None:
        """按原速混音；可在音频锁外调用（PCM 只读）。"""
        del gains_pre_rendered
        music_offset = min(frame_count, max(0, math.ceil(-start_frame)))
        music_frames = frame_count - music_offset
        if music_frames <= 0:
            return
        source_start = max(0, int(start_frame))
        music_mix = mix[music_offset : music_offset + music_frames]
        work_track = track_buffer[:music_frames]
        for track, source in pcm.tracks.items():
            if track not in tracks:
                continue
            gain = gain_buffer[track][:music_frames]
            np.multiply(
                source[source_start : source_start + music_frames],
                gain,
                out=work_track,
            )
            np.add(music_mix, work_track, out=music_mix)
        np.multiply(music_mix, master_gain, out=music_mix)

    def _mix_pcm_slow(
        self,
        pcm: PcmSongData,
        mix: NDArray[np.float32],
        start_frame: float,
        frame_count: int,
        *,
        playback_rate: float,
        tracks: frozenset[TrackKind],
        master_gain: float,
        gain_buffer: dict[TrackKind, NDArray[np.float32]],
        track_buffer: NDArray[np.float32],
        gains_pre_rendered: bool,
    ) -> None:
        """慢速混音；可在音频锁外调用（PCM 只读）。"""
        del gains_pre_rendered
        positions = start_frame + np.arange(frame_count, dtype=np.float64) * playback_rate
        music_offset = int(np.searchsorted(positions, 0.0, side="left"))
        if music_offset >= frame_count:
            return
        source_positions = np.clip(
            positions[music_offset:],
            0.0,
            float(pcm.canonical_frames - 1),
        )
        left = np.floor(source_positions).astype(np.int64)
        right = np.minimum(left + 1, pcm.canonical_frames - 1)
        fraction = np.asarray(source_positions - left, dtype=np.float32)[:, np.newaxis]
        music_frames = frame_count - music_offset
        music_mix = mix[music_offset:]
        work_track = track_buffer[:music_frames]
        for track, source in pcm.tracks.items():
            if track not in tracks:
                continue
            gain = gain_buffer[track][:music_frames]
            np.subtract(source[right], source[left], out=work_track)
            np.multiply(work_track, fraction, out=work_track)
            np.add(work_track, source[left], out=work_track)
            np.multiply(work_track, gain, out=work_track)
            np.add(music_mix, work_track, out=music_mix)
        np.multiply(music_mix, master_gain, out=music_mix)

    def _mix_guide_beats_snapshot(
        self,
        mix: NDArray[np.float32],
        start_frame: float,
        frame_count: int,
        playback_rate: float,
        snapshot: dict[str, Any],
        *,
        advance_count_in: bool,
    ) -> None:
        del advance_count_in
        if snapshot["count_in_active"] or (
            snapshot["count_in_session"] and start_frame < snapshot["count_in_target"]
        ):
            self._mix_click_frames_with(
                mix,
                start_frame,
                frame_count,
                snapshot["count_in_beats"],
                snapshot["count_in_downbeats"],
                playback_rate,
                beat_click=snapshot["beat_click"],
                downbeat_click=snapshot["downbeat_click"],
                metronome_gains=snapshot["metronome_gains"],
                master_gain=snapshot["master_gain"],
            )
        if snapshot["metronome_mode"] == "full" and snapshot["song_beats"].size > 0:
            self._mix_click_frames_with(
                mix,
                start_frame,
                frame_count,
                snapshot["song_beats"],
                snapshot["song_downbeats"],
                playback_rate,
                beat_click=snapshot["beat_click"],
                downbeat_click=snapshot["downbeat_click"],
                metronome_gains=snapshot["metronome_gains"],
                master_gain=snapshot["master_gain"],
            )

    def _mix_click_frames_with(
        self,
        mix: NDArray[np.float32],
        start_frame: float,
        frame_count: int,
        beat_frames: NDArray[np.int64],
        accent_frames: NDArray[np.int64],
        playback_rate: float,
        *,
        beat_click: NDArray[np.float32],
        downbeat_click: NDArray[np.float32],
        metronome_gains: tuple[float, float],
        master_gain: float,
    ) -> None:
        if beat_frames.size == 0:
            return
        end_frame = start_frame + frame_count * playback_rate
        click_frames = beat_click.size
        first = int(
            np.searchsorted(
                beat_frames,
                start_frame - click_frames * playback_rate + playback_rate,
                side="left",
            )
        )
        last = int(np.searchsorted(beat_frames, end_frame, side="left"))
        left_gain, right_gain = metronome_gains
        for beat_frame in beat_frames[first:last]:
            beat_frame_value = int(beat_frame)
            accent_index = int(np.searchsorted(accent_frames, beat_frame_value))
            is_accent = (
                accent_index < accent_frames.size
                and accent_frames[accent_index] == beat_frame_value
            )
            click = downbeat_click if is_accent else beat_click
            target_start = max(0, math.ceil((beat_frame_value - start_frame) / playback_rate))
            source_start = max(
                0,
                math.floor((start_frame - beat_frame_value) / playback_rate),
            )
            sample_count = min(frame_count - target_start, click_frames - source_start)
            if sample_count <= 0:
                continue
            target_end = target_start + sample_count
            source_end = source_start + sample_count
            scaled = click[source_start:source_end] * master_gain
            mix[target_start:target_end, 0] += scaled * left_gain
            mix[target_start:target_end, 1] += scaled * right_gain

    @staticmethod
    def _create_beat_click(
        sample_rate_hz: int,
        *,
        fundamental_hz: float = 920.0,
        overtone_hz: float = 1_480.0,
        gain: float = 1.0,
    ) -> NDArray[np.float32]:
        """合成清晰的木鱼感短音，不改变原伴奏增益。"""
        frame_count = max(1, round(sample_rate_hz * 0.055))
        time = np.arange(frame_count, dtype=np.float32) / sample_rate_hz
        envelope = np.exp(-time * 52.0)
        fundamental = np.sin(2.0 * np.pi * fundamental_hz * time)
        overtone = np.sin(2.0 * np.pi * overtone_hz * time + 0.35)
        click = envelope * (0.62 * fundamental + 0.25 * overtone) * gain
        # 首帧保留明确瞬态；否则强伴奏中的短正弦容易被最终削波掩盖。
        click[0] = -0.9
        np.clip(click, -0.9, 0.9, out=click)
        return np.asarray(click, dtype=np.float32)

    def _stream_finished(self, generation: int | None = None) -> None:
        retired_stream: sd.OutputStream | None = None
        retired_cue: sd.OutputStream | None = None
        with self._lock:
            if (
                self._stream is None
                or self._state != PlaybackState.PLAYING
                or (generation is not None and generation != self._stream_generation)
            ):
                return
            retired_stream = self._stream
            retired_cue = self._cue_stream
            self._stream = None
            self._cue_stream = None
            self._state = PlaybackState.ERROR
        # The finished callback runs on PortAudio's thread.  Closing the stream
        # there can deadlock the backend, so hand it to the Qt timer thread.
        if retired_stream is not None:
            self._retired_streams.put(retired_stream)
        if retired_cue is not None:
            self._retired_streams.put(retired_cue)
        self._errors.put("播放期间音频输出设备已断开或停止响应")

    def _cue_stream_finished(self, generation: int | None = None) -> None:
        retired_stream: sd.OutputStream | None = None
        with self._lock:
            if (
                self._cue_stream is None
                or (generation is not None and generation != self._cue_stream_generation)
            ):
                return
            retired_stream = self._cue_stream
            self._cue_stream = None
        if retired_stream is not None:
            self._retired_streams.put(retired_stream)
        self._errors.put("播放期间耳返输出设备已断开或停止响应")

    def _dispose_retired_streams(self) -> None:
        while True:
            try:
                stream = self._retired_streams.get_nowait()
            except queue.Empty:
                return
            self._dispose_stream(stream)

    @staticmethod
    def _dispose_stream(stream: sd.OutputStream) -> None:
        try:
            # Song changes should discard queued audio rather than wait for
            # PortAudio to drain it on the Qt event thread.
            abort = getattr(stream, "abort", None)
            if abort is not None:
                abort()
            else:
                stream.stop()
        except Exception:
            LOGGER.warning("中止音频输出流失败", exc_info=True)
        try:
            stream.close()
        except Exception:
            LOGGER.warning("关闭音频输出流失败", exc_info=True)

    def _audible_frames_locked(self) -> float:
        stream_time = self._stream_time(self._stream)
        with self._clock_lock:
            return self._clock.audible_frames(stream_time)

    @staticmethod
    def _stream_time(stream: sd.OutputStream | None) -> float | None:
        if stream is None:
            return None
        try:
            return float(stream.time)
        except Exception:
            return None

    def _fade_frames_locked(self) -> int:
        sample_rate_hz = self._pcm.sample_rate_hz if self._pcm is not None else 44_100
        return max(1, round(self._mute_fade_ms * sample_rate_hz / 1000))

    def _publish_state(self) -> None:
        self._dispose_retired_streams()
        underflow_count = self._underflow_count
        if underflow_count > self._last_logged_underflow_count:
            LOGGER.warning(
                "检测到音频输出欠载，当前歌曲累计 %d 次",
                underflow_count,
            )
            self._last_logged_underflow_count = underflow_count
        while True:
            try:
                message = self._errors.get_nowait()
            except queue.Empty:
                break
            self.error_raised.emit(message)
        position_ms = self.position_ms()
        if position_ms != self._last_emitted_position_ms:
            self._last_emitted_position_ms = position_ms
            self.position_changed.emit(position_ms)
        guide_countdown = self.guide_countdown()
        if guide_countdown != self._last_emitted_guide_countdown:
            self._last_emitted_guide_countdown = guide_countdown
            self.guide_countdown_changed.emit(*guide_countdown)
        current_state = self.state()
        if current_state != self._last_emitted_state:
            self._last_emitted_state = current_state
            self.state_changed.emit(current_state)
