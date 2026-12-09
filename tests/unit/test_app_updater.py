# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from __future__ import annotations

import hashlib
import io
import json
import sys
import threading
import zipfile
from pathlib import Path
from typing import Any

import pytest

from dxband.services import app_updater


def test_parse_update_manifest_detects_newer_version_and_cloud_drive_url() -> None:
    payload = {
        "version": "2026.12.5.1",
        "release_notes": "优化性能",
        "cloud_drive_url": "https://pan.example.com/s/abc",
        "platforms": {
            "macos-arm64": {
                "url": "DX-Band-2026.12.5.1-macos-arm64-app.zip",
                "sha256": "abc123",
                "size": 700_000_000,
            }
        },
    }
    result = app_updater.parse_update_manifest(
        payload,
        current_version="2026.11.30.1",
        platform="macos-arm64",
        manifest_url="http://106.55.161.238/dxband-updates/latest.json",
    )
    assert result.update_available is True
    assert result.update is not None
    assert result.update.version == "2026.12.5.1"
    assert result.update.release_notes == "优化性能"
    assert result.update.cloud_drive_url == "https://pan.example.com/s/abc"
    assert result.update.artifact is not None
    assert (
        result.update.artifact.url
        == "http://106.55.161.238/dxband-updates/DX-Band-2026.12.5.1-macos-arm64-app.zip"
    )
    assert result.update.artifact.sha256 == "abc123"
    assert result.update.artifact.size == 700_000_000


def test_parse_update_manifest_accepts_cloud_drive_only() -> None:
    payload = {
        "version": "2026.12.5.1",
        "cloud_drive_url": "https://pan.example.com/s/xyz",
        "release_notes": "网盘更新",
    }
    result = app_updater.parse_update_manifest(
        payload,
        current_version="2026.11.30.1",
        platform="macos-arm64",
    )
    assert result.update_available is True
    assert result.update is not None
    assert result.update.cloud_drive_url == "https://pan.example.com/s/xyz"
    assert result.update.artifact is None


def test_parse_update_manifest_requires_cloud_drive_url() -> None:
    payload = {
        "version": "2026.12.5.1",
        "platforms": {
            "macos-arm64": {
                "url": "https://example.com/app.zip",
                "sha256": "abc",
            }
        },
    }
    with pytest.raises(app_updater.UpdateError, match="cloud_drive_url"):
        app_updater.parse_update_manifest(
            payload, current_version="2026.11.30.1", platform="macos-arm64"
        )


def test_parse_update_manifest_ignores_same_or_older_version() -> None:
    payload = {
        "version": "2026.11.30.1",
        "cloud_drive_url": "https://pan.example.com/s/abc",
    }
    same = app_updater.parse_update_manifest(
        payload, current_version="2026.11.30.1", platform="macos-arm64"
    )
    assert same.update_available is False
    assert same.update is None

    older = app_updater.parse_update_manifest(
        payload, current_version="2026.12.1.1", platform="macos-arm64"
    )
    assert older.update_available is False


class _FakeHTTPResponse:
    def __init__(self, data: bytes, *, status: int = 200) -> None:
        self._stream = io.BytesIO(data)
        self.status = status
        self.headers = {"Content-Length": str(len(data))}

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def test_download_update_verifies_sha256_and_skips_cached(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    content = b"fake-app-zip-payload" * 100
    digest = hashlib.sha256(content).hexdigest()
    update = app_updater.UpdateInfo(
        version="2026.12.5.1",
        release_notes="",
        platform="macos-arm64",
        cloud_drive_url="https://pan.example.com/s/abc",
        artifact=app_updater.UpdateArtifact(
            url="http://106.55.161.238/dxband-updates/DX-Band-2026.12.5.1-macos-arm64-app.zip",
            sha256=digest,
            size=len(content),
        ),
    )

    calls: list[Any] = []

    def fake_urlopen(request: Any, timeout: float = 30.0) -> _FakeHTTPResponse:
        calls.append(request)
        return _FakeHTTPResponse(content)

    monkeypatch.setattr(app_updater.urllib.request, "urlopen", fake_urlopen)

    progress_events: list[tuple[int, int | None]] = []
    downloaded = app_updater.download_update(
        update,
        destination_dir=tmp_path,
        progress_callback=lambda r, t: progress_events.append((r, t)),
    )
    assert downloaded.is_file()
    assert downloaded.read_bytes() == content
    assert len(calls) == 1
    assert progress_events[-1] == (len(content), len(content))

    # Second call reuses the verified file without network traffic.
    cached = app_updater.download_update(update, destination_dir=tmp_path)
    assert cached == downloaded
    assert len(calls) == 1


def test_download_update_resumes_partial_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    content = b"0123456789abcdef" * 20
    digest = hashlib.sha256(content).hexdigest()
    filename = "DX-Band-2026.12.5.1-macos-arm64-app.zip"
    partial = tmp_path / f"{filename}.partial"
    partial.write_bytes(content[:50])

    update = app_updater.UpdateInfo(
        version="2026.12.5.1",
        release_notes="",
        platform="macos-arm64",
        cloud_drive_url="https://pan.example.com/s/abc",
        artifact=app_updater.UpdateArtifact(
            url=f"http://106.55.161.238/dxband-updates/{filename}",
            sha256=digest,
            size=len(content),
        ),
    )

    seen_ranges: list[str | None] = []

    def fake_urlopen(request: Any, timeout: float = 30.0) -> _FakeHTTPResponse:
        seen_ranges.append(request.get_header("Range"))
        return _FakeHTTPResponse(content[50:], status=206)

    monkeypatch.setattr(app_updater.urllib.request, "urlopen", fake_urlopen)

    downloaded = app_updater.download_update(update, destination_dir=tmp_path)
    assert seen_ranges == ["bytes=50-"]
    assert downloaded.read_bytes() == content


def test_download_update_rejects_bad_sha256(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    update = app_updater.UpdateInfo(
        version="2026.12.5.1",
        release_notes="",
        platform="macos-arm64",
        cloud_drive_url="https://pan.example.com/s/abc",
        artifact=app_updater.UpdateArtifact(
            url="http://106.55.161.238/dxband-updates/app.zip",
            sha256="0" * 64,
            size=10,
        ),
    )
    monkeypatch.setattr(
        app_updater.urllib.request,
        "urlopen",
        lambda _req, timeout=30.0: _FakeHTTPResponse(b"corrupted!"),
    )
    with pytest.raises(app_updater.UpdateVerificationError):
        app_updater.download_update(update, destination_dir=tmp_path)
    assert not (tmp_path / "app.zip").exists()
    assert not (tmp_path / "app.zip.partial").exists()


def test_download_update_supports_cancellation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cancel = threading.Event()
    cancel.set()
    update = app_updater.UpdateInfo(
        version="2026.12.5.1",
        release_notes="",
        platform="macos-arm64",
        cloud_drive_url="https://pan.example.com/s/abc",
        artifact=app_updater.UpdateArtifact(
            url="http://106.55.161.238/dxband-updates/app.zip",
            sha256="0" * 64,
            size=10,
        ),
    )
    monkeypatch.setattr(
        app_updater.urllib.request,
        "urlopen",
        lambda _req, timeout=30.0: _FakeHTTPResponse(b"hello"),
    )
    with pytest.raises(app_updater.UpdateCancelledError):
        app_updater.download_update(update, destination_dir=tmp_path, cancel_event=cancel)


def test_locate_staged_payload_macos_and_windows(tmp_path: Path) -> None:
    mac_stage = tmp_path / "mac"
    mac_exe = mac_stage / "DX Band.app" / "Contents" / "MacOS" / "DX Band"
    mac_exe.parent.mkdir(parents=True)
    mac_exe.write_bytes(b"bin")
    assert (
        app_updater._locate_staged_payload(mac_stage, platform_name="darwin")
        == mac_stage / "DX Band.app"
    )

    win_stage = tmp_path / "win"
    win_exe = win_stage / "DX Band" / "DX Band.exe"
    win_exe.parent.mkdir(parents=True)
    win_exe.write_bytes(b"exe")
    assert (
        app_updater._locate_staged_payload(win_stage, platform_name="win32")
        == win_stage / "DX Band"
    )


def test_updater_scripts_include_backup_and_rollback(tmp_path: Path) -> None:
    mac_script = app_updater._build_macos_updater_script(
        old_pid=12345,
        target_app=Path("/Applications/DX Band.app"),
        staged_app=tmp_path / "DX Band.app",
        stage_dir=tmp_path,
        archive_path=tmp_path / "app.zip",
        script_path=tmp_path / "apply.sh",
    )
    assert "OLD_PID=12345" in mac_script
    assert 'mv "$TARGET" "$BACKUP"' in mac_script
    assert 'mv "$BACKUP" "$TARGET"' in mac_script
    assert 'open "$TARGET"' in mac_script

    win_script = app_updater._build_windows_updater_script(
        old_pid=67890,
        target_dir=Path(r"D:\DX Band"),
        staged_dir=tmp_path / "DX Band",
        stage_dir=tmp_path,
        archive_path=tmp_path / "app.zip",
        script_path=tmp_path / "apply.ps1",
    )
    assert "$OldPid = 67890" in win_script
    assert "Set-Location -LiteralPath" in win_script
    assert "Invoke-WithRetry" in win_script
    assert "$LogFile" in win_script
    assert "Move-Item -LiteralPath $Target -Destination $Backup -Force" in win_script
    assert "Move-Item -LiteralPath $Backup -Destination $Target -Force" in win_script
    assert "Start-Process -FilePath $Exe" in win_script


def test_stage_and_launch_updater_windows_uses_bom_cwd_and_cleans_stale(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    parent_dir = tmp_path / "测试用户" / "桌面"
    install_target = parent_dir / "DX Band"
    install_target.mkdir(parents=True)
    (install_target / "DX Band.exe").write_bytes(b"old-exe")

    stale_stage = parent_dir / ".dxband-update-stage-999"
    stale_stage.mkdir()
    (stale_stage / "old.txt").write_text("stale", encoding="utf-8")

    updates_dir = tmp_path / "updates"
    updates_dir.mkdir()
    stale_script = updates_dir / "apply_update_999.ps1"
    stale_script.write_text("stale", encoding="utf-8")

    logs_dir = tmp_path / "logs"

    archive_path = tmp_path / "update.zip"
    with zipfile.ZipFile(archive_path, "w") as zf:
        zf.writestr("DX Band/DX Band.exe", b"new-exe")

    popen_calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> object:
        popen_calls.append((cmd, kwargs))
        return object()

    monkeypatch.setattr(app_updater.sys, "platform", "win32")
    monkeypatch.setattr(app_updater, "updates_directory", lambda: updates_dir)
    monkeypatch.setattr(app_updater, "default_log_directory", lambda: logs_dir)
    monkeypatch.setattr(app_updater.subprocess, "Popen", fake_popen)

    script_path = app_updater.stage_and_launch_updater(
        archive_path,
        install_target=install_target,
        pid=1234,
        launch=True,
    )

    assert script_path == updates_dir / "apply_update_1234.ps1"
    raw = script_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    assert "测试用户" in text
    assert str(logs_dir / "updater_1234.log") in text
    assert len(popen_calls) == 1
    cmd, kwargs = popen_calls[0]
    assert kwargs["cwd"] == str(updates_dir)
    assert str(script_path) in cmd
    assert not stale_stage.exists()
    assert not stale_script.exists()


def test_ensure_directory_writable_raises_on_permission_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def raise_perm(*_args: Any, **_kwargs: Any) -> Any:
        raise PermissionError("denied")

    monkeypatch.setattr(app_updater.tempfile, "NamedTemporaryFile", raise_perm)
    with pytest.raises(app_updater.UpdateError, match="无写入权限"):
        app_updater._ensure_directory_writable(tmp_path)


def test_generate_update_manifest_merges_platforms_for_same_version(tmp_path: Path) -> None:
    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    sys.path.insert(0, str(scripts_dir))
    try:
        import generate_update_manifest
    finally:
        sys.path.remove(str(scripts_dir))

    manifest = tmp_path / "latest.json"
    mac_zip = tmp_path / "DX-Band-2026.12.5.1-macos-arm64-app.zip"
    win_zip = tmp_path / "DX-Band-2026.12.5.1-windows-x64-app.zip"
    mac_zip.write_bytes(b"mac-bytes")
    win_zip.write_bytes(b"win-bytes")

    generate_update_manifest.build_manifest(
        manifest_path=manifest,
        version="2026.12.5.1",
        platform="macos-arm64",
        artifact=mac_zip,
        base_url="http://106.55.161.238/dxband-updates",
        release_notes="修复若干问题",
        cloud_drive_url="https://pan.example.com/s/abc",
    )
    generate_update_manifest.build_manifest(
        manifest_path=manifest,
        version="2026.12.5.1",
        platform="windows-x64",
        artifact=win_zip,
        base_url="http://106.55.161.238/dxband-updates",
    )

    loaded = json.loads(manifest.read_text(encoding="utf-8"))
    assert loaded["version"] == "2026.12.5.1"
    assert loaded["release_notes"] == "修复若干问题"
    assert loaded["cloud_drive_url"] == "https://pan.example.com/s/abc"
    assert set(loaded["platforms"].keys()) == {"macos-arm64", "windows-x64"}
    assert loaded["platforms"]["macos-arm64"]["size"] == len(b"mac-bytes")
    assert loaded["platforms"]["windows-x64"]["size"] == len(b"win-bytes")


def test_generate_update_manifest_cloud_drive_only(tmp_path: Path) -> None:
    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    sys.path.insert(0, str(scripts_dir))
    try:
        import generate_update_manifest
    finally:
        sys.path.remove(str(scripts_dir))

    manifest = tmp_path / "latest.json"
    generate_update_manifest.build_manifest(
        manifest_path=manifest,
        version="2026.12.9.1",
        release_notes="仅网盘分发",
        cloud_drive_url="https://pan.example.com/s/only",
    )
    loaded = json.loads(manifest.read_text(encoding="utf-8"))
    assert loaded == {
        "version": "2026.12.9.1",
        "release_notes": "仅网盘分发",
        "cloud_drive_url": "https://pan.example.com/s/only",
    }
