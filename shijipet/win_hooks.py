"""纯离线 Windows 桌面原生感知与集成（ctypes + winreg，零外部依赖，零隐私采集）。

严格隐私边界：
- 绝不读取任何窗口标题（不调用 GetWindowText）、绝不记录进程名/使用时长。
- 仅使用几何尺寸、窗口样式与窗口类名（用于排除桌面壳/托盘/系统浮层）判定全屏避让与窗口栖居。
- 开机自启仅操作当前用户 HKCU\\...\\Run，不触碰 HKLM 或系统安全策略。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import sys
import threading
from typing import Callable

WM_WTSSESSION_CHANGE = 0x02B1
WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8
NOTIFY_FOR_THIS_SESSION = 0

EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_SYSTEM_MOVESIZEEND = 0x000B
EVENT_SYSTEM_MINIMIZESTART = 0x0016
EVENT_SYSTEM_MINIMIZEEND = 0x0017
EVENT_OBJECT_LOCATIONCHANGE = 0x800B
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002

GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CAPTION = 0x00C00000
WS_EX_TOOLWINDOW = 0x00000080

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
MONITOR_DEFAULTTONEAREST = 2
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)

QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4

AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"

_SHELL_AND_OVERLAY_CLASSES = frozenset(
    {
        "Progman",
        "WorkerW",
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
        "NotifyIconOverflowWindow",
        "TaskListThumbnailWnd",
        "MultitaskingViewFrame",
        "XamlExplorerHostIslandWindow",
        "TopLevelWindowForOverflowXamlIsland",
        "Windows.UI.Core.CoreWindow",
        "ApplicationManager_ImmersiveShellWindow",
        "#32768",
        "tooltips_class32",
    }
)


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)

    _user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
    _user32.GetLastInputInfo.restype = wintypes.BOOL
    _kernel32.GetTickCount.argtypes = []
    _kernel32.GetTickCount.restype = wintypes.DWORD

    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.IsZoomed.argtypes = [wintypes.HWND]
    _user32.IsZoomed.restype = wintypes.BOOL
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = wintypes.LONG
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromWindow.restype = wintypes.HMONITOR
    _user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFOEXW)]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL

    _set_thread_dpi_ctx = getattr(_user32, "SetThreadDpiAwarenessContext", None)
    if _set_thread_dpi_ctx is not None:
        _set_thread_dpi_ctx.argtypes = [ctypes.c_void_p]
        _set_thread_dpi_ctx.restype = ctypes.c_void_p

    _dwmapi.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    _shell32.SHQueryUserNotificationState.argtypes = [ctypes.POINTER(ctypes.c_int)]
    _shell32.SHQueryUserNotificationState.restype = ctypes.c_long

    _wtsapi32.WTSRegisterSessionNotification.argtypes = [wintypes.HWND, wintypes.DWORD]
    _wtsapi32.WTSRegisterSessionNotification.restype = wintypes.BOOL
    _wtsapi32.WTSUnRegisterSessionNotification.argtypes = [wintypes.HWND]
    _wtsapi32.WTSUnRegisterSessionNotification.restype = wintypes.BOOL

    _WINEVENTPROC = ctypes.WINFUNCTYPE(
        None,
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.HWND,
        wintypes.LONG,
        wintypes.LONG,
        wintypes.DWORD,
        wintypes.DWORD,
    )
    _user32.SetWinEventHook.argtypes = [
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HMODULE,
        _WINEVENTPROC,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    _user32.SetWinEventHook.restype = wintypes.HANDLE
    _user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
    _user32.UnhookWinEvent.restype = wintypes.BOOL


def system_idle_seconds() -> float:
    """纯离线查询 Windows 上次键鼠输入距今秒数。"""
    if sys.platform != "win32":
        return 0.0
    try:
        info = _LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not _user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        tick = _kernel32.GetTickCount()
        elapsed_ms = (tick - info.dwTime) & 0xFFFFFFFF
        return elapsed_ms / 1000.0
    except Exception:
        return 0.0


def register_session_notification(hwnd: int) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        return bool(_wtsapi32.WTSRegisterSessionNotification(wintypes.HWND(hwnd), NOTIFY_FOR_THIS_SESSION))
    except Exception:
        return False


def unregister_session_notification(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        _wtsapi32.WTSUnRegisterSessionNotification(wintypes.HWND(hwnd))
    except Exception:
        pass


def _window_class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    n = _user32.GetClassNameW(wintypes.HWND(hwnd), buf, len(buf))
    return buf.value if n > 0 else ""


def _window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def _is_window_cloaked(hwnd: int) -> bool:
    cloaked = wintypes.DWORD(0)
    hr = _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_CLOAKED,
        ctypes.byref(cloaked),
        ctypes.sizeof(cloaked),
    )
    return hr == 0 and cloaked.value != 0


def _window_visible_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    rect = wintypes.RECT()
    hr = _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )
    if hr != 0:
        prev_ctx = None
        if _set_thread_dpi_ctx is not None:
            prev_ctx = _set_thread_dpi_ctx(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
        try:
            ok = bool(_user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)))
        finally:
            if prev_ctx and _set_thread_dpi_ctx is not None:
                _set_thread_dpi_ctx(prev_ctx)
        if not ok:
            return None
    return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))


def _monitor_info_for_hwnd(hwnd: int) -> tuple[int, str, tuple[int, int, int, int], tuple[int, int, int, int]] | None:
    if not _user32.IsWindow(wintypes.HWND(hwnd)):
        return None
    hmon = _user32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return None
    mi = _MONITORINFOEXW()
    mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
    if not _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    mon = (int(mi.rcMonitor.left), int(mi.rcMonitor.top), int(mi.rcMonitor.right), int(mi.rcMonitor.bottom))
    work = (int(mi.rcWork.left), int(mi.rcWork.top), int(mi.rcWork.right), int(mi.rcWork.bottom))
    return (int(hmon), str(mi.szDevice), mon, work)


def is_fullscreen_active(own_hwnd: int) -> bool:
    """判定当前时寂所在显示器上是否存在全屏应用/游戏/视频（支持跨屏覆盖，绝不读取窗口标题）。"""
    if sys.platform != "win32" or not own_hwnd:
        return False
    try:
        own_mon = _monitor_info_for_hwnd(own_hwnd)
        if own_mon is None:
            return False
        fg = _user32.GetForegroundWindow()
        if not fg or int(fg) == int(own_hwnd):
            return False
        if _window_pid(int(fg)) == os.getpid():
            return False
        if not _user32.IsWindowVisible(fg) or _user32.IsIconic(fg):
            return False
        if _window_class_name(int(fg)) in _SHELL_AND_OVERLAY_CLASSES:
            return False

        fg_mon = _monitor_info_for_hwnd(int(fg))
        if fg_mon is None:
            return False

        # 1. 原生 Direct3D 独占全屏 / 演示模式信号（多屏时仅影响同屏）
        if fg_mon[0] == own_mon[0]:
            state = ctypes.c_int(0)
            if _shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0:
                if state.value in (QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE):
                    return True

        # 2. 无边框/跨屏全屏几何判定：直接比对前台可见矩形与时寂所在屏 rcMonitor
        rect = _window_visible_rect(int(fg))
        if rect is None:
            return False
        l, t, r, b = rect
        ml, mt, mr, mb = own_mon[2]
        wl, wt, wr, wb = own_mon[3]
        covers_own_monitor = (l <= ml + 2 and t <= mt + 2 and r >= mr - 2 and b >= mb - 2)
        if not covers_own_monitor:
            return False
        # 若任务栏自动隐藏导致 work == monitor，需额外确认无标题栏，防止误判普通最大化窗口
        if (wl, wt, wr, wb) == (ml, mt, mr, mb):
            style = _user32.GetWindowLongW(fg, GWL_STYLE)
            if style & WS_CAPTION:
                return False
        return True
    except Exception:
        return False


def get_perch_window_target(own_hwnd: int) -> dict | None:
    """获取当前前台非最大化普通窗口的物理可见矩形与显示器信息，供「窗口栖居」使用。"""
    if sys.platform != "win32" or not own_hwnd:
        return None
    try:
        fg = _user32.GetForegroundWindow()
        if not fg or int(fg) == int(own_hwnd):
            return None
        if _window_pid(int(fg)) == os.getpid():
            return None
        if not _user32.IsWindow(fg) or not _user32.IsWindowVisible(fg):
            return None
        if _user32.IsIconic(fg) or _user32.IsZoomed(fg):
            return None
        if _is_window_cloaked(int(fg)):
            return None
        ex_style = _user32.GetWindowLongW(fg, GWL_EXSTYLE)
        if ex_style & WS_EX_TOOLWINDOW:
            return None
        if _window_class_name(int(fg)) in _SHELL_AND_OVERLAY_CLASSES:
            return None

        rect = _window_visible_rect(int(fg))
        mon_info = _monitor_info_for_hwnd(int(fg))
        if rect is None or mon_info is None:
            return None
        l, t, r, b = rect
        if (r - l) < 260 or (b - t) < 160:
            return None
        ml, mt, mr, mb = mon_info[2]
        if l <= ml + 2 and t <= mt + 2 and r >= mr - 2 and b >= mb - 2:
            return None
        return {
            "hwnd": int(fg),
            "rect": rect,
            "device": mon_info[1],
            "monitor_rect": mon_info[2],
        }
    except Exception:
        return None


class WinEventWatcher:
    """事件驱动 WinEvent 监听（前台切换 / 位置尺寸变化 / 最小化），确保回调生命周期与线程安全。"""

    def __init__(self, on_event: Callable[[int, int], None]) -> None:
        self._on_event = on_event
        self._handles: list[int] = []
        self._proc = None
        self._install_tid = 0

    def start(self, *, track_window_moves: bool = False) -> None:
        if not self.stop():
            # 若旧句柄因跨线程未能解绑，保留原句柄与回调等待安装线程安全重试，不叠加新钩子
            return
        if sys.platform != "win32":
            return

        flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS

        def _cb(_hook, event_id, hwnd, id_object, id_child, _thread, _time):
            if id_object != 0 or id_child != 0:
                return
            try:
                ev = int(event_id)
                hw = int(hwnd or 0)
                if ev == EVENT_OBJECT_LOCATIONCHANGE:
                    fg = _user32.GetForegroundWindow()
                    if not fg or hw != int(fg):
                        return
                self._on_event(ev, hw)
            except Exception:
                pass

        self._proc = _WINEVENTPROC(_cb)
        self._install_tid = threading.get_ident()
        ranges = [
            (EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND),
            (EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE),
        ]
        if track_window_moves:
            ranges.append((EVENT_SYSTEM_MOVESIZEEND, EVENT_SYSTEM_MOVESIZEEND))
            ranges.append((EVENT_SYSTEM_MINIMIZESTART, EVENT_SYSTEM_MINIMIZEEND))
        for ev_min, ev_max in ranges:
            h = _user32.SetWinEventHook(ev_min, ev_max, None, self._proc, 0, 0, flags)
            if h:
                self._handles.append(int(h))
        if not self._handles:
            self._proc = None
            self._install_tid = 0

    def stop(self) -> bool:
        if sys.platform != "win32":
            self._handles.clear()
            self._proc = None
            self._install_tid = 0
            return True
        if not self._handles:
            self._proc = None
            self._install_tid = 0
            return True
        # WinEventHook 必须在安装线程解绑，跨线程调用会失败且不得提前释放 _proc
        if self._install_tid and threading.get_ident() != self._install_tid:
            return False
        remaining: list[int] = []
        for h in self._handles:
            try:
                if not _user32.UnhookWinEvent(wintypes.HANDLE(h)):
                    remaining.append(h)
            except Exception:
                remaining.append(h)
        self._handles = remaining
        if not self._handles:
            self._proc = None
            self._install_tid = 0
            return True
        return False


def default_autostart_command() -> str:
    """构造当前运行方式对应的开机自启命令（打包 EXE 直接启动，源码态优先 pythonw）。"""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    exe_dir = os.path.dirname(sys.executable)
    pythonw = os.path.join(exe_dir, "pythonw.exe")
    launcher = pythonw if os.path.isfile(pythonw) else sys.executable
    main_py = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main.py"))
    return f'"{launcher}" "{main_py}"'


def get_autostart_enabled(app_name: str = "ShijiPet") -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, app_name)
            return bool(str(val).strip())
    except OSError:
        return False


def set_autostart_enabled(enabled: bool, app_name: str = "ShijiPet", command: str | None = None) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                cmd = command or default_autostart_command()
                winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, app_name)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False
