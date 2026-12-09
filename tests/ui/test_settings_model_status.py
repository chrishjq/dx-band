# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from pytestqt.qtbot import QtBot

from dxband.creation.model_download import ModelRoleStatus
from dxband.ui.pages.settings_page import SettingsPage


def test_settings_page_shows_download_only_when_resources_missing(
    qtbot: QtBot,
) -> None:
    page = SettingsPage()
    qtbot.addWidget(page)
    requested: list[bool] = []
    page.missing_resources_download_requested.connect(lambda: requested.append(True))

    page.set_model_statuses(
        (
            ModelRoleStatus(
                key="beat",
                label="节拍模型",
                detail="分析拍点与小节",
                ready=False,
            ),
            ModelRoleStatus(
                key="lyric_align_zh",
                label="中文歌词适配模型",
                detail="对齐国语歌词时间",
                ready=True,
            ),
        ),
        has_missing=True,
    )

    assert page.resources_section.isVisibleTo(page)
    assert not hasattr(page, "model_list")
    assert page.download_missing_button.isEnabled()
    assert page.download_missing_button.text() == "下载缺失资源"

    page.download_missing_button.click()
    assert requested == [True]

    page.set_model_statuses(
        (
            ModelRoleStatus(
                key="beat",
                label="节拍模型",
                detail="分析拍点与小节",
                ready=False,
            ),
        ),
        busy_key="beat",
        has_missing=True,
    )
    assert page.download_missing_button.text() == "下载中…"
    assert not page.download_missing_button.isEnabled()

    page.set_model_statuses((), busy_key=None, has_missing=False)
    assert not page.resources_section.isVisibleTo(page)
