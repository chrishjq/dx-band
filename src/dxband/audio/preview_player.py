# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Lightweight single-track PCM player for auditioning source audio."""

from __future__ import annotations

import threading
from contextlib import suppress
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import sounddevice as sd
from numpy.typing import NDArray

from dxband.audio.audio_decoder import AudioDecoder


class PreviewAudioPlayer(Protocol):
    def load_pcm(self, pcm: NDArray[np.float32], sample_rate_hz: int = 44_100) -> None: ...

    def play(self) -> None: ...

    def pause(self) -> None: ...

    def stop(self) -> None: ...

    def seek_ms(self, position_ms: int) -> None: ...

    def position_ms(self) -> int: ...

    def duration_ms(self) -> int: ...

    def is_playing(self) -> bool: ...

    def close(self) -> None: ...


def decode_preview_audio(
    path: Path,
    sample_rate_hz: int = 44_100,
) -> tuple[NDArray[np.float32], int]:
    """Decode an audio file into stereo float32 PCM frames."""
    pcm = AudioDecoder(sample_rate_hz=sample_rate_hz, channels=2).decode(path)
    return pcm, sample_rate_hz


class SoundDevicePreviewPlayer:
    """Thread-safe single-track sounddevice player for dialog audio previews."""

    def __init__(self, gain: float = 0.85, block_size_frames: int = 1024) -> None:
        self._lock = threading.Lock()
        self._pcm: NDArray[np.float32] | None = None
        self._sample_rate_hz = 44_100
        self._position_frames = 0
        self._playing = False
        self._stream: sd.OutputStream | None = None
        self._gain = gain
        self._block_size_frames = block_size_frames

    def load_pcm(self, pcm: NDArray[np.float32], sample_rate_hz: int = 44_100) -> None:
        old_stream: sd.OutputStream | None
        with self._lock:
            self._playing = False
            old_stream = self._stream
            self._stream = None
            self._pcm = pcm
            self._sample_rate_hz = max(1, sample_rate_hz)
            self._position_frames = 0
        self._dispose_stream(old_stream)

    def play(self) -> None:
        stream_to_start: sd.OutputStream | None = None
        with self._lock:
            if self._pcm is None or len(self._pcm) == 0:
                return
            if self._position_frames >= len(self._pcm):
                self._position_frames = 0
            if self._stream is None:
                self._stream = sd.OutputStream(
                    samplerate=self._sample_rate_hz,
                    channels=2,
                    dtype="float32",
                    blocksize=self._block_size_frames,
                    callback=self._audio_callback,
                )
            self._playing = True
            stream_to_start = self._stream
        if stream_to_start is not None and not stream_to_start.active:
            stream_to_start.start()

    def pause(self) -> None:
        stream_to_stop: sd.OutputStream | None
        with self._lock:
            self._playing = False
            stream_to_stop = self._stream
        if stream_to_stop is not None:
            with suppress(sd.PortAudioError, RuntimeError):
                if stream_to_stop.active:
                    stream_to_stop.stop()

    def stop(self) -> None:
        stream_to_stop: sd.OutputStream | None
        with self._lock:
            self._playing = False
            self._position_frames = 0
            stream_to_stop = self._stream
        if stream_to_stop is not None:
            with suppress(sd.PortAudioError, RuntimeError):
                if stream_to_stop.active:
                    stream_to_stop.stop()

    def seek_ms(self, position_ms: int) -> None:
        with self._lock:
            if self._pcm is None or len(self._pcm) == 0:
                self._position_frames = 0
                return
            target_frame = round(max(0, position_ms) * self._sample_rate_hz / 1000)
            self._position_frames = max(0, min(len(self._pcm), target_frame))

    def position_ms(self) -> int:
        with self._lock:
            if self._pcm is None or self._sample_rate_hz <= 0:
                return 0
            return round(self._position_frames * 1000 / self._sample_rate_hz)

    def duration_ms(self) -> int:
        with self._lock:
            if self._pcm is None or self._sample_rate_hz <= 0:
                return 0
            return round(len(self._pcm) * 1000 / self._sample_rate_hz)

    def is_playing(self) -> bool:
        with self._lock:
            return self._playing

    def close(self) -> None:
        stream_to_close: sd.OutputStream | None
        with self._lock:
            self._playing = False
            stream_to_close = self._stream
            self._stream = None
        self._dispose_stream(stream_to_close)

    def _audio_callback(
        self,
        outdata: NDArray[np.float32],
        frames: int,
        _time_info: Any,
        _status: Any,
    ) -> None:
        with self._lock:
            if not self._playing or self._pcm is None:
                outdata.fill(0.0)
                return
            total_frames = len(self._pcm)
            start = self._position_frames
            remaining = max(0, total_frames - start)
            count = min(frames, remaining)
            if count > 0:
                np.multiply(
                    self._pcm[start : start + count],
                    self._gain,
                    out=outdata[:count],
                )
            if count < frames:
                outdata[count:].fill(0.0)
            self._position_frames = start + count
            if self._position_frames >= total_frames:
                self._playing = False

    @staticmethod
    def _dispose_stream(stream: sd.OutputStream | None) -> None:
        if stream is None:
            return
        with suppress(sd.PortAudioError, RuntimeError):
            if stream.active:
                stream.stop()
        with suppress(sd.PortAudioError, RuntimeError):
            stream.close()
