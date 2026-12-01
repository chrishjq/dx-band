# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only
# Build a portable Windows x64 zip (full or app-only update). Run from the repository root on Windows.
#
# Usage:
#   .\scripts\build_windows_release.ps1                    # Full portable zip (includes bundled-resources if present)
#   .\scripts\build_windows_release.ps1 -AppOnly           # App-only update zip (excludes models) + out\latest.json
param(
  [switch]$AppOnly,
  [string]$Notes = "",
  [string]$BaseUrl = "http://106.55.161.238/dxband-updates"
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
New-Item -ItemType Directory -Force -Path (Join-Path $Root "build") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Root "dist") | Out-Null

Write-Host "Syncing AI + packaging dependencies..."
uv sync --extra ai --extra packaging

$Version = uv run --no-sync python -c "import tomllib; from pathlib import Path; print(tomllib.loads(Path('pyproject.toml').read_text(encoding='utf-8'))['project']['version'])"
$BuildInfo = Join-Path $Root "src\dxband\_build_info.json"
# PowerShell 5.1's Set-Content -Encoding utf8 writes a BOM; PyInstaller rejects it.
$BuildInfoJson = "{`"version`":`"$Version`",`"platform`":`"windows-x64`"}"
[System.IO.File]::WriteAllText($BuildInfo, $BuildInfoJson, (New-Object System.Text.UTF8Encoding $false))

$DistDir = Join-Path $Root "dist"
$AppDirName = "DX Band"
$ZipName = if ($AppOnly) {
  "DX-Band-$Version-windows-x64-app.zip"
} else {
  "DX-Band-$Version-windows-x64.zip"
}
$ZipPath = Join-Path $DistDir $ZipName
$OutDir = Join-Path $Root "out"
$Bundled = Join-Path $Root "build\bundled-resources"
$Manifest = Join-Path $Bundled "manifest.json"

if ($AppOnly) {
  $env:DX_BAND_INCLUDE_MODELS = "0"
  Write-Host "Building DX Band $Version for Windows x64 (app-only update, no bundled models)..."
} else {
  $env:DX_BAND_INCLUDE_MODELS = "1"
  if ($env:DX_BAND_PREPARE_MODELS -eq "1") {
    Write-Host "Preparing bundled-resources for Windows..."
    uv run --no-sync python (Join-Path $Root "scripts\prepare_bundled_resources.py") --platform windows
  }

  if ((Test-Path $Bundled) -and (Test-Path $Manifest)) {
    Write-Host "Building DX Band $Version for Windows x64 (full portable build with bundled-resources)..."
    # Ensure FFmpeg binaries are the Windows builds even if models were staged on macOS.
    uv run --no-sync python (Join-Path $Root "scripts\prepare_bundled_resources.py") --platform windows --ffmpeg-only
  } else {
    Write-Host "Building DX Band $Version for Windows x64 (no bundled-resources staging dir)..."
    Write-Host "Tip: run scripts/prepare_bundled_resources.py --platform windows first"
  }
}

uv run --no-sync pyinstaller packaging/windows/dx_band.spec `
  --noconfirm `
  --clean `
  --distpath $DistDir `
  --workpath (Join-Path $Root "build\pyinstaller-windows")

$AppDir = Join-Path $DistDir $AppDirName
if (-not (Test-Path $AppDir)) {
  throw "Expected app folder missing: $AppDir"
}

if (Test-Path $ZipPath) {
  Remove-Item -Force $ZipPath
}
Compress-Archive -Path $AppDir -DestinationPath $ZipPath -CompressionLevel Optimal

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutZip = Join-Path $OutDir $ZipName
Copy-Item -Force $ZipPath $OutZip

Remove-Item -Force $BuildInfo -ErrorAction SilentlyContinue

if ($AppOnly) {
  $UpdateManifest = Join-Path $OutDir "latest.json"
  uv run --no-sync python (Join-Path $Root "scripts\generate_update_manifest.py") `
    --manifest $UpdateManifest `
    --version $Version `
    --platform windows-x64 `
    --artifact $OutZip `
    --base-url $BaseUrl `
    --notes $Notes

  Write-Host @"
Built app-only update:
  $AppDir
  $ZipPath
  $OutZip
  $UpdateManifest

Upload $ZipName and latest.json to: $BaseUrl/
"@
  exit 0
}

$BundleNote = if ((Test-Path $Bundled) -and (Test-Path $Manifest)) {
  "bundled-resources included: models seed on first launch; Settings hides them when complete."
} else {
  "No bundled-resources: after unpacking, open Settings to download models."
}

Write-Host @"
Built:
  $AppDir
  $ZipPath
  $OutZip

$BundleNote
Copy the zip from out\ back to the NAS out\ folder if you built on a local disk.
"@
