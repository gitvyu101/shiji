"""路径与常量定义。

打包运行时资源解压在 sys._MEIPASS；开发运行时资源在项目目录。
设置持久化写到用户目录（%APPDATA%），不写临时解包目录。
"""
from __future__ import annotations

import os
import sys

# 项目根目录：本文件在 <root>/shijipet/paths.py
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(_THIS_DIR)


def _resource_root() -> str:
    # PyInstaller onefile 解包目录
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return meipass
    return PROJECT_ROOT


RESOURCE_ROOT = _resource_root()
ASSETS_DIR = os.path.join(RESOURCE_ROOT, "assets")
QA_DIR = os.path.join(PROJECT_ROOT, "qa")

# 设置持久化目录：用户 AppData，跨重启稳定。
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "ShijiPet")
CONFIG_PATH = os.path.join(CONFIG_DIR, "settings.json")
JOURNAL_PATH = os.path.join(CONFIG_DIR, "journal.json")

# 两套立绘各自使用统一画布和脚底基线（启动期常驻核心姿态）。
CHIBI_SPRITE_FILES = {
    state: os.path.join(ASSETS_DIR, f"chibi_{state}.png")
    for state in ("idle", "happy", "sleep", "drag", "blink")
}

# v0.6 扩展动作姿态（首次触发时惰性解码，不增加开机常驻内存）。
CHIBI_OPTIONAL_SPRITE_FILES = {
    state: os.path.join(ASSETS_DIR, f"chibi_{state}.png")
    for state in ("blush", "focus", "yawn", "stretch")
}

SPRITE_FILES = {
    state: os.path.join(ASSETS_DIR, f"shiji_{state}.png")
    for state in ("idle", "happy", "sleep", "blink")
}
ART_STYLES = {"chibi": CHIBI_SPRITE_FILES, "original": SPRITE_FILES}
OPTIONAL_ART_STYLES = {"chibi": CHIBI_OPTIONAL_SPRITE_FILES, "original": {}}

APP_NAME = "ShijiPet"
ORG_NAME = "ShijiPet"
