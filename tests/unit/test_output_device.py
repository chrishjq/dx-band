# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from pytest import MonkeyPatch

from dxband.audio import output_device


def test_list_output_devices_skips_input_only_devices(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(
        output_device.sd,
        "query_devices",
        lambda: (
            {"name": "Mic", "max_output_channels": 0, "default_samplerate": 48_000.0},
            {"name": "Speakers", "max_output_channels": 2, "default_samplerate": 48_000.0},
        ),
    )

    devices = output_device.list_output_devices()

    assert len(devices) == 1
    assert devices[0].index == 1
    assert devices[0].name == "Speakers"
    assert devices[0].channels == 2


def test_list_output_devices_refresh_reinitializes_portaudio(
    monkeypatch: MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        output_device.sd,
        "_terminate",
        lambda: calls.append("terminate"),
    )
    monkeypatch.setattr(
        output_device.sd,
        "_initialize",
        lambda: calls.append("initialize"),
    )
    monkeypatch.setattr(
        output_device.sd,
        "query_devices",
        lambda: ({"name": "Speakers", "max_output_channels": 2, "default_samplerate": 44_100.0},),
    )

    devices = output_device.list_output_devices(refresh=True)

    assert calls == ["terminate", "initialize"]
    assert [device.name for device in devices] == ["Speakers"]


def test_refresh_host_device_list_still_initializes_after_terminate_error(
    monkeypatch: MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        output_device.sd,
        "_terminate",
        lambda: (_ for _ in ()).throw(RuntimeError("already closed")),
    )
    monkeypatch.setattr(
        output_device.sd,
        "_initialize",
        lambda: calls.append("initialize"),
    )

    output_device.refresh_host_device_list()

    assert calls == ["initialize"]
