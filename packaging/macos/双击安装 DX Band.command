#!/bin/bash
# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only
# Single DMG entry: install DX Band into Applications and clear quarantine.
set -euo pipefail

APP_NAME="DX Band.app"
DEST="/Applications/$APP_NAME"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SOURCE="$SCRIPT_DIR/.payload/$APP_NAME"

if [[ ! -d "$SOURCE" ]]; then
  osascript -e 'display dialog "未找到安装内容。请从 DMG 窗口中双击「双击安装 DX Band」。" buttons {"好"} default button 1 with title "DX Band"' >/dev/null 2>&1 || true
  echo "未找到「.payload/$APP_NAME」。请从 DMG 中双击本安装程序。"
  echo
  read -r -p "按回车键关闭…"
  exit 1
fi

echo "正在安装到「应用程序」…"
ditto "$SOURCE" "$DEST"

echo "正在移除隔离属性…"
xattr -cr "$DEST" || true

open "$DEST" >/dev/null 2>&1 || true

osascript -e 'display dialog "安装完成。DX Band 已装到「应用程序」并已尝试打开。" buttons {"好"} default button 1 with title "DX Band"' >/dev/null 2>&1 || {
  echo
  echo "完成。DX Band 已安装到「应用程序」。"
  echo
  read -r -p "按回车键关闭…"
}
