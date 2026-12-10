# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Shared busy indicator for long running music and chord analysis."""

from PySide6.QtWidgets import QProgressBar, QWidget


def analysis_progress(parent: QWidget) -> QProgressBar:
    progress = QProgressBar(parent)
    progress.setObjectName("analysisProgress")
    progress.setRange(0, 0)
    progress.setTextVisible(False)
    progress.setFixedWidth(104)
    progress.hide()
    return progress


def set_analysis_progress_indeterminate(progress: QProgressBar) -> None:
    progress.setRange(0, 0)
    progress.setTextVisible(False)
    progress.setFixedWidth(104)


def set_analysis_progress_percent(progress: QProgressBar, percent: int) -> None:
    clamped = max(0, min(100, percent))
    progress.setRange(0, 100)
    progress.setValue(clamped)
    progress.setTextVisible(False)
    progress.setFixedWidth(160)
