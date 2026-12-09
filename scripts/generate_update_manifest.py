#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Generate or update latest.json for app-only system updates."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

DEFAULT_BASE_URL = "http://106.55.161.238/dxband-updates"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(
    *,
    manifest_path: Path,
    version: str,
    platform: str | None = None,
    artifact: Path | None = None,
    base_url: str = DEFAULT_BASE_URL,
    release_notes: str = "",
    cloud_drive_url: str = "",
) -> dict[str, object]:
    if (platform is None) != (artifact is None):
        raise ValueError("platform and artifact must be provided together")
    if artifact is not None and not artifact.is_file():
        raise FileNotFoundError(f"Update artifact not found: {artifact}")

    existing: dict[str, object] = {}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("version") == version:
                existing = loaded
        except (OSError, json.JSONDecodeError):
            existing = {}

    raw_platforms = existing.get("platforms")
    platforms = dict(raw_platforms) if isinstance(raw_platforms, dict) else {}

    if platform is not None and artifact is not None:
        clean_base = base_url.rstrip("/")
        platforms[platform] = {
            "url": f"{clean_base}/{artifact.name}",
            "sha256": sha256_file(artifact),
            "size": artifact.stat().st_size,
        }

    notes = release_notes.strip() or str(existing.get("release_notes") or "").strip()
    resolved_cloud_drive = cloud_drive_url.strip() or str(
        existing.get("cloud_drive_url") or existing.get("download_url") or ""
    ).strip()
    payload: dict[str, object] = {
        "version": version,
        "release_notes": notes,
        "cloud_drive_url": resolved_cloud_drive,
    }
    if platforms:
        payload["platforms"] = platforms
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path, help="Output latest.json path")
    parser.add_argument("--version", required=True, help="Release version (YYYY.M.D[.rev])")
    parser.add_argument(
        "--platform",
        choices=("macos-arm64", "windows-x64"),
        help="Optional target platform key when also writing package metadata",
    )
    parser.add_argument("--artifact", type=Path, help="Optional update zip archive path")
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help="Public base URL where update packages are hosted (legacy direct download)",
    )
    parser.add_argument(
        "--cloud-drive-url",
        default="",
        help="Cloud drive / pan share URL shown in-app after update check",
    )
    parser.add_argument("--notes", default="", help="Optional release notes")
    args = parser.parse_args(argv)

    if (args.platform is None) != (args.artifact is None):
        parser.error("--platform and --artifact must be provided together")
    if args.platform is None and not args.cloud_drive_url.strip():
        parser.error("provide --cloud-drive-url, or both --platform and --artifact")

    payload = build_manifest(
        manifest_path=args.manifest,
        version=args.version,
        platform=args.platform,
        artifact=args.artifact,
        base_url=args.base_url,
        release_notes=args.notes,
        cloud_drive_url=args.cloud_drive_url,
    )
    print(f"Updated {args.manifest} ({args.version})")
    print(f"  cloud_drive_url: {payload.get('cloud_drive_url') or '(empty)'}")
    if args.platform is not None:
        platforms = payload.get("platforms")
        assert isinstance(platforms, dict)
        entry = platforms[args.platform]
        assert isinstance(entry, dict)
        print(f"  platform: {args.platform}")
        print(f"  url:      {entry['url']}")
        print(f"  size:     {entry['size']} bytes")
        print(f"  sha256:   {entry['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
