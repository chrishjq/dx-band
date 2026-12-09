# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from dataclasses import dataclass

import sounddevice as sd


@dataclass(frozen=True, slots=True)
class AudioOutputDevice:
    index: int
    name: str
    channels: int
    default_sample_rate_hz: int


def refresh_host_device_list() -> None:
    """Force PortAudio to re-enumerate host audio devices.

    PortAudio snapshots the device list when it initializes. Newly attached
    outputs stay invisible to ``query_devices()`` until the library is
    terminated and initialized again (or the process restarts). Any open
    sounddevice streams must be closed before calling this.
    """
    try:
        sd._terminate()
    except Exception:
        pass
    sd._initialize()


def list_output_devices(*, refresh: bool = False) -> tuple[AudioOutputDevice, ...]:
    if refresh:
        refresh_host_device_list()
    devices: list[AudioOutputDevice] = []
    for index, raw in enumerate(sd.query_devices()):
        channels = int(raw["max_output_channels"])
        if channels <= 0:
            continue
        devices.append(
            AudioOutputDevice(
                index=index,
                name=str(raw["name"]),
                channels=channels,
                default_sample_rate_hz=round(float(raw["default_samplerate"])),
            )
        )
    return tuple(devices)
