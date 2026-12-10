# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Overall percentage and elapsed-duration tracking for song creation."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass


def format_elapsed_duration(seconds: float) -> str:
    """Format elapsed seconds as MM:SS, or HH:MM:SS once at least one hour."""
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


@dataclass(frozen=True, slots=True)
class StageProgressSpec:
    prefix: str
    start: float
    end: float
    expected_seconds: float


CREATION_STAGE_SPECS: tuple[StageProgressSpec, ...] = (
    StageProgressSpec("正在校验输入", 0.00, 0.03, 2.0),
    StageProgressSpec("输入校验完成，等待六轨分离", 0.03, 0.04, 2.0),
    StageProgressSpec("正在分离音轨", 0.04, 0.36, 45.0),
    StageProgressSpec("正在校验六个轨道", 0.36, 0.39, 3.0),
    StageProgressSpec("正在生成整曲简谱", 0.39, 0.61, 40.0),
    StageProgressSpec("正在识别纯人声音符", 0.61, 0.79, 30.0),
    StageProgressSpec("正在核对节奏和小节", 0.79, 0.87, 15.0),
    StageProgressSpec("六轨验证完成，开始对齐已有歌词", 0.87, 0.88, 2.0),
    StageProgressSpec("正在读取 LRC 歌词文字", 0.88, 0.89, 2.0),
    StageProgressSpec("正在读取歌词文本", 0.88, 0.89, 2.0),
    StageProgressSpec("正在对齐歌词时间", 0.89, 0.94, 15.0),
    StageProgressSpec("正在识别逐字人声时间", 0.89, 0.94, 20.0),
    StageProgressSpec("歌词与逐字时间已自动生成并校正", 0.94, 0.95, 2.0),
    StageProgressSpec("歌词已自动定稿，正在生成歌曲包", 0.95, 0.99, 6.0),
    StageProgressSpec("歌曲包已提交到", 1.00, 1.00, 1.0),
)

REANALYSIS_STAGE_SPECS: tuple[StageProgressSpec, ...] = (
    StageProgressSpec("正在混合音轨", 0.00, 0.08, 5.0),
    StageProgressSpec("正在生成整曲简谱", 0.08, 0.40, 40.0),
    StageProgressSpec("正在识别纯人声音符", 0.40, 0.65, 30.0),
    StageProgressSpec("正在核对节奏和小节", 0.65, 0.78, 15.0),
    StageProgressSpec("正在识别逐字人声时间", 0.78, 0.90, 20.0),
    StageProgressSpec("正在对齐歌词时间", 0.78, 0.90, 15.0),
    StageProgressSpec("正在整理分析结果", 0.90, 0.99, 8.0),
    StageProgressSpec("重新分析完成", 1.00, 1.00, 1.0),
)


class CreationProgressTracker:
    """Monotonic overall creation progress (0..1) and elapsed timer."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        stage_specs: tuple[StageProgressSpec, ...] = CREATION_STAGE_SPECS,
    ) -> None:
        self._clock = clock
        self._stage_specs = stage_specs
        self._running = False
        self._started_at: float | None = None
        self._finished_elapsed_s: float | None = None
        self._value = 0.0
        self._stage_start = 0.0
        self._stage_end = 1.0
        self._stage_expected_s = 0.0
        self._stage_entered_at: float | None = None
        self._stage_has_explicit_subprogress = False

    def start(self) -> None:
        self._running = True
        self._started_at = self._clock()
        self._finished_elapsed_s = None
        self._value = 0.0
        self._stage_start = 0.0
        self._stage_end = 1.0
        self._stage_expected_s = 0.0
        self._stage_entered_at = None
        self._stage_has_explicit_subprogress = False

    def stop(self, *, completed: bool = False) -> None:
        if self._started_at is not None and self._running:
            self._finished_elapsed_s = max(0.0, self._clock() - self._started_at)
        self._running = False
        if completed:
            self._value = 1.0

    def reset(self) -> None:
        self._running = False
        self._started_at = None
        self._finished_elapsed_s = None
        self._value = 0.0
        self._stage_start = 0.0
        self._stage_end = 1.0
        self._stage_expected_s = 0.0
        self._stage_entered_at = None
        self._stage_has_explicit_subprogress = False

    def enter_stage(self, message: str) -> None:
        if not self._running or "取消" in message:
            return
        for spec in self._stage_specs:
            if message.startswith(spec.prefix):
                self._stage_start = spec.start
                self._stage_end = spec.end
                self._stage_expected_s = spec.expected_seconds
                self._stage_entered_at = self._clock()
                self._stage_has_explicit_subprogress = False
                self._value = 1.0 if spec.start >= 1.0 else max(self._value, spec.start)
                return

    def update_stage_progress(self, fraction: float) -> None:
        clamped = max(0.0, min(1.0, fraction))
        self._stage_has_explicit_subprogress = True
        mapped = self._stage_start + (self._stage_end - self._stage_start) * clamped
        self._value = max(self._value, min(1.0, mapped))

    def tick(self) -> None:
        if (
            not self._running
            or self._stage_entered_at is None
            or self._stage_expected_s <= 0.0
            or self._stage_has_explicit_subprogress
            or self._stage_end <= self._stage_start
        ):
            return
        stage_elapsed = max(0.0, self._clock() - self._stage_entered_at)
        span = self._stage_end - self._stage_start
        cap = self._stage_end - min(0.01, span * 0.15)
        effective_span = max(0.0, cap - self._stage_start)
        ratio = stage_elapsed / (stage_elapsed + self._stage_expected_s)
        self._value = max(self._value, self._stage_start + effective_span * ratio)

    @property
    def percent(self) -> int:
        return max(0, min(100, round(self._value * 100)))

    @property
    def elapsed_seconds(self) -> float:
        if self._running and self._started_at is not None:
            return max(0.0, self._clock() - self._started_at)
        if self._finished_elapsed_s is not None:
            return self._finished_elapsed_s
        return 0.0

    @property
    def has_elapsed(self) -> bool:
        return self._started_at is not None or self._finished_elapsed_s is not None

    @property
    def running(self) -> bool:
        return self._running
