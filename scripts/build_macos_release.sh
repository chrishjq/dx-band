#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p "$ROOT/build" "$ROOT/dist"

echo "Syncing AI + packaging dependencies…"
uv sync --extra ai --extra packaging

VERSION="$(
  uv run --no-sync python - <<'PY'
import tomllib
from pathlib import Path
print(tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"])
PY
)"

BUILD_INFO="src/dxband/_build_info.json"
printf '{"version":"%s","platform":"macos-arm64"}\n' "$VERSION" >"$BUILD_INFO"
trap 'rm -f "$BUILD_INFO"' EXIT

DIST_DIR="$ROOT/dist"
APP_NAME="DX Band.app"
DMG_NAME="DX-Band-${VERSION}-macos-arm64.dmg"
INSTALLER_NAME="双击安装 DX Band.command"

BUNDLED="$ROOT/build/bundled-resources"
if [[ "${DX_BAND_PREPARE_MODELS:-0}" == "1" ]]; then
  echo "Preparing bundled-resources…"
  uv run --no-sync python "$ROOT/scripts/prepare_bundled_resources.py"
fi
if [[ -d "$BUNDLED" && -f "$BUNDLED/manifest.json" ]]; then
  echo "Building DX Band ${VERSION} for macOS arm64 (with bundled-resources)…"
  du -sh "$BUNDLED" || true
else
  echo "Building DX Band ${VERSION} for macOS arm64 (no bundled-resources staging dir)…"
  echo "Tip: run scripts/prepare_bundled_resources.py or DX_BAND_PREPARE_MODELS=1"
fi
uv run --no-sync pyinstaller packaging/macos/dx_band.spec \
  --noconfirm \
  --clean \
  --distpath "$DIST_DIR" \
  --workpath "$ROOT/build/pyinstaller"

if [[ ! -d "$DIST_DIR/$APP_NAME" ]]; then
  echo "error: expected $DIST_DIR/$APP_NAME" >&2
  exit 1
fi

rm -f "$DIST_DIR/$DMG_NAME"

STAGE="$ROOT/build/dmg-stage"
rm -rf "$STAGE"
mkdir -p "$STAGE/.payload"
# Finder hides dotfolders by default — DMG shows only the installer.
ditto "$DIST_DIR/$APP_NAME" "$STAGE/.payload/$APP_NAME"
cp "$ROOT/packaging/macos/$INSTALLER_NAME" "$STAGE/$INSTALLER_NAME"
chmod +x "$STAGE/$INSTALLER_NAME"
# First-open of .command from a DMG can still be quarantined; clear on the volume copy.
xattr -cr "$STAGE/$INSTALLER_NAME" 2>/dev/null || true

hdiutil create \
  -volname "DX Band" \
  -srcfolder "$STAGE" \
  -ov \
  -format UDZO \
  "$DIST_DIR/$DMG_NAME"
rm -rf "$STAGE"

{
  echo "Built:"
  echo "  $DIST_DIR/$APP_NAME"
  echo "  $DIST_DIR/$DMG_NAME"
  echo
  echo "DMG shows one icon: ${INSTALLER_NAME}"
  echo "Double-click it to install into Applications and clear quarantine."
  echo "Upload only the .dmg to GitHub Releases."
  if [[ -d "$BUNDLED" && -f "$BUNDLED/manifest.json" ]]; then
    echo "bundled-resources included: models seed on first launch; Settings hides them when complete."
  else
    echo "No bundled-resources staging dir: download from Settings after install."
  fi
}
