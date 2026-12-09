#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only
#
# Usage:
#   ./scripts/build_macos_release.sh               # Full installer (.dmg, includes bundled-resources if present)
#   ./scripts/build_macos_release.sh --full        # Full installer (.dmg, includes bundled-resources)
#   ./scripts/build_macos_release.sh --app-only    # App-only update zip (excludes models) + dist/latest.json
set -euo pipefail

MODE="full"
RELEASE_NOTES="${DX_BAND_RELEASE_NOTES:-}"
UPDATE_BASE_URL="${DX_BAND_UPDATE_BASE_URL:-http://106.55.161.238/dxband-updates}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --app-only|--update)
      MODE="app-only"
      shift
      ;;
    --full)
      MODE="full"
      shift
      ;;
    --notes)
      RELEASE_NOTES="${2:-}"
      shift 2
      ;;
    --base-url)
      UPDATE_BASE_URL="${2:-$UPDATE_BASE_URL}"
      shift 2
      ;;
    -h|--help)
      echo "Usage: $0 [--full | --app-only] [--notes 'text'] [--base-url 'http://...']"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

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
UPDATE_ZIP_NAME="DX-Band-${VERSION}-macos-arm64-app.zip"
INSTALLER_NAME="双击安装 DX Band.command"

BUNDLED="$ROOT/build/bundled-resources"
if [[ "$MODE" == "app-only" ]]; then
  export DX_BAND_INCLUDE_MODELS=0
  echo "Building DX Band ${VERSION} for macOS arm64 (app-only update, no bundled models)…"
else
  export DX_BAND_INCLUDE_MODELS=1
  if [[ "${DX_BAND_PREPARE_MODELS:-0}" == "1" ]]; then
    echo "Preparing bundled-resources…"
    uv run --no-sync python "$ROOT/scripts/prepare_bundled_resources.py"
  fi
  if [[ -d "$BUNDLED" && -f "$BUNDLED/manifest.json" ]]; then
    echo "Building DX Band ${VERSION} for macOS arm64 (full installer with bundled-resources)…"
    du -sh "$BUNDLED" || true
  else
    echo "Building DX Band ${VERSION} for macOS arm64 (no bundled-resources staging dir)…"
    echo "Tip: run scripts/prepare_bundled_resources.py or DX_BAND_PREPARE_MODELS=1"
  fi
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

if [[ "$MODE" == "app-only" ]]; then
  rm -f "$DIST_DIR/$UPDATE_ZIP_NAME"
  echo "Archiving ${UPDATE_ZIP_NAME}..."
  ditto -c -k --sequesterRsrc --keepParent "$DIST_DIR/$APP_NAME" "$DIST_DIR/$UPDATE_ZIP_NAME"

  MANIFEST_PATH="$DIST_DIR/latest.json"
  uv run --no-sync python "$ROOT/scripts/generate_update_manifest.py" \
    --manifest "$MANIFEST_PATH" \
    --version "$VERSION" \
    --platform macos-arm64 \
    --artifact "$DIST_DIR/$UPDATE_ZIP_NAME" \
    --base-url "$UPDATE_BASE_URL" \
    --notes "$RELEASE_NOTES"

  {
    echo "Built app-only update:"
    echo "  $DIST_DIR/$APP_NAME"
    echo "  $DIST_DIR/$UPDATE_ZIP_NAME"
    echo "  $MANIFEST_PATH"
    echo
    echo "1) Upload $UPDATE_ZIP_NAME to your cloud drive"
    echo "2) Set cloud_drive_url in $MANIFEST_PATH (or regenerate with --cloud-drive-url)"
    echo "3) Upload latest.json to: ${UPDATE_BASE_URL}/"
  }
  exit 0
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
  if [[ -d "$BUNDLED" && -f "$BUNDLED/manifest.json" ]]; then
    echo "bundled-resources included: models seed on first launch; Settings hides them when complete."
  else
    echo "No bundled-resources staging dir: download from Settings after install."
  fi
}
