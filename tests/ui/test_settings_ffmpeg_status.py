# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from pytestqt.qtbot import QtBot

from dxband.services.ffmpeg_tools import FFmpegStatus
from dxband.ui.pages.settings_page import SettingsPage


def test_settings_page_shows_ffmpeg_missing_via_download_strip(qtbot: QtBot) -> None:
    page = SettingsPage()
    qtbot.addWidget(page)
    requested: list[bool] = []
    page.missing_resources_download_requested.connect(lambda: requested.append(True))

    page.set_ffmpeg_status(
        FFmpegStatus(
            ready=False,
            source="missing",
            ffmpeg_path=None,
            ffprobe_path=None,
            download_supported=True,
            managed_present=False,
        )
    )
    page.set_model_statuses((), has_missing=True)

    assert page.resources_section.isVisibleTo(page)
    assert not hasattr(page, "ffmpeg_row")
    assert page.download_missing_button.isEnabled()
    assert page.download_missing_button.text() == "下载缺失资源"
    page.download_missing_button.click()
    assert requested == [True]

    page.set_ffmpeg_status(
        FFmpegStatus(
            ready=True,
            source="managed",
            ffmpeg_path=None,
            ffprobe_path=None,
            download_supported=True,
            managed_present=True,
        )
    )
    page.set_model_statuses((), has_missing=False)
    assert not page.resources_section.isVisibleTo(page)


def test_settings_page_marks_ffmpeg_needs_repair(qtbot: QtBot) -> None:
    page = SettingsPage()
    qtbot.addWidget(page)

    page.set_ffmpeg_status(
        FFmpegStatus(
            ready=False,
            source="missing",
            ffmpeg_path=None,
            ffprobe_path=None,
            download_supported=True,
            managed_present=True,
        )
    )
    page.set_model_statuses((), has_missing=False)
    assert page.resources_section.isVisibleTo(page)
    assert page.download_missing_button.isEnabled()
