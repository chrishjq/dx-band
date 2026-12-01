# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from pathlib import Path

import pytest

from dxband.services import bundled_resources


def test_should_show_creation_resources_outside_frozen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bundled_resources, "is_frozen", lambda: False)
    assert bundled_resources.should_show_creation_resources_settings() is True


def test_should_hide_creation_resources_when_seeded_and_complete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bundled_resources, "is_frozen", lambda: True)
    monkeypatch.setattr(bundled_resources, "resources_already_seeded", lambda: True)
    monkeypatch.setattr(bundled_resources, "creation_resources_complete", lambda: True)
    assert bundled_resources.should_show_creation_resources_settings() is False


def test_should_hide_creation_resources_after_app_only_update_when_complete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bundled_resources, "is_frozen", lambda: True)
    monkeypatch.setattr(bundled_resources, "bundled_resources_root", lambda: None)
    monkeypatch.setattr(bundled_resources, "creation_resources_complete", lambda: True)
    assert bundled_resources.should_show_creation_resources_settings() is False


def test_should_show_creation_resources_when_incomplete_in_frozen_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bundled_resources, "is_frozen", lambda: True)
    monkeypatch.setattr(bundled_resources, "creation_resources_complete", lambda: False)
    assert bundled_resources.should_show_creation_resources_settings() is True


def test_seed_copies_app_data_and_writes_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    pack = tmp_path / "bundled-resources"
    (pack / "app-data" / "BeatThis" / "model").mkdir(parents=True)
    (pack / "app-data" / "BeatThis" / "model" / "final0.ckpt").write_bytes(b"ckpt")
    (pack / "manifest.json").write_text(
        '{"version":"2026.11.30.1"}', encoding="utf-8"
    )
    app_data = tmp_path / "app-data"
    monkeypatch.setattr(bundled_resources, "bundled_resources_root", lambda: pack)
    monkeypatch.setattr(
        bundled_resources, "default_application_data_root", lambda: app_data
    )
    monkeypatch.setattr(
        bundled_resources, "creation_resources_complete", lambda: False
    )

    assert bundled_resources.seed_bundled_resources() is True
    assert (app_data / "BeatThis" / "model" / "final0.ckpt").read_bytes() == b"ckpt"
    assert (app_data / ".bundled-resources-version").read_text(encoding="utf-8").strip() == (
        "2026.11.30.1"
    )
    assert bundled_resources.seed_bundled_resources() is False
