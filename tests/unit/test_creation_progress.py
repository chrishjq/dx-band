# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from dxband.ui.creation_progress import (
    CREATION_STAGE_SPECS,
    CreationProgressTracker,
    REANALYSIS_STAGE_SPECS,
    format_elapsed_duration,
)


class FakeClock:
    def __init__(self, initial: float = 100.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_format_elapsed_duration_formats_seconds_minutes_and_hours() -> None:
    assert format_elapsed_duration(-5.0) == "00:00"
    assert format_elapsed_duration(0.0) == "00:00"
    assert format_elapsed_duration(9.8) == "00:09"
    assert format_elapsed_duration(84.2) == "01:24"
    assert format_elapsed_duration(3599.9) == "59:59"
    assert format_elapsed_duration(3600.0) == "01:00:00"
    assert format_elapsed_duration(3725.0) == "01:02:05"


def test_creation_progress_tracker_is_monotonic_across_all_stages() -> None:
    clock = FakeClock()
    tracker = CreationProgressTracker(clock=clock)
    tracker.start()

    percentages: list[int] = [tracker.percent]
    for spec in CREATION_STAGE_SPECS:
        stage_message = (
            f"{spec.prefix} /tmp/library/song"
            if spec.prefix == "歌曲包已提交到"
            else spec.prefix
        )
        tracker.enter_stage(stage_message)
        percentages.append(tracker.percent)
        clock.advance(5.0)
        tracker.tick()
        percentages.append(tracker.percent)

    assert percentages[0] == 0
    assert percentages[-1] == 100
    assert percentages == sorted(percentages)


def test_demucs_subprogress_maps_linearly_and_never_goes_backward() -> None:
    clock = FakeClock()
    tracker = CreationProgressTracker(clock=clock)
    tracker.start()
    tracker.enter_stage("正在分离音轨")
    assert tracker.percent == 4

    tracker.update_stage_progress(0.5)
    assert tracker.percent == 20

    # Lower or out-of-range subprogress never moves overall progress backward.
    tracker.update_stage_progress(0.2)
    assert tracker.percent == 20

    # Explicit subprogress suppresses synthetic creep within the separation stage.
    clock.advance(60.0)
    tracker.tick()
    assert tracker.percent == 20

    tracker.update_stage_progress(1.0)
    assert tracker.percent == 36


def test_black_box_stages_creep_smoothly_without_reaching_stage_end() -> None:
    clock = FakeClock()
    tracker = CreationProgressTracker(clock=clock)
    tracker.start()

    black_box_stages = [
        ("正在生成整曲简谱", 39, 61),
        ("正在识别纯人声音符", 61, 79),
        ("正在核对节奏和小节", 79, 87),
        ("正在识别逐字人声时间", 89, 94),
    ]
    for stage_name, start_pct, end_pct in black_box_stages:
        tracker.enter_stage(stage_name)
        initial = tracker.percent
        assert initial == start_pct

        clock.advance(20.0)
        tracker.tick()
        mid = tracker.percent
        assert initial < mid < end_pct

        clock.advance(10000.0)
        tracker.tick()
        capped = tracker.percent
        assert mid <= capped < end_pct


def test_unknown_stage_before_known_stage_maps_subprogress_one_to_one() -> None:
    clock = FakeClock()
    tracker = CreationProgressTracker(clock=clock)
    tracker.start()
    tracker.enter_stage("正在下载模型")
    tracker.update_stage_progress(0.23)
    assert tracker.percent == 23

    tracker.update_stage_progress(0.42)
    assert tracker.percent == 42


def test_stop_freezes_elapsed_time_and_start_resets_for_new_run() -> None:
    clock = FakeClock(initial=10.0)
    tracker = CreationProgressTracker(clock=clock)
    tracker.start()
    assert tracker.has_elapsed
    assert tracker.elapsed_seconds == 0.0

    clock.advance(42.0)
    tracker.enter_stage("正在生成整曲简谱")
    assert tracker.elapsed_seconds == 42.0
    assert tracker.percent == 39

    tracker.stop()
    clock.advance(100.0)
    assert not tracker.running
    assert tracker.elapsed_seconds == 42.0
    assert tracker.percent == 39

    tracker.start()
    assert tracker.running
    assert tracker.elapsed_seconds == 0.0
    assert tracker.percent == 0


def test_reanalysis_progress_tracker_is_monotonic_across_stages() -> None:
    clock = FakeClock()
    tracker = CreationProgressTracker(clock=clock, stage_specs=REANALYSIS_STAGE_SPECS)
    tracker.start()

    percentages: list[int] = [tracker.percent]
    for spec in REANALYSIS_STAGE_SPECS:
        tracker.enter_stage(spec.prefix)
        percentages.append(tracker.percent)
        clock.advance(5.0)
        tracker.tick()
        percentages.append(tracker.percent)

    assert percentages[0] == 0
    assert percentages[-1] == 100
    assert percentages == sorted(percentages)
