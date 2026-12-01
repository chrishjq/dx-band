# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

import ctypes
import ctypes.util
import sys

from PySide6.QtGui import QIcon, QPixmap

from dxband.resource_paths import RESOURCE_ROOT

APP_NAME = "DX Band"
APP_DISPLAY_NAME = "大象乐队工作站"
APP_WINDOW_TITLE = "大象乐队工作站 · DX Band"
APP_ICON_PATH = RESOURCE_ROOT / "dx_band_icon.png"
APP_WINDOWS_ICON_PATH = RESOURCE_ROOT / "dx_band_icon.ico"
SIDEBAR_LOGO_PATH = RESOURCE_ROOT / "dx_band_sidebar_logo.png"


def configure_macos_app_name(
    name: str = APP_NAME,
    display_name: str = APP_DISPLAY_NAME,
) -> bool:
    """在 macOS 源码运行模式下设置菜单栏应用名，避免左上角显示 python3。"""
    if sys.platform != "darwin" or getattr(sys, "frozen", False):
        return False
    try:
        objc_path = ctypes.util.find_library("objc")
        if not objc_path:
            return False
        ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Foundation.framework/Foundation")
        objc = ctypes.cdll.LoadLibrary(objc_path)
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]

        msg0 = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            ("objc_msgSend", objc)
        )
        msg1_str = ctypes.CFUNCTYPE(
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p
        )(("objc_msgSend", objc))
        msg2_id = ctypes.CFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
        )(("objc_msgSend", objc))

        ns_bundle_cls = objc.objc_getClass(b"NSBundle")
        ns_string_cls = objc.objc_getClass(b"NSString")
        if not ns_bundle_cls or not ns_string_cls:
            return False
        bundle = msg0(ns_bundle_cls, objc.sel_registerName(b"mainBundle"))
        info = msg0(bundle, objc.sel_registerName(b"infoDictionary")) if bundle else None
        if not info:
            return False

        sel_utf8 = objc.sel_registerName(b"stringWithUTF8String:")
        sel_set = objc.sel_registerName(b"setObject:forKey:")
        for key, value in (("CFBundleName", name), ("CFBundleDisplayName", display_name)):
            ns_key = msg1_str(ns_string_cls, sel_utf8, key.encode("utf-8"))
            ns_val = msg1_str(ns_string_cls, sel_utf8, value.encode("utf-8"))
            if ns_key and ns_val:
                msg2_id(info, sel_set, ns_val, ns_key)
        return True
    except Exception:
        return False


def application_icon() -> QIcon:
    """加载 DX Band 的大象应用图标。"""
    path = APP_WINDOWS_ICON_PATH if sys.platform == "win32" else APP_ICON_PATH
    return QIcon(str(path))


def sidebar_logo() -> QPixmap:
    """加载去除透明安全边距的侧栏大象图。"""
    return QPixmap(str(SIDEBAR_LOGO_PATH))
