#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Package a PyInstaller Windows app directory into a ZIP64 archive.

Streams incompressible model weights and media with ``ZIP_STORED`` while
compressing code and small assets with fast ``ZIP_DEFLATED`` (level 1). When
``--bundled-resources`` is supplied, it is streamed straight into the archive's
``DX Band/_internal/bundled-resources`` (or ``DX Band/bundled-resources``) path
without copying 8+ GB on disk first.
"""

from __future__ import annotations

import argparse
import os
import time
import zipfile
from pathlib import Path

STORED_SUFFIXES: frozenset[str] = frozenset(
    {
        ".safetensors",
        ".ckpt",
        ".bin",
        ".onnx",
        ".pt",
        ".pth",
        ".mp4",
        ".mov",
        ".m4v",
        ".webm",
        ".mp3",
        ".wav",
        ".flac",
        ".png",
        ".jpg",
        ".jpeg",
        ".zip",
        ".gz",
        ".xz",
        ".7z",
    }
)


def _compress_type_for(path: Path) -> int:
    if path.suffix.lower() in STORED_SUFFIXES:
        return zipfile.ZIP_STORED
    return zipfile.ZIP_DEFLATED


def _should_skip_bundled_subdir(relative: Path) -> bool:
    parts = relative.parts
    return (len(parts) >= 2 and parts[0] == "_internal" and parts[1] == "bundled-resources") or (
        len(parts) >= 1 and parts[0] == "bundled-resources"
    )


def _write_tree(
    archive: zipfile.ZipFile,
    source_root: Path,
    arc_prefix: str,
    *,
    skip_bundled: bool = False,
) -> int:
    count = 0
    for dirpath, dirnames, filenames in os.walk(source_root):
        dirnames.sort()
        filenames.sort()
        current_dir = Path(dirpath)
        rel_dir = current_dir.relative_to(source_root)
        if skip_bundled and _should_skip_bundled_subdir(rel_dir):
            dirnames.clear()
            continue
        if skip_bundled:
            dirnames[:] = [
                name
                for name in dirnames
                if not _should_skip_bundled_subdir(rel_dir / name)
            ]
        for filename in filenames:
            file_path = current_dir / filename
            if not file_path.is_file():
                continue
            rel_file = rel_dir / filename
            if skip_bundled and _should_skip_bundled_subdir(rel_file):
                continue
            arcname = f"{arc_prefix}/{rel_file.as_posix()}"
            archive.write(file_path, arcname=arcname, compress_type=_compress_type_for(file_path))
            count += 1
    return count


def pack_windows_zip(
    *,
    app_dir: Path,
    output_zip: Path,
    bundled_resources: Path | None = None,
) -> Path:
    """Create a ZIP64 archive containing ``app_dir`` and optional ``bundled_resources``."""
    if not app_dir.is_dir():
        raise FileNotFoundError(f"App directory not found: {app_dir}")
    if bundled_resources is not None:
        manifest = bundled_resources / "manifest.json"
        if not manifest.is_file():
            raise FileNotFoundError(f"Bundled resources manifest not found: {manifest}")

    output_zip.parent.mkdir(parents=True, exist_ok=True)
    temp_zip = output_zip.with_suffix(output_zip.suffix + ".tmp")
    if temp_zip.exists():
        temp_zip.unlink()

    root_name = app_dir.name
    start = time.monotonic()
    file_count = 0
    try:
        with zipfile.ZipFile(
            temp_zip,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=1,
            allowZip64=True,
        ) as archive:
            file_count += _write_tree(
                archive,
                app_dir,
                root_name,
                skip_bundled=bundled_resources is not None,
            )
            if bundled_resources is not None:
                bundled_prefix = (
                    f"{root_name}/_internal/bundled-resources"
                    if (app_dir / "_internal").is_dir()
                    else f"{root_name}/bundled-resources"
                )
                file_count += _write_tree(archive, bundled_resources, bundled_prefix)
        temp_zip.replace(output_zip)
    except Exception:
        temp_zip.unlink(missing_ok=True)
        raise

    elapsed = time.monotonic() - start
    size_bytes = output_zip.stat().st_size
    size_text = (
        f"{size_bytes / (1024 ** 3):.2f} GB"
        if size_bytes >= 1024 ** 3
        else f"{size_bytes / (1024 ** 2):.1f} MB"
    )
    print(
        f"Packed {output_zip.name}: {file_count} files, {size_text} in {elapsed:.1f}s",
        flush=True,
    )
    return output_zip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-dir", required=True, type=Path, help="PyInstaller dist/DX Band dir")
    parser.add_argument("--output", required=True, type=Path, help="Destination .zip file path")
    parser.add_argument(
        "--bundled-resources",
        type=Path,
        default=None,
        help="Optional build/bundled-resources directory to stream into the full installer zip",
    )
    args = parser.parse_args(argv)
    pack_windows_zip(
        app_dir=args.app_dir,
        output_zip=args.output,
        bundled_resources=args.bundled_resources,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
