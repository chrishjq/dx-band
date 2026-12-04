#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Assemble build/bundled-resources for macOS/Windows installers.

Copies available local caches when present; otherwise downloads from ModelScope,
the mainland static mirror, GitHub proxies, or upstream URLs.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "bundled-resources"
APP = OUT / "app-data"
HF = OUT / "huggingface" / "hub"
MIRROR = os.environ.get("DX_BAND_MODEL_MIRROR", "http://106.55.161.238/dxband-models").rstrip("/")
VERSION = "2026.11.30.1"

_FFMPEG_ASSETS = {
    "macos": {
        "ffmpeg": "ffmpeg-darwin-arm64.gz",
        "ffprobe": "ffprobe-darwin-arm64.gz",
        "names": ("ffmpeg", "ffprobe"),
    },
    "windows": {
        "ffmpeg": "ffmpeg-win32-x64.gz",
        "ffprobe": "ffprobe-win32-x64.gz",
        "names": ("ffmpeg.exe", "ffprobe.exe"),
    },
}


def _clear_proxy_env() -> None:
    for key in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        os.environ.pop(key, None)


def _download(url: str, destination: Path, *, timeout: float = 600) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".partial")
    print(f"  GET {url}", flush=True)
    request = urllib.request.Request(url, headers={"User-Agent": "DX-Band-Packager"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        expected = response.headers.get("Content-Length")
        total = int(expected) if expected and expected.isdigit() else None
        received = 0
        with temporary.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
                received += len(chunk)
                if total:
                    print(f"\r  {received / total:6.1%} {destination.name}", end="", flush=True)
        if total:
            print(flush=True)
    temporary.replace(destination)


def _copy_tree(source: Path, destination: Path) -> None:
    if destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, destination, symlinks=False)


def _ensure_file(path: Path, minimum_size: int = 1) -> bool:
    return path.is_file() and path.stat().st_size >= minimum_size


def stage_ffmpeg(platform: str, *, force: bool = False) -> None:
    print(f"== ffmpeg ({platform}) ==")
    assets = _FFMPEG_ASSETS[platform]
    bin_dir = APP / "ffmpeg" / "bin"
    names = assets["names"]
    targets = [bin_dir / name for name in names]
    if (
        not force
        and all(_ensure_file(path, 1_000_000) for path in targets)
    ):
        print("  skip (present)")
        return
    if bin_dir.exists():
        shutil.rmtree(bin_dir)
    base = "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1"
    with tempfile.TemporaryDirectory(prefix="dx-ffmpeg-") as tmp:
        root = Path(tmp)
        for key, filename in (("ffmpeg", assets["ffmpeg"]), ("ffprobe", assets["ffprobe"])):
            url = f"https://gh-proxy.com/{base}/{filename}"
            gz = root / f"{key}.gz"
            raw = root / key
            try:
                _download(url, gz)
            except Exception:
                _download(f"{base}/{filename}", gz)
            with gzip.open(gz, "rb") as src, raw.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            out_name = names[0] if key == "ffmpeg" else names[1]
            target = bin_dir / out_name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(raw, target)
            if platform != "windows":
                target.chmod(0o755)
    marker = bin_dir / ".platform"
    marker.write_text(platform + "\n", encoding="utf-8")
    print("  ok")


def stage_beat() -> None:
    print("== beat ==")
    destination = APP / "BeatThis" / "model" / "final0.ckpt"
    if _ensure_file(destination, 10_000_000):
        print("  skip (present)")
        return
    url = "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt"
    _download(url, destination)
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    expected = "8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331"
    if digest != expected:
        destination.unlink(missing_ok=True)
        raise RuntimeError(f"Beat This checksum mismatch: {digest}")
    print("  ok")


def stage_modelscope(model_id: str, destination: Path, *, ignore: list[str] | None = None) -> None:
    print(f"== modelscope {model_id} -> {destination} ==")
    if (destination / "config.json").is_file() or (
        destination / "configuration.json"
    ).is_file():
        # Fun-ASR uses configuration.json; SheetSage uses config.json.
        weights = list(destination.glob("*.safetensors")) + list(destination.glob("*.pt"))
        if weights or (destination / "model.safetensors").exists():
            print("  skip (present)")
            return
    os.environ.setdefault("MODELSCOPE_ENDPOINT", "https://www.modelscope.cn")
    from modelscope.hub.snapshot_download import snapshot_download

    destination.parent.mkdir(parents=True, exist_ok=True)
    kwargs: dict[object, object] = {
        "model_id": model_id,
        "revision": "master",
        "local_dir": str(destination),
        "max_workers": 1,
    }
    if ignore:
        kwargs["ignore_patterns"] = ignore
    snapshot_download(**kwargs)
    print("  ok")


def stage_fun_asr_code() -> None:
    print("== Fun-ASR code ==")
    root = APP / "Fun-ASR"
    files = (
        "model.py",
        "ctc.py",
        "tools/__init__.py",
        "tools/utils.py",
    )
    base = "https://raw.githubusercontent.com/FunAudioLLM/Fun-ASR/main/"
    for relative in files:
        destination = root / relative
        if destination.exists():
            continue
        for prefix in (
            "https://gh-proxy.com/",
            "https://ghproxy.net/",
            "",
        ):
            url = f"{prefix}{base}{relative}" if prefix else f"{base}{relative}"
            try:
                _download(url, destination, timeout=120)
                break
            except Exception as exc:
                print(f"  retry {relative}: {exc}")
        else:
            raise RuntimeError(f"failed to download Fun-ASR {relative}")
    print("  ok")


def stage_hf_repo(repo: str, local_cache: Path, *, revision: str | None = None) -> None:
    print(f"== hf cache {repo} ==")
    folder = f"models--{repo.replace('/', '--')}"
    destination = HF / folder
    if destination.exists():
        size = sum(f.stat().st_size for f in destination.rglob("*") if f.is_file())
        has_weight = (
            any(destination.rglob("*.safetensors"))
            or any(destination.rglob("*.onnx"))
            or any(destination.rglob("pytorch_model.bin"))
            or any(destination.rglob("*.yaml"))
        )
        if has_weight and size > 1_000_000:
            print(f"  skip (present, {size / 1e9:.2f} GB)")
            return
    if local_cache.is_dir():
        print(f"  copy {local_cache}")
        _copy_tree(local_cache, destination)
        print("  ok")
        return
    raise RuntimeError(f"missing local cache for {repo}: {local_cache}")


def stage_from_mirror(relative_root: str, files: list[str], hf_repo: str, revision: str) -> None:
    """Download mirror files into an HF hub snapshot layout."""
    print(f"== mirror {relative_root} ==")
    folder = HF / f"models--{hf_repo.replace('/', '--')}"
    snap = folder / "snapshots" / revision
    refs = folder / "refs"
    if all((snap / name).is_file() for name in files):
        print("  skip (present)")
        return
    snap.mkdir(parents=True, exist_ok=True)
    refs.mkdir(parents=True, exist_ok=True)
    for name in files:
        target = snap / name
        if target.is_file() and target.stat().st_size > 0:
            continue
        _download(f"{MIRROR}/{relative_root}/{name}", target)
    (refs / "main").write_text(revision + "\n", encoding="utf-8")
    print("  ok")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--platform",
        choices=("macos", "windows"),
        default="windows" if sys.platform == "win32" else "macos",
        help="Target OS for bundled FFmpeg binaries",
    )
    parser.add_argument(
        "--ffmpeg-only",
        action="store_true",
        help="Only refresh FFmpeg binaries (keep existing models)",
    )
    parser.add_argument(
        "--force-ffmpeg",
        action="store_true",
        help="Force re-downloading FFmpeg binaries even if already present",
    )
    args = parser.parse_args(argv)

    _clear_proxy_env()
    sys.path.insert(0, str(ROOT / "src"))
    OUT.mkdir(parents=True, exist_ok=True)
    APP.mkdir(parents=True, exist_ok=True)
    HF.mkdir(parents=True, exist_ok=True)

    marker = APP / "ffmpeg" / "bin" / ".platform"
    force_ffmpeg = True
    if marker.is_file() and marker.read_text(encoding="utf-8").strip() == args.platform:
        force_ffmpeg = False
    stage_ffmpeg(args.platform, force=force_ffmpeg or args.force_ffmpeg)

    if args.ffmpeg_only:
        (OUT / "manifest.json").write_text(
            json.dumps(
                {"version": VERSION, "platform": args.platform},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"Updated FFmpeg for {args.platform} in {OUT}")
        return 0

    home = Path.home()
    hf_hub = home / ".cache" / "huggingface" / "hub"

    stage_beat()
    stage_fun_asr_code()
    stage_modelscope(
        "FunAudioLLM/Fun-ASR-Nano-2512",
        APP / "Fun-ASR" / "model",
    )
    stage_modelscope(
        "m-a-p/SheetSage2",
        APP / "SheetSage2" / "model",
        ignore=[
            "render_assets/*",
            "benchmarks/*",
            "assets/*",
            "tests/*",
            "*.png",
            "*.mp3",
        ],
    )
    stage_modelscope("m-a-p/MERT-v2-FullSong", APP / "SheetSage2" / "mert")

    # Prefer local HF caches when complete; otherwise use the private mirror.
    demucs_cache = hf_hub / "models--adefossez--HTDemucs-6s"
    try:
        stage_hf_repo("adefossez/HTDemucs-6s", demucs_cache)
    except RuntimeError:
        stage_from_mirror(
            "demucs",
            ["htdemucs_6s.yaml", "5c90dfd2.safetensors"],
            "adefossez/HTDemucs-6s",
            "3c5ee475be622df764938de97e4281a7b07ffa58",
        )

    for repo, folder, revision, files, mirror_root in (
        (
            "parseh/aligner-zh",
            "models--parseh--aligner-zh",
            "920ed68179700a9380364a119744e046e04fb14d",
            [
                "model.int8.onnx",
                "vocab.json",
                "preprocessor_config.json",
                "meta.json",
            ],
            "aligner-zh",
        ),
        (
            "parseh/aligner-en",
            "models--parseh--aligner-en",
            "c0f8960268a23db8e3705ef24d3236e419739975",
            [
                "model.int8.onnx",
                "vocab.json",
                "preprocessor_config.json",
                "meta.json",
            ],
            "aligner-en",
        ),
        (
            "ctl/wav2vec2-large-xlsr-cantonese",
            "models--ctl--wav2vec2-large-xlsr-cantonese",
            "11cb21cb68b4ed15f4c6633494ae6cc90a89bc34",
            [
                "pytorch_model.bin",
                "config.json",
                "vocab.json",
                "preprocessor_config.json",
                "tokenizer_config.json",
                "special_tokens_map.json",
            ],
            "aligner-yue",
        ),
    ):
        local = hf_hub / folder
        try:
            stage_hf_repo(repo, local)
        except RuntimeError:
            stage_from_mirror(mirror_root, files, repo, revision)

    (OUT / "manifest.json").write_text(
        json.dumps(
            {"version": VERSION, "platform": args.platform},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    total = sum(path.stat().st_size for path in OUT.rglob("*") if path.is_file())
    print(f"Prepared {OUT} ({total / 1e9:.2f} GB) for {args.platform}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
