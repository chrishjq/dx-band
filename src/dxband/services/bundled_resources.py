# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Seed packaged resources into the persistent per-user data directory.

Frozen installers may ship a ``bundled-resources`` tree. On first launch (or when
the pack version advances), files are copied into application data / the local
Hugging Face cache so app updates do not need to re-download models.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

from dxband.creation.model_download import huggingface_home, list_model_role_status
from dxband.services.application_paths import default_application_data_root
from dxband.services.bundle_paths import is_frozen, meipass_root
from dxband.services.ffmpeg_tools import ffmpeg_status

logger = logging.getLogger(__name__)

MARKER_NAME = ".bundled-resources-version"
MANIFEST_NAME = "manifest.json"


def bundled_resources_root() -> Path | None:
    override = os.environ.get("DX_BAND_BUNDLED_RESOURCES")
    if override:
        path = Path(override).expanduser()
        return path if path.is_dir() else None
    if not is_frozen():
        return None
    try:
        candidate = meipass_root() / "bundled-resources"
    except RuntimeError:
        return None
    return candidate if candidate.is_dir() else None


def _marker_path() -> Path:
    return default_application_data_root() / MARKER_NAME


def _pack_version(root: Path) -> str:
    manifest = root / MANIFEST_NAME
    if manifest.is_file():
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        version = payload.get("version")
        if isinstance(version, str) and version.strip():
            return version.strip()
    return "embedded"


def resources_already_seeded(root: Path | None = None) -> bool:
    pack = root or bundled_resources_root()
    if pack is None:
        return False
    marker = _marker_path()
    if not marker.is_file():
        return False
    try:
        return marker.read_text(encoding="utf-8").strip() == _pack_version(pack)
    except OSError:
        return False


def creation_resources_complete() -> bool:
    """Return True when ffmpeg and every creation model role is ready."""
    if not ffmpeg_status().ready:
        return False
    return all(item.ready for item in list_model_role_status())


def should_show_creation_resources_settings() -> bool:
    """Packaged builds hide the download UI once resources are present."""
    if not is_frozen():
        return True
    if resources_already_seeded() and creation_resources_complete():
        return False
    # Incomplete package / first seed failure: keep repair downloads visible.
    return True


def _copy_tree(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.is_file():
        if destination.exists() or destination.is_symlink():
            destination.unlink()
        shutil.copy2(source, destination)
        return
    if destination.exists():
        # Replace file-by-file so upgrades can patch without wiping user extras.
        for path in source.rglob("*"):
            relative = path.relative_to(source)
            target = destination / relative
            if path.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            elif path.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists() or target.is_symlink():
                    if target.is_file() and target.stat().st_size == path.stat().st_size:
                        continue
                    target.unlink()
                shutil.copy2(path, target)
        return
    shutil.copytree(source, destination)


def seed_bundled_resources() -> bool:
    """Copy packaged resources into persistent locations. Returns True if seeded."""
    root = bundled_resources_root()
    if root is None:
        return False
    if resources_already_seeded(root):
        return False

    app_data_source = root / "app-data"
    hf_source = root / "huggingface"
    try:
        if app_data_source.is_dir():
            _copy_tree(app_data_source, default_application_data_root())
        if hf_source.is_dir():
            _copy_tree(hf_source, huggingface_home())
        marker = _marker_path()
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(_pack_version(root) + "\n", encoding="utf-8")
    except OSError as exc:
        logger.warning("bundled resource seed failed: %s", exc)
        return False
    return True
