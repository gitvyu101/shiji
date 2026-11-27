"""时寂桌宠入口（含 Windows 按配置目录隔离的单实例唤醒）。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import os
import sys

from shijipet.paths import APP_NAME, CONFIG_DIR, ORG_NAME

ERROR_ALREADY_EXISTS = 183
HWND_BROADCAST = 0xFFFF


def _profile_tag() -> str:
    norm = os.path.normcase(os.path.abspath(CONFIG_DIR))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def _acquire_single_instance() -> tuple[int | None, int | None, bool]:
    """Return (mutex_handle, wake_msg_id, already_running).

    Runs before importing PySide6 so duplicate launches wake the running pet and exit instantly.
    Keyed on CONFIG_DIR so isolated QA / benchmark runs never collide with the user's pet.
    """
    if sys.platform != "win32":
        return None, None, False
    tag = _profile_tag()
    mutex_name = f"Local\\ShijiPet_SingleInstance_{tag}"
    msg_name = f"ShijiPet_WakeInstance_{tag}"

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.RegisterWindowMessageW.argtypes = (wintypes.LPCWSTR,)
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.PostMessageW.restype = wintypes.BOOL

    wake_msg = int(user32.RegisterWindowMessageW(msg_name))
    handle = kernel32.CreateMutexW(None, False, mutex_name)
    last_err = ctypes.get_last_error()
    if handle and last_err == ERROR_ALREADY_EXISTS:
        if wake_msg:
            user32.PostMessageW(HWND_BROADCAST, wake_msg, 0, 0)
        kernel32.CloseHandle(handle)
        return None, wake_msg, True
    return handle, wake_msg, False


def _release_mutex(handle: int | None) -> None:
    if sys.platform == "win32" and handle:
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
            kernel32.CloseHandle(handle)
        except Exception:
            pass


def main() -> int:
    mutex_handle, wake_msg, already_running = _acquire_single_instance()
    if already_running:
        return 0

    try:
        from PySide6.QtWidgets import QApplication
        from shijipet.window import PetWindow

        app = QApplication(sys.argv)
        app.setApplicationName(APP_NAME)
        app.setOrganizationName(ORG_NAME)
        # 不因最后一个窗口关闭而退出（托盘常驻）
        app.setQuitOnLastWindowClosed(False)

        win = PetWindow(wake_message_id=wake_msg)
        win.show()
        return app.exec()
    finally:
        _release_mutex(mutex_handle)


if __name__ == "__main__":
    raise SystemExit(main())
