#!/bin/bash
# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only
# Install DX Band into Applications and clear Gatekeeper quarantine.
set -euo pipefail

APP_NAME="DX Band.app"
DEST="/Applications/$APP_NAME"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SOURCE="$SCRIPT_DIR/$APP_NAME"

if [[ ! -d "$SOURCE" ]]; then
  echo "未在当前目录找到「$APP_NAME」。请从 DMG 窗口中双击本文件。"
  echo "Could not find $APP_NAME next to this script. Open the DMG and run it from there."
  echo
  read -r -p "按回车键关闭 / Press Enter to close…"
  exit 1
fi

echo "Installing to $DEST …"
ditto "$SOURCE" "$DEST"

echo "Removing quarantine…"
xattr -cr "$DEST"

echo
echo "完成。DX Band 已安装到「应用程序」，可以直接打开。"
echo "Done. DX Band is installed in Applications and ready to open."
echo
read -r -p "按回车键关闭 / Press Enter to close…"
