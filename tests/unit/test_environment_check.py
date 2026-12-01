# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

import sys

import pytest

from dxband.services.environment_check import EnvironmentChecker


def test_auto_device_prefers_cuda_then_mps(monkeypatch: pytest.MonkeyPatch) -> None:
    checker = EnvironmentChecker()
    monkeypatch.setattr(checker, "_probe_cuda", lambda: True)
    monkeypatch.setattr(checker, "_probe_mps", lambda: True)

    assert checker.select_torch_device("auto") == "cuda"


def test_auto_device_uses_mps_when_cuda_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checker = EnvironmentChecker()
    monkeypatch.setattr(checker, "_probe_cuda", lambda: False)
    monkeypatch.setattr(checker, "_probe_mps", lambda: True)

    assert checker.select_torch_device("auto") == "mps"


def test_requested_unavailable_accelerator_falls_back_to_cpu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checker = EnvironmentChecker()
    monkeypatch.setattr(checker, "_probe_cuda", lambda: False)
    monkeypatch.setattr(checker, "_probe_mps", lambda: False)

    assert checker.select_torch_device("cuda") == "cpu"
    assert checker.select_torch_device("mps") == "cpu"


def test_skips_impossible_platform_accelerator_probes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[str] = []
    monkeypatch.setattr(
        EnvironmentChecker,
        "_run_torch_probe",
        staticmethod(lambda code: called.append(code) or False),
    )

    monkeypatch.setattr(sys, "platform", "darwin")
    assert EnvironmentChecker._probe_cuda() is False
    assert called == []

    monkeypatch.setattr(sys, "platform", "win32")
    assert EnvironmentChecker._probe_mps() is False
    assert called == []


def test_probe_device_does_not_use_assert(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[str] = []
    monkeypatch.setattr(
        EnvironmentChecker,
        "_run_torch_probe",
        staticmethod(lambda code: captured.append(code) or True),
    )

    assert EnvironmentChecker._probe_device("cuda") is True
    assert captured
    assert "assert " not in captured[0]
