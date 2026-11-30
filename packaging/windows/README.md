# Windows portable build

Produces `DX-Band-<version>-windows-x64.zip`. End users unzip and run `DX Band.exe`.

When `build/bundled-resources` is present, model weights and Windows FFmpeg are packaged and seeded into the per-user data directory on first launch.

## Requirements

- 64-bit Windows
- Python 3.11 or 3.12
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Enough free disk for PyInstaller + models (plan for ~25 GB during build)

Build on a local disk when possible; network shares are slower and less reliable for PyInstaller.

## Build

From the repository root in PowerShell:

```powershell
# If models were prepared on macOS, refresh Windows FFmpeg only (done automatically by the build script):
# uv run python .\scripts\prepare_bundled_resources.py --platform windows --ffmpeg-only

# Or prepare everything on this machine:
# uv run python .\scripts\prepare_bundled_resources.py --platform windows

.\scripts\build_windows_release.ps1
```

To force a full model refresh before building:

```powershell
$env:DX_BAND_PREPARE_MODELS = "1"
.\scripts\build_windows_release.ps1
```

Outputs:

- `dist\DX Band\` — unpacked app folder
- `dist\DX-Band-<version>-windows-x64.zip`
- `out\DX-Band-<version>-windows-x64.zip` — copy of the zip for handoff

If the zip includes bundled resources, the first launch seeds them locally and Settings hides the model list when complete. Otherwise open **Settings → Creation Resources** and download missing items.
