# DX Band 编译与发布说明

本文档说明如何编译、打包 **DX Band（大象乐队工作站）** 的 macOS 与 Windows 发行版，以及如何发布应用内「更新系统」使用的轻量主程序更新包。

---

## 1. 两种构建产物说明

DX Band 采用「首次完整安装 + 后续主程序轻量更新」的分发模式：

| 产物类型 | 是否包含模型权重与 FFmpeg | 体积参考 | 适用场景 |
| --- | --- | --- | --- |
| **完整安装包（Full）** | 包含（`build/bundled-resources`） | 约 8.3 GB | 新用户首次离线安装；首次启动自动将模型释放到用户持久化目录 |
| **主程序更新包（App-only）** | **不包含** | macOS ~800 MB / Windows ~660 MB | 上传到网盘后，由软件内「检查更新」展示网盘链接供老用户下载升级 |

> 平时发版本：构建 **主程序更新包（App-only）** → 上传网盘 → 在 `latest.json` 写入版本号与 `cloud_drive_url` → 上传 `latest.json` 到更新服务器。仅当模型有变更或需要更新新用户首装包时，才需要重新打包完整安装包。

---

## 2. 基础环境要求

- **Python**：`3.11` 或 `3.12`（`pyproject.toml` 要求 `>=3.11,<3.13`）
- **包管理工具**：[uv](https://docs.astral.sh/uv/getting-started/installation/)
- **目标平台**：
  - macOS：Apple Silicon（`macos-arm64`）
  - Windows：64 位 Windows（`windows-x64`）
- **磁盘空间**：
  - 仅打主程序更新包：建议预留 **10 GB** 以上
  - 打含模型的完整包：建议预留 **25 GB** 以上（`build/bundled-resources` 约 8.7 GB + PyInstaller 中间产物 + 最终压缩包）

---

## 3. 发布前修改版本号

在仓库根目录的 `pyproject.toml` 中更新 `project.version`：

```toml
[project]
version = "2026.12.2.1"
```

版本号必须严格遵循 `YYYY.M.D` 或 `YYYY.M.D.修订号` 格式（修订号从 `1` 开始，不能为 `0`），应用内更新器会按此规则比较版本高低。

---

## 4. 准备内置模型资源（仅打完整包时需要）

如果只打主程序更新包（`--app-only` / `-AppOnly`），可**直接跳过本节**。

准备 `build/bundled-resources/`（包含 FFmpeg 与全部 AI 模型权重）：

```bash
# macOS（准备模型 + macOS FFmpeg）
uv run python scripts/prepare_bundled_resources.py --platform macos

# Windows（如已在 macOS 准备好模型，仅刷新 Windows 版 FFmpeg 即可）
uv run python scripts/prepare_bundled_resources.py --platform windows --ffmpeg-only

# Windows（从零准备全部模型 + Windows FFmpeg）
uv run python scripts/prepare_bundled_resources.py --platform windows
```

---

## 5. macOS 编译与打包（Apple Silicon）

在仓库根目录执行：

### 5.1 构建主程序更新包（日常发布推荐）

```bash
./scripts/build_macos_release.sh --app-only --notes "本次更新说明"
```

构建产物位于 `dist/`：
- `dist/DX Band.app`：不含模型的主程序包
- `dist/DX-Band-<版本号>-macos-arm64-app.zip`：供「更新系统」下载的主程序更新包
- `dist/latest.json`：自动生成的版本清单（含 `macos-arm64` 的 URL、文件大小与 SHA-256）

### 5.2 构建首次完整安装包（含模型）

```bash
# 使用已准备好的 build/bundled-resources
./scripts/build_macos_release.sh --full

# 若尚未准备模型，可先自动准备再打包
DX_BAND_PREPARE_MODELS=1 ./scripts/build_macos_release.sh --full
```

构建产物位于 `dist/`：
- `dist/DX-Band-<版本号>-macos-arm64.dmg`：内含「双击安装 DX Band.command」，用户双击即可自动安装到 `/Applications` 并清除隔离属性。

---

## 6. Windows 编译与打包（x64）

### 6.1 从 macOS 同步源码到 Windows 构建目录（可选）

如果使用 NAS / 共享目录中转到 Windows 构建机：

```bash
./scripts/sync_to_nas_windows_build.sh /Volumes/ssd-2/song
```

在 Windows 上建议先将仓库复制到本地磁盘（如 `D:\dx-band-build`）再编译，速度更快且避免 SMB 文件锁问题。

### 6.2 一次同时构建完整包与更新包（推荐）

当需要同时发布 Windows 完整安装包与主程序更新包时，使用 `-Both` 只会执行一次 PyInstaller 编译，并直接将本地模型流式归档进完整安装包（跳过耗时拷贝与重下 FFmpeg）：

```powershell
cd D:\dx-band-build
.\scripts\build_windows_release.ps1 -Both -Notes "本次更新说明"
```

构建产物均位于 `out\`：
- `out\DX-Band-<版本号>-windows-x64-app.zip`：主程序更新包
- `out\DX-Band-<版本号>-windows-x64.zip`：首次完整安装包（含模型与 FFmpeg）
- `out\latest.json`：自动生成/合并的版本清单

> 常用加速参数：
> - `-SkipSync`：依赖未变化时跳过 `uv sync`
> - `-Clean`：仅当需要强制清空 `build\pyinstaller-windows` 缓存时才加此参数（默认复用缓存）

### 6.3 仅构建主程序更新包（日常发布推荐）

在 Windows PowerShell 中进入仓库根目录执行：

```powershell
.\scripts\build_windows_release.ps1 -AppOnly -Notes "本次更新说明"
```

构建产物位于 `dist\` 与 `out\`：
- `out\DX-Band-<版本号>-windows-x64-app.zip`：主程序更新包
- `out\latest.json`：自动生成的版本清单（若 `out\latest.json` 已存在同版本的 `macos-arm64` 条目，会自动合并）

### 6.4 仅构建首次完整安装包（含模型）

```powershell
# 使用已准备好的 build\bundled-resources（已存在的 Windows 版 FFmpeg 会自动跳过下载）
.\scripts\build_windows_release.ps1

# 从零准备模型并打包
$env:DX_BAND_PREPARE_MODELS = "1"
.\scripts\build_windows_release.ps1
```

构建产物位于 `out\DX-Band-<版本号>-windows-x64.zip`，用户解压后双击 `DX Band.exe` 即可运行。

---

## 7. 编写 `latest.json` 与上传到更新服务器

默认更新地址为：`http://106.55.161.238/dxband-updates/`（服务器独立目录 `/usr/local/nginx/html/dxband-updates/`，与完整安装包目录 `/usr/local/nginx/html/dxband-releases/` 分开维护）。

客户端「检查更新」只读取服务器上的 `latest.json`：比较 `version`，若有新版本则展示 `cloud_drive_url`（网盘链接）并提示「如需帮助可联系客服」。**不会**再从服务器直接下载安装包。

### 7.1 推荐：上传网盘后写入清单

`latest.json` 最小示例：

```json
{
  "version": "2026.12.9.1",
  "release_notes": "本次更新说明",
  "cloud_drive_url": "https://pan.example.com/s/xxxx"
}
```

发布步骤：

1. 构建 macOS / Windows 主程序更新包（App-only zip）。
2. 将 zip 上传到网盘，拿到分享链接。
3. 生成或更新 `latest.json`（写入版本号与网盘链接）：

```bash
uv run python scripts/generate_update_manifest.py \
  --manifest dist/latest.json \
  --version 2026.12.9.1 \
  --cloud-drive-url "https://pan.example.com/s/xxxx" \
  --notes "本次更新说明"
```

4. **最后**把 `latest.json` 上传到 `/usr/local/nginx/html/dxband-updates/latest.json`（确认网盘文件已可下载后再覆盖清单）。

也可在已有清单上只改 `cloud_drive_url` / `version` 字段后上传。

### 7.2 可选：附带平台元数据

若仍希望在清单中记录各平台 zip 的体积与 SHA-256（不用于应用内下载），可在同一版本下合并 `platforms`：

```bash
uv run python scripts/generate_update_manifest.py \
  --manifest dist/latest.json \
  --version 2026.12.9.1 \
  --platform macos-arm64 \
  --artifact dist/DX-Band-2026.12.9.1-macos-arm64-app.zip \
  --cloud-drive-url "https://pan.example.com/s/xxxx" \
  --notes "本次更新说明"

uv run python scripts/generate_update_manifest.py \
  --manifest dist/latest.json \
  --version 2026.12.9.1 \
  --platform windows-x64 \
  --artifact out/DX-Band-2026.12.9.1-windows-x64-app.zip
```

### 7.3 回滚建议

若新版本有问题，将服务器上的 `latest.json` 改回上一版本（或清空 / 降低 `version`），客户端检查更新即不再提示该版本。

---

## 8. 常用环境变量参考

| 环境变量 | 说明 | 默认值 |
| --- | --- | --- |
| `DX_BAND_INCLUDE_MODELS` | 是否将 `build/bundled-resources` 打进安装包（`1` 包含 / `0` 排除） | `1`（`--app-only` / `-AppOnly` 会自动设为 `0`） |
| `DX_BAND_PREPARE_MODELS` | 构建前是否自动执行 `prepare_bundled_resources.py` | `0` |
| `DX_BAND_UPDATE_BASE_URL` | 构建时写入 `latest.json` 的更新包下载根地址 | `http://106.55.161.238/dxband-updates` |
| `DX_BAND_UPDATE_URL` | 客户端运行时的更新源地址覆盖（可用于指向测试环境） | `http://106.55.161.238/dxband-updates` |
| `DX_BAND_ENABLE_UPDATE_CHECK` | 源码开发模式启动时强制开启自动检查更新（设为 `1`） | 未设置（默认仅正式打包版自动检查） |
| `DX_BAND_MODEL_MIRROR` | 准备模型时的国内静态镜像地址 | `http://106.55.161.238/dxband-models` |

---

## 9. 构建前代码检查与测试

发布前建议先运行代码规范、类型检查与自动化测试：

```bash
# 代码风格检查
uv run --extra dev ruff check src tests scripts

# 严格类型检查
uv run --extra dev mypy

# 单元测试与 UI 测试
uv run --extra dev pytest
```
