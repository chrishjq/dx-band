# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""In-app system updater for app-only releases (without bundled models).

Models and FFmpeg live in per-user persistent directories, so system updates
only download and replace the application bundle / portable folder.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import platform as platform_module
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from dxband.services.application_paths import default_application_data_root, default_log_directory
from dxband.services.bundle_paths import is_frozen
from dxband.version import __version__, release_version_tuple

logger = logging.getLogger(__name__)

DEFAULT_UPDATE_BASE_URL = "http://106.55.161.238/dxband-updates"
UPDATE_URL_ENV = "DX_BAND_UPDATE_URL"
_CHUNK_SIZE = 512 * 1024


class UpdateError(RuntimeError):
    """Base error for system update operations."""


class UpdateCancelledError(UpdateError):
    """Raised when the user cancels an in-progress update download."""


class UpdateVerificationError(UpdateError):
    """Raised when a downloaded update archive fails integrity checks."""


@dataclass(frozen=True)
class UpdateArtifact:
    url: str
    sha256: str
    size: int = 0


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    release_notes: str
    platform: str
    cloud_drive_url: str
    artifact: UpdateArtifact | None = None


@dataclass(frozen=True)
class UpdateCheckResult:
    current_version: str
    update_available: bool
    update: UpdateInfo | None = None


def update_base_url() -> str:
    raw = os.environ.get(UPDATE_URL_ENV, DEFAULT_UPDATE_BASE_URL).strip()
    if not raw:
        return DEFAULT_UPDATE_BASE_URL
    return raw.rstrip("/")


def update_manifest_url() -> str:
    base = update_base_url()
    if base.lower().endswith(".json"):
        return base
    return f"{base}/latest.json"


def current_platform_key() -> str:
    """Return the release platform key (e.g. 'macos-arm64', 'windows-x64')."""
    build_info = Path(__file__).resolve().parents[1] / "_build_info.json"
    if build_info.is_file():
        try:
            payload = json.loads(build_info.read_text(encoding="utf-8"))
            value = str(payload.get("platform") or "").strip()
            if value:
                return value
        except (OSError, json.JSONDecodeError):
            pass
    machine = platform_module.machine().lower()
    if sys.platform == "darwin":
        arch = "arm64" if machine in {"arm64", "aarch64"} else "x64"
        return f"macos-{arch}"
    if sys.platform == "win32":
        arch = "arm64" if machine in {"arm64", "aarch64"} else "x64"
        return f"windows-{arch}"
    return f"{sys.platform}-{machine or 'unknown'}"


def updates_directory() -> Path:
    return default_application_data_root() / "updates"


def current_install_target(executable: Path | None = None) -> Path | None:
    """Return the installed app bundle (.app) or Windows app folder when frozen."""
    if executable is None:
        if not is_frozen():
            return None
        executable = Path(sys.executable)
    resolved = executable.resolve()
    if sys.platform == "darwin":
        for parent in (resolved, *resolved.parents):
            if parent.suffix == ".app":
                return parent
        return None
    if sys.platform == "win32":
        return resolved.parent
    return resolved.parent


def can_self_update() -> bool:
    return current_install_target() is not None


def format_size_mb(size_bytes: int) -> str:
    if size_bytes <= 0:
        return ""
    mb = size_bytes / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    return f"{mb:.0f} MB"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def parse_update_manifest(
    payload: object,
    *,
    current_version: str = __version__,
    platform: str | None = None,
    manifest_url: str | None = None,
) -> UpdateCheckResult:
    if not isinstance(payload, dict):
        raise UpdateError("更新清单格式无效")
    remote_version = str(payload.get("version") or "").strip()
    if not remote_version:
        raise UpdateError("更新清单缺少版本号")
    try:
        remote_tuple = release_version_tuple(remote_version)
        current_tuple = release_version_tuple(current_version)
    except ValueError as exc:
        raise UpdateError(f"更新版本号无效：{exc}") from exc

    if remote_tuple <= current_tuple:
        return UpdateCheckResult(
            current_version=current_version,
            update_available=False,
            update=None,
        )

    platform_key = platform or current_platform_key()
    entry: dict[str, object] | None = None
    platforms = payload.get("platforms")
    if isinstance(platforms, dict):
        raw_entry = platforms.get(platform_key)
        if isinstance(raw_entry, dict):
            entry = raw_entry

    cloud_drive_url = ""
    if entry is not None:
        cloud_drive_url = str(entry.get("cloud_drive_url") or "").strip()
    if not cloud_drive_url:
        cloud_drive_url = str(
            payload.get("cloud_drive_url") or payload.get("download_url") or ""
        ).strip()
    if not cloud_drive_url:
        raise UpdateError("更新清单缺少网盘下载地址（cloud_drive_url）")

    artifact: UpdateArtifact | None = None
    if entry is not None:
        raw_url = str(entry.get("url") or "").strip()
        expected_sha256 = str(entry.get("sha256") or "").strip().lower()
        raw_size = entry.get("size", 0)
        size = int(raw_size) if isinstance(raw_size, int) and raw_size > 0 else 0
        if raw_url and expected_sha256:
            resolved_url = urllib.parse.urljoin(manifest_url or update_manifest_url(), raw_url)
            artifact = UpdateArtifact(url=resolved_url, sha256=expected_sha256, size=size)

    notes = str(payload.get("release_notes") or "").strip()
    return UpdateCheckResult(
        current_version=current_version,
        update_available=True,
        update=UpdateInfo(
            version=remote_version,
            release_notes=notes,
            platform=platform_key,
            cloud_drive_url=cloud_drive_url,
            artifact=artifact,
        ),
    )


def check_for_update(
    *,
    current_version: str = __version__,
    platform: str | None = None,
    manifest_url: str | None = None,
    timeout: float = 15.0,
) -> UpdateCheckResult:
    url = manifest_url or update_manifest_url()
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"DX-Band/{current_version}",
            "Cache-Control": "no-cache",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise UpdateError(f"无法获取更新信息（HTTP {exc.code}）") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError(f"无法连接更新服务器：{exc}") from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise UpdateError("更新清单解析失败") from exc
    return parse_update_manifest(
        payload,
        current_version=current_version,
        platform=platform,
        manifest_url=url,
    )


def _archive_filename(update: UpdateInfo) -> str:
    if update.artifact is None:
        raise UpdateError("更新清单缺少可直接下载的更新包地址")
    parsed = urllib.parse.urlparse(update.artifact.url)
    name = Path(parsed.path).name
    if name:
        return name
    return f"DX-Band-{update.version}-{update.platform}-app.zip"


def download_update(
    update: UpdateInfo,
    *,
    destination_dir: Path | None = None,
    progress_callback: Callable[[int, int | None], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 30.0,
) -> Path:
    """Download the update archive with resume support and SHA-256 verification."""
    if update.artifact is None:
        raise UpdateError("当前更新仅提供网盘下载链接，不支持应用内自动下载")
    artifact = update.artifact
    target_dir = destination_dir or (updates_directory() / update.version)
    target_dir.mkdir(parents=True, exist_ok=True)
    final_path = target_dir / _archive_filename(update)
    expected_hash = artifact.sha256.lower()

    if final_path.is_file():
        if sha256_file(final_path).lower() == expected_hash:
            total = final_path.stat().st_size
            if progress_callback is not None:
                progress_callback(total, total)
            return final_path
        final_path.unlink(missing_ok=True)

    partial_path = final_path.with_suffix(final_path.suffix + ".partial")
    existing_size = partial_path.stat().st_size if partial_path.is_file() else 0

    headers = {"User-Agent": f"DX-Band/{__version__}"}
    if existing_size > 0:
        headers["Range"] = f"bytes={existing_size}-"

    request = urllib.request.Request(artifact.url, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and existing_size > 0:
            # Partial file exceeded remote size; restart from 0.
            partial_path.unlink(missing_ok=True)
            existing_size = 0
            retry_req = urllib.request.Request(
                artifact.url,
                headers={"User-Agent": f"DX-Band/{__version__}"},
            )
            try:
                response = urllib.request.urlopen(retry_req, timeout=timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as retry_exc:
                raise UpdateError(f"下载更新失败：{retry_exc}") from retry_exc
        else:
            raise UpdateError(f"下载更新失败（HTTP {exc.code}）") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError(f"下载更新失败：{exc}") from exc

    with response:
        status = getattr(response, "status", 200)
        resuming = status == 206 and existing_size > 0
        received = existing_size if resuming else 0
        content_length_raw = response.headers.get("Content-Length")
        content_length = (
            int(content_length_raw)
            if content_length_raw and content_length_raw.isdigit()
            else None
        )
        total_size: int | None
        if content_length is not None:
            total_size = received + content_length
        elif artifact.size > 0:
            total_size = artifact.size
        else:
            total_size = None

        if progress_callback is not None:
            progress_callback(received, total_size)

        mode = "ab" if resuming else "wb"
        try:
            with partial_path.open(mode) as handle:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateCancelledError("已取消下载更新")
                    chunk = response.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    handle.write(chunk)
                    received += len(chunk)
                    if progress_callback is not None:
                        progress_callback(received, total_size)
        except UpdateCancelledError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise UpdateError(f"下载更新中断：{exc}") from exc

    actual_hash = sha256_file(partial_path).lower()
    if actual_hash != expected_hash:
        partial_path.unlink(missing_ok=True)
        raise UpdateVerificationError("更新包校验失败，文件可能已损坏，请重新下载")

    partial_path.replace(final_path)
    return final_path


def _extract_archive(archive_path: Path, stage_dir: Path) -> None:
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    if sys.platform == "darwin":
        result = subprocess.run(
            ["/usr/bin/ditto", "-x", "-k", str(archive_path), str(stage_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise UpdateError(f"解压更新包失败：{result.stderr.strip() or 'ditto 错误'}")
        return

    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            archive.extractall(stage_dir)
    except (OSError, zipfile.BadZipFile) as exc:
        raise UpdateError(f"解压更新包失败：{exc}") from exc


def _locate_staged_payload(stage_dir: Path, *, platform_name: str | None = None) -> Path:
    plat = platform_name or sys.platform
    if plat == "darwin":
        candidates = sorted(stage_dir.glob("*.app"))
        if not candidates:
            candidates = sorted(stage_dir.glob("*/*.app"))
        for app_bundle in candidates:
            executable = app_bundle / "Contents" / "MacOS" / "DX Band"
            if executable.is_file():
                return app_bundle
        raise UpdateError("更新包内容不完整：未找到有效的 DX Band.app")

    if plat == "win32":
        direct_exe = stage_dir / "DX Band.exe"
        if direct_exe.is_file():
            return stage_dir
        for child in sorted(stage_dir.iterdir()):
            if child.is_dir() and (child / "DX Band.exe").is_file():
                return child
        raise UpdateError("更新包内容不完整：未找到 DX Band.exe")

    raise UpdateError(f"当前平台暂不支持自动替换更新：{plat}")


def _build_macos_updater_script(
    *,
    old_pid: int,
    target_app: Path,
    staged_app: Path,
    stage_dir: Path,
    archive_path: Path,
    script_path: Path,
) -> str:
    backup_app = target_app.with_name(f"{target_app.name}.bak")
    q = shlex.quote
    return "\n".join(
        (
            "#!/bin/sh",
            "set -eu",
            f"OLD_PID={old_pid}",
            f"TARGET={q(str(target_app))}",
            f"STAGED={q(str(staged_app))}",
            f"BACKUP={q(str(backup_app))}",
            f"STAGE_DIR={q(str(stage_dir))}",
            f"ARCHIVE={q(str(archive_path))}",
            f"SELF={q(str(script_path))}",
            "i=0",
            'while kill -0 "$OLD_PID" 2>/dev/null && [ "$i" -lt 60 ]; do',
            "  sleep 0.5",
            "  i=$((i + 1))",
            "done",
            'rm -rf "$BACKUP"',
            'mv "$TARGET" "$BACKUP"',
            'if ! mv "$STAGED" "$TARGET"; then',
            '  mv "$BACKUP" "$TARGET" || true',
            "  exit 1",
            "fi",
            'xattr -cr "$TARGET" 2>/dev/null || true',
            'rm -rf "$BACKUP" "$STAGE_DIR" "$ARCHIVE" || true',
            'open "$TARGET" >/dev/null 2>&1 || true',
            'rm -f "$SELF" || true',
            "",
        )
    )


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _ensure_directory_writable(directory: Path) -> None:
    """Verify actual write permission by creating and removing a probe file."""
    try:
        with tempfile.NamedTemporaryFile(
            dir=directory,
            prefix=".dxband-write-test-",
            delete=True,
        ):
            pass
    except OSError as exc:
        raise UpdateError(f"当前安装目录无写入权限：{directory}") from exc


def _cleanup_stale_update_artifacts(parent_dir: Path, updates_dir: Path) -> None:
    """Best-effort cleanup of leftovers from previously interrupted updates."""
    if parent_dir.is_dir():
        for entry in parent_dir.glob(".dxband-update-stage-*"):
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
    if updates_dir.is_dir():
        for pattern in ("apply_update_*.ps1", "apply_update_*.sh"):
            for script in updates_dir.glob(pattern):
                try:
                    script.unlink(missing_ok=True)
                except OSError:
                    pass


def _build_windows_updater_script(
    *,
    old_pid: int,
    target_dir: Path,
    staged_dir: Path,
    stage_dir: Path,
    archive_path: Path,
    script_path: Path,
    log_path: Path | None = None,
) -> str:
    backup_dir = target_dir.with_name(f"{target_dir.name}.bak")
    resolved_log_path = log_path or script_path.with_suffix(".log")
    return "\n".join(
        (
            "$ErrorActionPreference = 'Stop'",
            "Set-Location -LiteralPath ([System.IO.Path]::GetTempPath())",
            f"$OldPid = {old_pid}",
            f"$Target = {_ps_quote(str(target_dir))}",
            f"$Staged = {_ps_quote(str(staged_dir))}",
            f"$Backup = {_ps_quote(str(backup_dir))}",
            f"$StageRoot = {_ps_quote(str(stage_dir))}",
            f"$Archive = {_ps_quote(str(archive_path))}",
            f"$Self = {_ps_quote(str(script_path))}",
            f"$LogFile = {_ps_quote(str(resolved_log_path))}",
            "function Write-Log([string]$Message) {",
            "  try {",
            "    $logDir = Split-Path -Parent $LogFile",
            "    if ($logDir -and (-not (Test-Path -LiteralPath $logDir))) {",
            "      New-Item -ItemType Directory -Force -Path $logDir | Out-Null",
            "    }",
            "    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'",
            "    [System.IO.File]::AppendAllText($LogFile, \"[$stamp] $Message`r`n\", (New-Object System.Text.UTF8Encoding $false))",
            "  } catch {}",
            "}",
            "function Invoke-WithRetry([string]$Description, [scriptblock]$Action, [int]$Attempts = 20, [int]$DelayMs = 500) {",
            "  for ($attempt = 1; $attempt -le $Attempts; $attempt++) {",
            "    try {",
            "      & $Action",
            "      return",
            "    } catch {",
            "      if ($attempt -ge $Attempts) {",
            "        Write-Log \"$Description failed after $Attempts attempts: $($_.Exception.Message)\"",
            "        throw",
            "      }",
            "      Write-Log \"$Description attempt $attempt failed: $($_.Exception.Message)\"",
            "      Start-Sleep -Milliseconds $DelayMs",
            "    }",
            "  }",
            "}",
            'Write-Log "Starting update: Target=$Target Staged=$Staged OldPid=$OldPid"',
            "for ($i = 0; $i -lt 60; $i++) {",
            "  if (-not (Get-Process -Id $OldPid -ErrorAction SilentlyContinue)) { break }",
            "  Start-Sleep -Milliseconds 500",
            "}",
            "$targetPrefix = $Target.TrimEnd('\\', '/') + '\\'",
            "for ($i = 0; $i -lt 20; $i++) {",
            "  $blocking = @()",
            "  foreach ($proc in (Get-Process -ErrorAction SilentlyContinue)) {",
            "    try {",
            "      $procPath = $proc.Path",
            "      if ($procPath -and ($procPath.StartsWith($targetPrefix, [System.StringComparison]::OrdinalIgnoreCase) -or $procPath.Equals($Target, [System.StringComparison]::OrdinalIgnoreCase))) {",
            "        $blocking += $proc",
            "      }",
            "    } catch {}",
            "  }",
            "  if ($blocking.Count -eq 0) { break }",
            "  Write-Log ('Waiting for child processes under target: ' + (($blocking | ForEach-Object { \"$($_.ProcessName)($($_.Id))\" }) -join ', '))",
            "  Start-Sleep -Milliseconds 500",
            "}",
            "Start-Sleep -Milliseconds 500",
            "$Exe = Join-Path $Target 'DX Band.exe'",
            "try {",
            "  if (Test-Path -LiteralPath $Backup) {",
            "    Invoke-WithRetry 'Remove stale backup' { Remove-Item -LiteralPath $Backup -Recurse -Force }",
            "  }",
            "  Invoke-WithRetry 'Move current install to backup' { Move-Item -LiteralPath $Target -Destination $Backup -Force }",
            "  Invoke-WithRetry 'Move staged update to target' { Move-Item -LiteralPath $Staged -Destination $Target -Force }",
            "} catch {",
            '  Write-Log "Update replacement failed: $($_.Exception.Message)"',
            "  if ((Test-Path -LiteralPath $Backup) -and (-not (Test-Path -LiteralPath $Target))) {",
            "    try {",
            "      Invoke-WithRetry 'Rollback backup to target' { Move-Item -LiteralPath $Backup -Destination $Target -Force }",
            "      Write-Log 'Rolled back to previous version.'",
            "    } catch {",
            '      Write-Log "Rollback failed: $($_.Exception.Message)"',
            "    }",
            "  }",
            "  if (Test-Path -LiteralPath $Exe) {",
            "    try {",
            "      Start-Process -FilePath $Exe -WorkingDirectory $Target",
            "      Write-Log 'Relaunched existing version after failed update.'",
            "    } catch {",
            '      Write-Log "Failed to relaunch existing version: $($_.Exception.Message)"',
            "    }",
            "  }",
            "  exit 1",
            "}",
            "Write-Log 'Update files swapped successfully. Launching new version.'",
            "Start-Process -FilePath $Exe -WorkingDirectory $Target",
            "Remove-Item -LiteralPath $Backup -Recurse -Force -ErrorAction SilentlyContinue",
            "Remove-Item -LiteralPath $StageRoot -Recurse -Force -ErrorAction SilentlyContinue",
            "Remove-Item -LiteralPath $Archive -Force -ErrorAction SilentlyContinue",
            "Remove-Item -LiteralPath $Self -Force -ErrorAction SilentlyContinue",
            "",
        )
    )


def stage_and_launch_updater(
    archive_path: Path,
    *,
    install_target: Path | None = None,
    pid: int | None = None,
    launch: bool = True,
) -> Path:
    """Extract archive, validate payload, and launch detached replacement helper."""
    target = install_target or current_install_target()
    if target is None or not target.exists():
        raise UpdateError("仅支持在已安装的正式版应用中执行自动更新")
    _ensure_directory_writable(target.parent)
    if target.is_dir():
        _ensure_directory_writable(target)

    updates_dir = updates_directory()
    _cleanup_stale_update_artifacts(target.parent, updates_dir)

    current_pid = os.getpid() if pid is None else pid
    stage_dir = target.parent / f".dxband-update-stage-{current_pid}"
    _extract_archive(archive_path, stage_dir)
    staged_payload = _locate_staged_payload(stage_dir)

    if sys.platform == "darwin":
        subprocess.run(
            ["/usr/bin/xattr", "-cr", str(staged_payload)],
            capture_output=True,
            check=False,
        )
        script_path = updates_dir / f"apply_update_{current_pid}.sh"
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(
            _build_macos_updater_script(
                old_pid=current_pid,
                target_app=target,
                staged_app=staged_payload,
                stage_dir=stage_dir,
                archive_path=archive_path,
                script_path=script_path,
            ),
            encoding="utf-8",
        )
        script_path.chmod(0o700)
        if launch:
            subprocess.Popen(
                ["/bin/sh", str(script_path)],
                cwd=str(script_path.parent),
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        return script_path

    if sys.platform == "win32":
        script_path = updates_dir / f"apply_update_{current_pid}.ps1"
        script_path.parent.mkdir(parents=True, exist_ok=True)
        log_path = default_log_directory() / f"updater_{current_pid}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(
            _build_windows_updater_script(
                old_pid=current_pid,
                target_dir=target,
                staged_dir=staged_payload,
                stage_dir=stage_dir,
                archive_path=archive_path,
                script_path=script_path,
                log_path=log_path,
            ),
            encoding="utf-8-sig",
        )
        if launch:
            flags = (
                getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
            subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-WindowStyle",
                    "Hidden",
                    "-File",
                    str(script_path),
                ],
                cwd=str(script_path.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
        return script_path

    raise UpdateError(f"当前平台暂不支持自动更新：{sys.platform}")
