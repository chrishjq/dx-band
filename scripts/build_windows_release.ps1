# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only
# Build Windows x64 zip packages (full, app-only update, or both in one pass).
#
# Usage:
#   .\scripts\build_windows_release.ps1                    # Full portable zip (streams bundled-resources without copying)
#   .\scripts\build_windows_release.ps1 -AppOnly           # App-only update zip + out\latest.json
#   .\scripts\build_windows_release.ps1 -Both              # Build BOTH app-only update zip and full zip in one PyInstaller run
#   .\scripts\build_windows_release.ps1 -Both -Clean       # Force clean PyInstaller cache before building
param(
  [switch]$AppOnly,
  [switch]$Both,
  [switch]$Clean,
  [switch]$SkipSync,
  [string]$Notes = "",
  [string]$BaseUrl = "http://106.55.161.238/dxband-updates"
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
New-Item -ItemType Directory -Force -Path (Join-Path $Root "build") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Root "dist") | Out-Null

if (-not $SkipSync) {
  Write-Host "Syncing AI + packaging dependencies..."
  uv sync --extra ai --extra packaging
} else {
  Write-Host "Skipping uv sync (-SkipSync)..."
}

$Version = uv run --no-sync python -c "import tomllib; from pathlib import Path; print(tomllib.loads(Path('pyproject.toml').read_text(encoding='utf-8'))['project']['version'])"
$BuildInfo = Join-Path $Root "src\dxband\_build_info.json"
# PowerShell 5.1's Set-Content -Encoding utf8 writes a BOM; PyInstaller rejects it.
$BuildInfoJson = "{`"version`":`"$Version`",`"platform`":`"windows-x64`"}"
[System.IO.File]::WriteAllText($BuildInfo, $BuildInfoJson, (New-Object System.Text.UTF8Encoding $false))

$DistDir = Join-Path $Root "dist"
$AppDirName = "DX Band"
$AppDir = Join-Path $DistDir $AppDirName
$OutDir = Join-Path $Root "out"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$Bundled = Join-Path $Root "build\bundled-resources"
$Manifest = Join-Path $Bundled "manifest.json"
$PackScript = Join-Path $Root "scripts\pack_windows_zip.py"

$BuildAppOnly = $AppOnly -or $Both
$BuildFull = (-not $AppOnly) -or $Both

try {
  # Never let PyInstaller copy 8+ GB of model weights into dist\; pack_windows_zip.py streams them directly.
  $env:DX_BAND_INCLUDE_MODELS = "0"

  if ($BuildFull) {
    if ($env:DX_BAND_PREPARE_MODELS -eq "1") {
      Write-Host "Preparing bundled-resources for Windows..."
      uv run --no-sync python (Join-Path $Root "scripts\prepare_bundled_resources.py") --platform windows
    }

    if ((Test-Path $Bundled) -and (Test-Path $Manifest)) {
      Write-Host "Checking Windows FFmpeg in bundled-resources..."
      uv run --no-sync python (Join-Path $Root "scripts\prepare_bundled_resources.py") --platform windows --ffmpeg-only
    } else {
      Write-Host "No bundled-resources staging dir found; full zip will exclude models."
      Write-Host "Tip: run scripts/prepare_bundled_resources.py --platform windows first"
    }
  }

  Write-Host "Building DX Band $Version for Windows x64 via PyInstaller..."
  $PyInstallerArgs = @(
    "run", "--no-sync", "pyinstaller", "packaging/windows/dx_band.spec",
    "--noconfirm",
    "--distpath", $DistDir,
    "--workpath", (Join-Path $Root "build\pyinstaller-windows")
  )
  if ($Clean) {
    $PyInstallerArgs += "--clean"
  }
  & uv @PyInstallerArgs
  if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
  }

  if (-not (Test-Path $AppDir)) {
    throw "Expected app folder missing: $AppDir"
  }

  $Outputs = @()

  if ($BuildAppOnly) {
    $AppZipName = "DX-Band-$Version-windows-x64-app.zip"
    $AppZipPath = Join-Path $DistDir $AppZipName
    $OutAppZip = Join-Path $OutDir $AppZipName
    Write-Host "Packing app-only update archive $AppZipName..."
    uv run --no-sync python $PackScript --app-dir $AppDir --output $AppZipPath
    Copy-Item -Force $AppZipPath $OutAppZip

    $UpdateManifest = Join-Path $OutDir "latest.json"
    uv run --no-sync python (Join-Path $Root "scripts\generate_update_manifest.py") `
      --manifest $UpdateManifest `
      --version $Version `
      --platform windows-x64 `
      --artifact $OutAppZip `
      --base-url $BaseUrl `
      --notes $Notes

    $Outputs += $OutAppZip
    $Outputs += $UpdateManifest
  }

  if ($BuildFull) {
    $FullZipName = "DX-Band-$Version-windows-x64.zip"
    $FullZipPath = Join-Path $DistDir $FullZipName
    $OutFullZip = Join-Path $OutDir $FullZipName
    if ((Test-Path $Bundled) -and (Test-Path $Manifest)) {
      Write-Host "Packing full portable archive $FullZipName (streaming bundled-resources)..."
      uv run --no-sync python $PackScript --app-dir $AppDir --output $FullZipPath --bundled-resources $Bundled
    } else {
      Write-Host "Packing portable archive $FullZipName (no bundled-resources)..."
      uv run --no-sync python $PackScript --app-dir $AppDir --output $FullZipPath
    }
    Copy-Item -Force $FullZipPath $OutFullZip
    $Outputs += $OutFullZip
  }
} finally {
  Remove-Item -Force $BuildInfo -ErrorAction SilentlyContinue
}

$BundleNote = if ($BuildFull) {
  if ((Test-Path $Bundled) -and (Test-Path $Manifest)) {
    "bundled-resources included: models seed on first launch; Settings hides them when complete."
  } else {
    "No bundled-resources: after unpacking, open Settings to download models."
  }
} else {
  "App-only update build complete. Upload the -app.zip to your cloud drive, set cloud_drive_url in latest.json, then upload latest.json to: $BaseUrl/"
}

Write-Host ""
Write-Host "Built outputs in out\:"
foreach ($Item in $Outputs) {
  Write-Host "  $Item"
}
Write-Host ""
Write-Host $BundleNote
