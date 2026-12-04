# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pack_windows_zip  # noqa: E402
import prepare_bundled_resources  # noqa: E402


def _make_sample_app_dir(root: Path) -> Path:
    app_dir = root / "DX Band"
    (app_dir / "_internal" / "dxband").mkdir(parents=True)
    (app_dir / "DX Band.exe").write_bytes(b"MZ-fake-exe")
    (app_dir / "_internal" / "dxband" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    return app_dir


def test_pack_windows_zip_app_only(tmp_path: Path) -> None:
    app_dir = _make_sample_app_dir(tmp_path)
    out_zip = tmp_path / "DX-Band-2026.12.4.1-windows-x64-app.zip"

    pack_windows_zip.pack_windows_zip(app_dir=app_dir, output_zip=out_zip)

    assert out_zip.is_file()
    with zipfile.ZipFile(out_zip, "r") as archive:
        names = set(archive.namelist())
        assert "DX Band/DX Band.exe" in names
        assert "DX Band/_internal/dxband/app.py" in names
        assert archive.getinfo("DX Band/_internal/dxband/app.py").compress_type == (
            zipfile.ZIP_DEFLATED
        )


def test_pack_windows_zip_streams_bundled_resources_without_copying(tmp_path: Path) -> None:
    app_dir = _make_sample_app_dir(tmp_path)
    bundled = tmp_path / "bundled-resources"
    (bundled / "app-data" / "BeatThis").mkdir(parents=True)
    (bundled / "huggingface").mkdir(parents=True)
    (bundled / "manifest.json").write_text('{"version":"2026.11.30.1"}', encoding="utf-8")
    (bundled / "huggingface" / "weights.safetensors").write_bytes(b"\x01\x02\x03" * 100)

    out_zip = tmp_path / "DX-Band-2026.12.4.1-windows-x64.zip"
    pack_windows_zip.pack_windows_zip(
        app_dir=app_dir,
        output_zip=out_zip,
        bundled_resources=bundled,
    )

    # app_dir remains untouched (no 8+ GB copy into dist/)
    assert not (app_dir / "_internal" / "bundled-resources").exists()

    with zipfile.ZipFile(out_zip, "r") as archive:
        names = set(archive.namelist())
        assert "DX Band/DX Band.exe" in names
        assert "DX Band/_internal/bundled-resources/manifest.json" in names
        assert "DX Band/_internal/bundled-resources/huggingface/weights.safetensors" in names

        weights_info = archive.getinfo(
            "DX Band/_internal/bundled-resources/huggingface/weights.safetensors"
        )
        manifest_info = archive.getinfo("DX Band/_internal/bundled-resources/manifest.json")
        assert weights_info.compress_type == zipfile.ZIP_STORED
        assert manifest_info.compress_type == zipfile.ZIP_DEFLATED


def test_prepare_bundled_resources_skips_existing_windows_ffmpeg(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out_dir = tmp_path / "bundled-resources"
    app_data = out_dir / "app-data"
    hf_dir = out_dir / "huggingface" / "hub"
    ffmpeg_bin = app_data / "ffmpeg" / "bin"
    ffmpeg_bin.mkdir(parents=True)
    (ffmpeg_bin / "ffmpeg.exe").write_bytes(b"f" * 1_100_000)
    (ffmpeg_bin / "ffprobe.exe").write_bytes(b"p" * 1_100_000)
    (ffmpeg_bin / ".platform").write_text("windows\n", encoding="utf-8")

    monkeypatch.setattr(prepare_bundled_resources, "OUT", out_dir)
    monkeypatch.setattr(prepare_bundled_resources, "APP", app_data)
    monkeypatch.setattr(prepare_bundled_resources, "HF", hf_dir)

    def fail_download(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("_download should not be called when Windows FFmpeg is already staged")

    monkeypatch.setattr(prepare_bundled_resources, "_download", fail_download)

    assert prepare_bundled_resources.main(["--platform", "windows", "--ffmpeg-only"]) == 0
    assert (out_dir / "manifest.json").is_file()
