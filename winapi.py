"""AutoPlace 的 Win32 底层封装（纯 ctypes，零第三方依赖）。

提供：
- DPI 感知设置（Per-Monitor V2，避免多屏缩放坐标错乱）
- 显示器枚举（含真实工作区，不写死分辨率）
- 顶层窗口枚举（含 exe 路径）
- 窗口移动到指定显示器工作区并最大化
- 隐藏消息窗口 + 托盘图标 + 右键菜单
- 全局窗口显示事件钩子
"""

import ctypes
import hashlib
import os
import threading
import time
from ctypes import (
    POINTER,
    WINFUNCTYPE,
    Structure,
    byref,
    c_int,
    c_long,
    c_void_p,
    c_wchar,
    c_wchar_p,
    sizeof,
    wintypes,
)

import i18n

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
try:
    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
except OSError:
    dwmapi = None

# ---------------------------------------------------------------- 常量

HWND_MESSAGE = c_void_p(-3)
GW_OWNER = 4
GA_ROOT = 2
GWL_EXSTYLE = -20
GWL_STYLE = -16
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_CAPTION = 0x00C00000
WS_POPUP = 0x80000000

SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOWNOACTIVATE = 4
SW_SHOW = 5
SW_MINIMIZE = 6
SW_RESTORE = 9
SW_MAXIMIZE = 3

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040

MONITORINFOF_PRIMARY = 1

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
MAX_PATH = 260
TH32CS_SNAPPROCESS = 0x00000002
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION_CLASS = 20


class PROCESSENTRY32W(Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", c_wchar * MAX_PATH),
    ]


class TOKEN_ELEVATION(Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]

WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIM_SETVERSION = 4
NOTIFYICON_VERSION_4 = 4
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04
NIF_INFO = 0x10
NIIF_INFO = 0x01
NIIF_WARNING = 0x02

TPM_LEFTALIGN = 0x0000
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100

MF_STRING = 0x0000
MF_GRAYED = 0x0001
MF_CHECKED = 0x0008
MF_SEPARATOR = 0x0800
MF_POPUP = 0x0010

IDI_APPLICATION = 32512
IMAGE_ICON = 1
LR_SHARED = 0x8000

EVENT_OBJECT_SHOW = 0x8002
EVENT_OBJECT_NAMECHANGE = 0x800C
EVENT_OBJECT_CREATE = 0x8000
EVENT_SYSTEM_MOVESIZEEND = 0x000B      # 用户拖动/缩放窗口结束；程序自己 SetWindowPos 不触发
EVENT_SYSTEM_MINIMIZESTART = 0x0016
EVENT_SYSTEM_MINIMIZEEND = 0x0017
DWMWA_CLOAKED = 14
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
OBJID_WINDOW = 0

PROCESS_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = c_void_p(-4)

DIB_RGB_COLORS = 0
BI_RGB = 0

# ---------------------------------------------------------------- 结构


class RECT(Structure):
    _fields_ = [("left", c_long), ("top", c_long), ("right", c_long), ("bottom", c_long)]


class POINT(Structure):
    _fields_ = [("x", c_long), ("y", c_long)]


class WINDOWPLACEMENT(Structure):
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("ptMinPosition", POINT),
        ("ptMaxPosition", POINT),
        ("rcNormalPosition", RECT),
    ]


class MONITORINFOEXW(Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", c_wchar * 32),
    ]


class DISPLAY_DEVICEW(Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", c_wchar * 32),
        ("DeviceString", c_wchar * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", c_wchar * 128),
        ("DeviceKey", c_wchar * 128),
    ]


class GUID(Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class PROPERTYKEY(Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class PROPVARIANT(Structure):
    # x64 下 24 字节：vt + 3×reserved(=8) + union(16)
    _fields_ = [
        ("vt", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
        ("wReserved2", wintypes.WORD),
        ("wReserved3", wintypes.WORD),
        ("p", c_void_p),
        ("p2", c_void_p),
    ]


VT_LPWSTR = 31
IID_IPropertyStore = GUID()
IID_IPropertyStore.Data1 = 0x886D8EEB
IID_IPropertyStore.Data2 = 0x8CF2
IID_IPropertyStore.Data3 = 0x4446
for _i, _b in enumerate((0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99)):
    IID_IPropertyStore.Data4[_i] = _b

# PKEY_AppUserModel_ID = {9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}, 5
PKEY_AppUserModel_ID = PROPERTYKEY()
PKEY_AppUserModel_ID.fmtid.Data1 = 0x9F4C2855
PKEY_AppUserModel_ID.fmtid.Data2 = 0x9F79
PKEY_AppUserModel_ID.fmtid.Data3 = 0x4B39
for _i, _b in enumerate((0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3)):
    PKEY_AppUserModel_ID.fmtid.Data4[_i] = _b
PKEY_AppUserModel_ID.pid = 5


class NOTIFYICONDATAW(Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", ctypes.c_uint),
        ("uFlags", ctypes.c_uint),
        ("uCallbackMessage", ctypes.c_uint),
        ("hIcon", wintypes.HICON),
        ("szTip", c_wchar * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", c_wchar * 256),
        ("uVersion", ctypes.c_uint),
        ("szInfoTitle", c_wchar * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class WNDCLASSEXW(Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("style", ctypes.c_uint),
        ("lpfnWndProc", c_void_p),
        ("cbClsExtra", c_int),
        ("cbWndExtra", c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", c_wchar_p),
        ("lpszClassName", c_wchar_p),
        ("hIconSm", wintypes.HICON),
    ]


class MSG(Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", ctypes.c_uint),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", POINT),
    ]


class BITMAPINFOHEADER(Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", c_long),
        ("biHeight", c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", c_long),
        ("biYPelsPerMeter", c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class ICONINFO(Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


MONITORENUMPROC = WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                              POINTER(RECT), wintypes.LPARAM)
WNDENUMPROC = WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
WNDPROC = WINFUNCTYPE(wintypes.LPARAM, wintypes.HWND, ctypes.c_uint,
                      wintypes.WPARAM, wintypes.LPARAM)
EVENTPROC = WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                        c_long, c_long, wintypes.DWORD, wintypes.DWORD)

# ---------------------------------------------------------------- 原型

user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, c_void_p, MONITORENUMPROC, wintypes.LPARAM]
user32.EnumDisplayMonitors.restype = wintypes.BOOL
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, POINTER(MONITORINFOEXW)]
user32.GetMonitorInfoW.restype = wintypes.BOOL

user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, c_wchar_p, c_int]
user32.GetWindowTextW.restype = c_int
user32.GetClassNameW.argtypes = [wintypes.HWND, c_wchar_p, c_int]
user32.GetClassNameW.restype = c_int
user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
user32.GetWindow.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
user32.GetAncestor.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, c_int]
user32.GetWindowLongW.restype = c_long
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD

user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, c_int, c_int, c_int, c_int, ctypes.c_uint]
user32.SetWindowPos.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.IsZoomed.argtypes = [wintypes.HWND]
user32.IsZoomed.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.GetWindowPlacement.argtypes = [wintypes.HWND, POINTER(WINDOWPLACEMENT)]
user32.GetWindowPlacement.restype = wintypes.BOOL
user32.SetWindowPlacement.argtypes = [wintypes.HWND, POINTER(WINDOWPLACEMENT)]
user32.SetWindowPlacement.restype = wintypes.BOOL
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [c_int]
user32.GetSystemMetrics.restype = c_int

user32.RegisterClassExW.argtypes = [POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.WORD
user32.CreateWindowExW.argtypes = [wintypes.DWORD, c_wchar_p, c_wchar_p, wintypes.DWORD,
                                   c_int, c_int, c_int, c_int, wintypes.HWND,
                                   wintypes.HMENU, wintypes.HINSTANCE, c_void_p]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = wintypes.LPARAM
user32.RegisterWindowMessageW.argtypes = [c_wchar_p]
user32.RegisterWindowMessageW.restype = ctypes.c_uint
user32.DestroyWindow.argtypes = [wintypes.HWND]

user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, ctypes.c_uint, wintypes.WPARAM, c_wchar_p]
user32.AppendMenuW.restype = wintypes.BOOL
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, ctypes.c_uint, c_int, c_int, c_int,
                                  wintypes.HWND, c_void_p]
user32.TrackPopupMenu.restype = c_int
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND

user32.GetMessageW.argtypes = [POINTER(MSG), wintypes.HWND, ctypes.c_uint, ctypes.c_uint]
user32.GetMessageW.restype = c_int
user32.PeekMessageW.argtypes = [POINTER(MSG), wintypes.HWND, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
user32.PeekMessageW.restype = wintypes.BOOL
user32.TranslateMessage.argtypes = [POINTER(MSG)]
user32.DispatchMessageW.argtypes = [POINTER(MSG)]
user32.PostQuitMessage.argtypes = [c_int]
user32.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
user32.GetCursorPos.argtypes = [POINTER(POINT)]

user32.LoadIconW.argtypes = [wintypes.HINSTANCE, c_void_p]
user32.LoadIconW.restype = wintypes.HICON
user32.DestroyIcon.argtypes = [wintypes.HICON]

user32.SetWinEventHook.argtypes = [ctypes.c_uint, ctypes.c_uint, wintypes.HMODULE,
                                   EVENTPROC, wintypes.DWORD, wintypes.DWORD, ctypes.c_uint]
user32.SetWinEventHook.restype = wintypes.HANDLE
user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
user32.UnhookWinEvent.restype = wintypes.BOOL

shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                               c_wchar_p, POINTER(wintypes.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetModuleHandleW.argtypes = [c_wchar_p]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetApplicationUserModelId.argtypes = [wintypes.HANDLE, POINTER(wintypes.UINT),
                                               c_wchar_p]
kernel32.GetApplicationUserModelId.restype = ctypes.c_long
kernel32.GetTickCount64.argtypes = []
kernel32.GetTickCount64.restype = ctypes.c_uint64

kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wintypes.BOOL
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wintypes.BOOL

advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                      POINTER(wintypes.HANDLE)]
advapi32.OpenProcessToken.restype = wintypes.BOOL
advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_uint, c_void_p,
                                         wintypes.DWORD, POINTER(wintypes.DWORD)]
advapi32.GetTokenInformation.restype = wintypes.BOOL

shell32.SHGetPropertyStoreForWindow.argtypes = [wintypes.HWND, POINTER(GUID),
                                                POINTER(c_void_p)]
shell32.SHGetPropertyStoreForWindow.restype = ctypes.c_long
ole32.PropVariantClear.argtypes = [POINTER(PROPVARIANT)]
ole32.PropVariantClear.restype = ctypes.c_long

user32.GetWindowRect.argtypes = [wintypes.HWND, POINTER(RECT)]
user32.GetWindowRect.restype = wintypes.BOOL

user32.SetProcessDpiAwarenessContext.argtypes = [c_void_p]
user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL

user32.EnumDisplayDevicesW.argtypes = [c_wchar_p, wintypes.DWORD,
                                       POINTER(DISPLAY_DEVICEW), wintypes.DWORD]
user32.EnumDisplayDevicesW.restype = wintypes.BOOL
user32.RegisterHotKey.argtypes = [wintypes.HWND, c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL

if dwmapi is not None:
    try:
        dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                                 c_void_p, wintypes.DWORD]
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    except Exception:
        pass

# 自绘图标用到的 GDI 接口——64 位下必须显式声明 restype，否则句柄会被截断
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = c_int
user32.CreateIconIndirect.argtypes = [POINTER(ICONINFO)]
user32.CreateIconIndirect.restype = wintypes.HICON

gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, POINTER(BITMAPINFOHEADER),
                                   wintypes.DWORD, POINTER(c_void_p),
                                   wintypes.HANDLE, wintypes.DWORD]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateBitmap.argtypes = [c_int, c_int, ctypes.c_uint, ctypes.c_uint, c_void_p]
gdi32.CreateBitmap.restype = wintypes.HBITMAP
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL


def ticks_ms():
    """开机以来的单调毫秒数（不受系统时间修改、休眠影响语义）。"""
    try:
        return int(kernel32.GetTickCount64())
    except Exception:
        return int(time.monotonic() * 1000)


def enable_dpi_awareness():
    """Per-Monitor V2；失败时退回旧接口。多屏缩放不同时这步是必须的。"""
    try:
        if user32.SetProcessDpiAwarenessContext(
                PROCESS_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
            return True
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return True
    except Exception:
        try:
            user32.SetProcessDPIAware()
            return True
        except Exception:
            return False


# ---------------------------------------------------------------- 显示器

def monitor_stable_id(device):
    """显示器的稳定标识（按 EDID/接口设备 ID 哈希），换接口重排 DISPLAYn 也不变。

    取不到 EDID 时返回空串；调用方退回设备名匹配。
    """
    try:
        dd = DISPLAY_DEVICEW()
        dd.cb = sizeof(DISPLAY_DEVICEW)
        if user32.EnumDisplayDevicesW(device, 0, byref(dd), 0):
            src = (dd.DeviceID or "").strip().lower()
            if src:
                return "mid:" + hashlib.sha1(src.encode("utf-8", "replace")).hexdigest()[:10]
    except Exception:
        pass
    return ""


def list_monitors():
    """返回显示器列表（按虚拟桌面从左到右排序）。

    每项：index / device / primary / work=(l,t,r,b) / rect=(l,t,r,b) /
          w,h（屏幕真实分辨率，rcMonitor）/ ww,wh（工作区尺寸，rcWork） /
          stable（稳定 ID，见 monitor_stable_id，可能为空）
    work 是扣除任务栏后的可用区，窗口定位一律用它；对外展示「分辨率」用 w×h。
    """
    found = []

    def _cb(hmon, hdc, lprc, data):
        mi = MONITORINFOEXW()
        mi.cbSize = sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, byref(mi)):
            work = mi.rcWork
            rect = mi.rcMonitor
            found.append({
                "device": mi.szDevice,
                "stable": monitor_stable_id(mi.szDevice),
                "primary": bool(mi.dwFlags & MONITORINFOF_PRIMARY),
                "work": (work.left, work.top, work.right, work.bottom),
                "rect": (rect.left, rect.top, rect.right, rect.bottom),
                "w": rect.right - rect.left,
                "h": rect.bottom - rect.top,
                "ww": work.right - work.left,
                "wh": work.bottom - work.top,
            })
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_cb), 0)
    found.sort(key=lambda m: (m["rect"][0], m["rect"][1]))
    for i, m in enumerate(found):
        m["index"] = i
    return found


# ---------------------------------------------------------------- 进程

def process_path(pid):
    """取进程完整路径；权限不足返回空串。"""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(MAX_PATH * 2)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


class UNICODE_STRING(Structure):
    _fields_ = [("Length", wintypes.USHORT),
                ("MaximumLength", wintypes.USHORT),
                ("Buffer", c_void_p)]


def process_cmdline(pid):
    """取进程命令行，用来区分同一 exe 的不同实例（如 Edge 的不同 profile）。

    只读查询，权限不足或系统版本不支持时返回空串，不影响定位主流程。
    """
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtQueryInformationProcess.argtypes = [
            wintypes.HANDLE, ctypes.c_int, c_void_p,
            ctypes.c_ulong, POINTER(ctypes.c_ulong)]
        ntdll.NtQueryInformationProcess.restype = ctypes.c_long
        size = ctypes.c_ulong(4096)
        buf = ctypes.create_string_buffer(size.value)
        # 60 = ProcessCommandLineInformation
        st = ntdll.NtQueryInformationProcess(h, 60, buf, size, byref(size))
        if st != 0:
            if not (4096 < size.value < 65536):
                return ""
            buf = ctypes.create_string_buffer(size.value)
            st = ntdll.NtQueryInformationProcess(h, 60, buf, size, byref(size))
            if st != 0:
                return ""
        us = UNICODE_STRING.from_buffer(buf)
        if not us.Buffer or not us.Length:
            return ""
        return ctypes.wstring_at(us.Buffer, us.Length // 2)
    except Exception:
        return ""
    finally:
        kernel32.CloseHandle(h)


def is_elevated_process(pid):
    """该进程是否以提升权限（管理员）运行。

    以前拿「OpenProcess 能否成功」当依据，对雷神加速器这类以管理员启动、
    但允许查询的进程会误判成普通权限，日志里就说不出真正原因。
    改为读令牌的 TokenElevation —— 这才是 UIPI 挡住 SetWindowPos 的成因。
    """
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return False
    try:
        tok = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(h, TOKEN_QUERY, byref(tok)):
            return False
        try:
            el = TOKEN_ELEVATION()
            n = wintypes.DWORD()
            if advapi32.GetTokenInformation(tok, TOKEN_ELEVATION_CLASS,
                                            byref(el), sizeof(el), byref(n)):
                return bool(el.TokenIsElevated)
            return False
        finally:
            kernel32.CloseHandle(tok)
    finally:
        kernel32.CloseHandle(h)


def self_elevated():
    """本进程是否以管理员运行（决定「权限不足」提示该怎么写）。"""
    return is_elevated_process(os.getpid())


def relaunch_as_admin(params=""):
    """以管理员身份重新拉起本程序。

    UAC 档位是「不提示直接提升」(ConsentPromptBehaviorAdmin=0) 时静默生效，
    其余档位会弹一次确认框。返回值只代表是否成功发起，不代表新进程已就绪。
    """
    import sys
    sh = ctypes.WinDLL("shell32", use_last_error=True)
    sh.ShellExecuteW.restype = ctypes.c_void_p
    sh.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                 wintypes.LPCWSTR, wintypes.LPCWSTR, c_int]
    script = os.path.abspath(sys.argv[0])
    if getattr(sys, "frozen", False):
        # 打包版：sys.executable 就是 AutoPlace.exe，不能再把脚本路径当参数传
        exe = sys.executable
        arg = params or ""
        cwd = os.path.dirname(exe)
    else:
        exe = sys.executable
        arg = '"%s"' % script
        if params:
            arg += " " + params
        cwd = os.path.dirname(script)
    rc = sh.ShellExecuteW(None, "runas", exe, arg, cwd, 1)
    return bool(rc and rc > 32)


_PROC_SNAPSHOT = {"at": 0.0, "map": {}}


def proc_table(max_age=2.0):
    """pid -> (父 pid, exe 文件名) 的全表快照，2 秒内复用。

    Toolhelp 快照一次拿全表，比逐个 OpenProcess 便宜；命中缓存时开销为零。
    """
    now = time.time()
    if now - _PROC_SNAPSHOT["at"] < max_age and _PROC_SNAPSHOT["map"]:
        return _PROC_SNAPSHOT["map"]
    table = {}
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap and snap != wintypes.HANDLE(-1).value:
        try:
            e = PROCESSENTRY32W()
            e.dwSize = sizeof(PROCESSENTRY32W)
            if kernel32.Process32FirstW(snap, byref(e)):
                while True:
                    table[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile)
                    if not kernel32.Process32NextW(snap, byref(e)):
                        break
        finally:
            kernel32.CloseHandle(snap)
    if table:
        _PROC_SNAPSHOT["at"] = now
        _PROC_SNAPSHOT["map"] = table
    return table


def parent_pid(pid):
    row = proc_table().get(int(pid))
    return row[0] if row else 0


def ancestor_exes(pid, depth=5):
    """沿父进程链向上取 exe 文件名（不含自身，由近到远）。

    WeGame、百度网盘这类程序，窗口属于子进程（browser.exe、
    BaiduNetdiskUnite.exe），用户配的却是启动器的名字。拿到祖先链
    才能按「用户认识的那个 exe」去匹配。
    """
    table = proc_table()
    out = []
    cur = int(pid)
    for _ in range(max(1, depth)):
        row = table.get(cur)
        if not row:
            break
        ppid, exe = row
        if not ppid or ppid == cur:
            break
        parent = table.get(ppid)
        if not parent:
            break
        name = (parent[1] or "").lower()
        if name and name not in out:
            out.append(name)
        cur = ppid
    return out


def app_user_model_id(pid):
    """进程的 AUMID（如 Microsoft.WindowsCalculator_8wekyb3d8bbwe!App）。

    UWP/商店应用靠这个标识，普通 Win32 进程返回空串。
    注意 UWP 窗口常由 ApplicationFrameHost.exe 代管，那时这里拿不到，
    需要调用方再试 SHGetPropertyStoreForWindow —— 见 window_app_id()。
    """
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        n = wintypes.UINT(260)
        if kernel32.GetApplicationUserModelId(h, byref(n), buf):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def _callvt(obj, index, restype, *argtypes):
    """按 vtable 下标调 COM 方法。"""
    vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(vtbl[index])


def window_app_id(hwnd):
    """窗口的 AppUserModelID（如 Microsoft.WindowsCalculator_8wekyb3d8bbwe!App）。

    UWP 窗口基本都由 ApplicationFrameHost.exe 代管，进程本身的 AUMID 是空的，
    只有窗口属性里才有真实值 —— 取不到这里就永远匹配不上 UWP 应用。
    """
    ps = c_void_p()
    try:
        hr = shell32.SHGetPropertyStoreForWindow(int(hwnd), byref(IID_IPropertyStore),
                                                 byref(ps))
    except Exception:
        return ""
    if hr != 0 or not ps:
        return ""
    pv = PROPVARIANT()
    try:
        # IPropertyStore::GetValue 是 vtable 第 5 个方法
        getval = _callvt(ps, 5, ctypes.c_long, POINTER(PROPERTYKEY), POINTER(PROPVARIANT))
        # 注意：属性存在时这里返回 S_FALSE(0x1)，不是 S_OK(0x0)，只有 <0 才是真失败
        if getval(ps, byref(PKEY_AppUserModel_ID), byref(pv)) < 0:
            return ""
        if pv.vt == VT_LPWSTR and pv.p:
            return ctypes.cast(pv.p, c_wchar_p).value or ""
        return ""
    except Exception:
        return ""
    finally:
        try:
            ole32.PropVariantClear(byref(pv))
        except Exception:
            pass
        try:
            _callvt(ps, 2, ctypes.c_ulong)(ps)      # Release
        except Exception:
            pass


def window_rect(hwnd):
    """窗口外框矩形 (l, t, r, b)；失败返回 None。"""
    r = RECT()
    if user32.GetWindowRect(hwnd, byref(r)):
        return (r.left, r.top, r.right, r.bottom)
    return None


SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


def virtual_screen():
    """所有显示器拼起来的虚拟桌面矩形 (l, t, r, b)。"""
    l = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    t = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    w = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    h = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return (l, t, l + w, t + h)


def rects_intersect(a, b):
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def offscreen(hwnd):
    """窗口是否完全落在虚拟桌面之外。

    有些程序会留一个坐标 -25000 之类的隐藏窗口（IsWindowVisible 仍报 True），
    对它们调 SetWindowPos 必然失败，只会在日志里刷「无法移动」。
    """
    r = window_rect(hwnd)
    if not r:
        return True
    return not rects_intersect(r, virtual_screen())


# ---------------------------------------------------------------- 窗口

_CLSID_VDM = GUID()
_CLSID_VDM.Data1 = 0xAA509086
_CLSID_VDM.Data2 = 0x5CA9
_CLSID_VDM.Data3 = 0x4C25
for _i, _b in enumerate((0x8F, 0x95, 0x58, 0x9D, 0x3C, 0x07, 0xB4, 0x8A)):
    _CLSID_VDM.Data4[_i] = _b
_IID_VDM = GUID()
_IID_VDM.Data1 = 0xA5CD92FF
_IID_VDM.Data2 = 0x29BE
_IID_VDM.Data3 = 0x454C
for _i, _b in enumerate((0x8D, 0x04, 0xD8, 0x28, 0x79, 0xFB, 0x3F, 0x1B)):
    _IID_VDM.Data4[_i] = _b


def is_cloaked(hwnd):
    """窗口是否被 DWM 隐藏（后台 UWP、已关闭的悬浮窗等）。"""
    if dwmapi is None:
        return False
    try:
        v = wintypes.DWORD(0)
        hr = dwmapi.DwmGetWindowAttribute(int(hwnd), DWMWA_CLOAKED, byref(v), sizeof(v))
        return hr == 0 and v.value != 0
    except Exception:
        return False


_VDM_TLS = threading.local()


def _vdm_ptr():
    """每线程缓存的 IVirtualDesktopManager 指针（创建失败缓存 None，不反复重试）。"""
    if hasattr(_VDM_TLS, "p"):
        return _VDM_TLS.p
    p = None
    try:
        try:
            ole32.CoInitializeEx(None, 0x0)
        except Exception:
            pass
        ptr = c_void_p()
        hr = ole32.CoCreateInstance(byref(_CLSID_VDM), None, 0x17,
                                    byref(_IID_VDM), byref(ptr))
        if hr == 0 and ptr:
            p = ptr
    except Exception:
        p = None
    _VDM_TLS.p = p
    return p


def is_on_current_virtual_desktop(hwnd):
    """窗口是否在当前虚拟桌面；接口不可用时按 True 处理（不误伤）。"""
    p = _vdm_ptr()
    if not p:
        return True
    try:
        fn = _callvt(p, 3, ctypes.c_long, wintypes.HWND, POINTER(wintypes.BOOL))
        b = wintypes.BOOL(1)
        hr = fn(p, int(hwnd), byref(b))
        return bool(b.value) if hr == 0 else True
    except Exception:
        _VDM_TLS.p = None
        return True


def list_windows(exclude_pids=()):
    """枚举有标题的顶层可见窗口。

    每项：hwnd / pid / exe（文件名）/ path / title / class
    """
    out = []
    exclude = set(exclude_pids)

    def _cb(hwnd, data):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            if user32.GetWindow(hwnd, GW_OWNER):
                return True
            if user32.GetWindowTextLengthW(hwnd) <= 0:
                return True
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if ex & WS_EX_TOOLWINDOW and not (ex & WS_EX_APPWINDOW):
                return True
            if is_cloaked(hwnd) or not is_on_current_virtual_desktop(hwnd):
                return True

            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, byref(pid))
            if pid.value in exclude:
                return True

            tbuf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, tbuf, 512)
            cbuf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cbuf, 256)
            path = process_path(pid.value)
            exe = path.rsplit("\\", 1)[-1] if path else ""

            out.append({
                "hwnd": int(hwnd or 0),
                "pid": pid.value,
                "path": path,
                "exe": exe,
                "title": tbuf.value,
                "class": cbuf.value,
            })
        except Exception:
            pass
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return out


_MOVE_ERR = {"code": 0, "hwnd": 0}


def last_move_error():
    """最近一次移动失败的系统错误码（0 表示成功）。"""
    return _MOVE_ERR["code"]


def _record_move(hwnd, ok, code=0):
    _MOVE_ERR["hwnd"] = int(hwnd)
    _MOVE_ERR["code"] = 0 if ok else (code or ctypes.get_last_error() or 1)
    return ok


def _place_noactivate(hwnd, work, maximize):
    """把还原位置设到 work 并按需最大化，全程不激活窗口。

    不能走 ShowWindow(SW_RESTORE/SW_MAXIMIZE)：这两个都会把窗口激活成前台，
    自动归位时就会把用户正在用的窗口焦点抢走。改用 WINDOWPLACEMENT：
    只改 rcNormalPosition 与 showCmd，系统直接重排，不动前台。
    """
    try:
        prev_fg = int(user32.GetForegroundWindow() or 0)
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        if not user32.GetWindowPlacement(hwnd, byref(wp)):
            return False
        wp.rcNormalPosition = RECT(int(work[0]), int(work[1]), int(work[2]), int(work[3]))
        wp.showCmd = SW_MAXIMIZE if maximize else SW_SHOWNORMAL
        ok = bool(user32.SetWindowPlacement(hwnd, byref(wp)))
        if ok and prev_fg and prev_fg != int(hwnd):
            # 普通窗口→最大化 这一步系统可能顺手激活窗口；把前台还给原窗口
            if int(user32.GetForegroundWindow() or 0) == int(hwnd):
                try:
                    user32.SetForegroundWindow(prev_fg)
                except Exception:
                    pass
        return ok
    except Exception:
        return False


def restore_noactivate(hwnd):
    """把最小化窗口还原，尽量不激活它（不再直接 ShowWindow(SW_RESTORE) 抢焦点）。"""
    try:
        prev = int(user32.GetForegroundWindow() or 0)
        wp = WINDOWPLACEMENT()
        wp.length = sizeof(WINDOWPLACEMENT)
        if user32.GetWindowPlacement(hwnd, byref(wp)):
            wp.showCmd = SW_SHOWNOACTIVATE
            if user32.SetWindowPlacement(hwnd, byref(wp)) and not user32.IsIconic(hwnd):
                if prev and prev != int(hwnd) and int(user32.GetForegroundWindow() or 0) == int(hwnd):
                    try:
                        user32.SetForegroundWindow(prev)
                    except Exception:
                        pass
                return True
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        if not user32.IsIconic(hwnd):
            return True
        # 最后退路：SW_RESTORE 会激活，随后把前台还给原窗口
        user32.ShowWindow(hwnd, SW_RESTORE)
        if prev and prev != int(hwnd) and int(user32.GetForegroundWindow() or 0) == int(hwnd):
            try:
                user32.SetForegroundWindow(prev)
            except Exception:
                pass
        return True
    except Exception:
        return False


def rect_in(rect, work, tol=8):
    """窗口外框是否完整落在 work 内（四边都不越界）。"""
    if not rect:
        return False
    return (rect[0] >= work[0] - tol and rect[1] >= work[1] - tol and
            rect[2] <= work[2] + tol and rect[3] <= work[3] + tol)


def rect_matches(rect, work, tol=12):
    """窗口外框是否与 work 基本重合（四边误差 ≤ tol）。"""
    if not rect:
        return False
    return all(abs(int(rect[i]) - int(work[i])) <= tol for i in range(4))


def move_to_workarea(hwnd, work, maximize=True):
    """把窗口搬到 work 矩形（l,t,r,b）内并按需最大化。

    最小化窗口先无激活还原（restore_noactivate）；已最大化的窗口必须走
    WINDOWPLACEMENT（见 _place_noactivate），不用 ShowWindow，避免抢前台焦点。
    跨显示器 DPI 不同，第一次 SetWindowPos 尺寸可能按旧 DPI 放大，所以设两次。

    落位后校验完整外框（不只是中心点）：未落进目标区域时再补一次，仍不行就
    如实返回 False，让上层重试而不是把越界窗口当成「已就位」。
    """
    try:
        if user32.IsIconic(hwnd):
            restore_noactivate(hwnd)
        zoomed = bool(user32.IsZoomed(hwnd))
        l, t, r, b = work
        code = 0
        if zoomed:
            ok = _place_noactivate(hwnd, work, maximize)
            code = ctypes.get_last_error()
        else:
            flags = SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
            ok = bool(user32.SetWindowPos(hwnd, c_void_p(0), l, t, r - l, b - t, flags))
            code = ctypes.get_last_error()
            if maximize:
                if not _place_noactivate(hwnd, work, True):
                    user32.ShowWindow(hwnd, SW_MAXIMIZE)
            else:
                user32.SetWindowPos(hwnd, c_void_p(0), l, t, r - l, b - t,
                                    SWP_NOZORDER | SWP_NOACTIVATE)

        if not ok:
            return _record_move(hwnd, False, code)
        rect = window_rect(hwnd)
        if not rect:
            return _record_move(hwnd, False, code)
        good = rect_matches(rect, work) if maximize else rect_in(rect, work)
        if not good:
            # 跨 DPI 第二次校正，或应用第一次改回后补一次
            user32.SetWindowPos(hwnd, c_void_p(0), l, t, r - l, b - t,
                                SWP_NOZORDER | SWP_NOACTIVATE)
            if maximize:
                _place_noactivate(hwnd, work, True)
            rect = window_rect(hwnd)
            good = rect_matches(rect, work) if maximize else rect_in(rect, work)
        return _record_move(hwnd, good, code)
    except Exception:
        return _record_move(hwnd, False)


def move_to_rect(hwnd, rect, maximize=False):
    """把窗口精确摆到 rect（l,t,r,b）；maximize=True 时按该区域最大化。"""
    try:
        if maximize:
            return move_to_workarea(hwnd, rect, True)
        if user32.IsIconic(hwnd):
            restore_noactivate(hwnd)
        l, t, r, b = (int(x) for x in rect)
        if user32.IsZoomed(hwnd):
            ok = _place_noactivate(hwnd, (l, t, r, b), False)
            code = ctypes.get_last_error()
        else:
            ok = bool(user32.SetWindowPos(hwnd, c_void_p(0), l, t, r - l, b - t,
                                          SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED))
            code = ctypes.get_last_error()
            user32.SetWindowPos(hwnd, c_void_p(0), l, t, r - l, b - t,
                                SWP_NOZORDER | SWP_NOACTIVATE)
        if not ok:
            return _record_move(hwnd, False, code)
        after = window_rect(hwnd)
        good = rect_matches(after, (l, t, r, b), tol=16)
        return _record_move(hwnd, good, code)
    except Exception:
        return _record_move(hwnd, False)


def _is_fullscreen_rect(rect, mon_rect, style, tol=4):
    """纯判定：无标题栏（非 WS_CAPTION）且外框贴满所在显示器整屏。"""
    if int(style) & WS_CAPTION:
        return False
    return all(abs(int(rect[i]) - int(mon_rect[i])) <= tol for i in range(4))


def _covers_monitor(rect, mon_rect, ratio=0.97):
    """无标题栏窗口与显示器相交面积是否 ≥ 整屏的 ratio（容错边框全屏）。"""
    if not rect or not mon_rect:
        return False
    iw = min(rect[2], mon_rect[2]) - max(rect[0], mon_rect[0])
    ih = min(rect[3], mon_rect[3]) - max(rect[1], mon_rect[1])
    if iw <= 0 or ih <= 0:
        return False
    mw = max(1, mon_rect[2] - mon_rect[0])
    mh = max(1, mon_rect[3] - mon_rect[1])
    return iw * ih >= mw * mh * ratio


def is_fullscreen(hwnd, tol=4):
    """窗口是否处于独占/无边框全屏：无标题栏且外框铺满所在显示器整屏。

    覆盖两种形态：严格贴满整屏，以及无标题栏、相交面积 ≥97% 的边框全屏。
    普通最大化窗口带 WS_CAPTION 且只铺到工作区（任务栏之上），不会误判。
    只读检查，不改动窗口。
    """
    try:
        r = window_rect(hwnd)
        if not r:
            return False
        style = user32.GetWindowLongW(hwnd, GWL_STYLE)
        hmon = user32.MonitorFromWindow(hwnd, 2)   # MONITOR_DEFAULTTONEAREST
        if not hmon:
            return False
        mi = MONITORINFOEXW()
        mi.cbSize = sizeof(MONITORINFOEXW)
        if not user32.GetMonitorInfoW(hmon, byref(mi)):
            return False
        m = (mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom)
        if _is_fullscreen_rect(r, m, style, tol):
            return True
        if not (int(style) & WS_CAPTION) and _covers_monitor(r, m):
            return True
        return False
    except Exception:
        return False


def move_keep_size(hwnd, work):
    """只把窗口挪到 work 区域中央，保持原尺寸不变。

    登录框、确认对话框这类小窗口不该被铺满整屏，挪过去就行。
    同样校验完整外框并返回是否落到了目标区域。
    """
    try:
        if user32.IsIconic(hwnd):
            restore_noactivate(hwnd)
        r = window_rect(hwnd)
        if not r:
            return _record_move(hwnd, False)
        w, h = r[2] - r[0], r[3] - r[1]
        l, t, rr, b = work
        x = l + max(0, ((rr - l) - w) // 2)
        y = t + max(0, ((b - t) - h) // 2)
        ok = bool(user32.SetWindowPos(hwnd, c_void_p(0), x, y, 0, 0,
                                      SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE))
        code = ctypes.get_last_error()
        if not ok:
            return _record_move(hwnd, False, code)
        after = window_rect(hwnd)
        if not after:
            return _record_move(hwnd, False, code)
        good = rect_in(after, work)
        return _record_move(hwnd, good, code)
    except Exception:
        return _record_move(hwnd, False)


def window_monitor_index(hwnd, monitors):
    """窗口当前落在哪个显示器上（按矩形中心点判定）。"""
    mi = MONITORINFOEXW()
    mi.cbSize = sizeof(MONITORINFOEXW)
    hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    if not hmon or not user32.GetMonitorInfoW(hmon, byref(mi)):
        return -1
    for m in monitors:
        if m["device"] == mi.szDevice:
            return m["index"]
    return -1


def window_alive(hwnd):
    """窗口句柄是否仍有效。"""
    try:
        return bool(user32.IsWindow(hwnd))
    except Exception:
        return False


# ---------------------------------------------------------------- 图标

def make_solid_icon(color=(70, 120, 220), size=32):
    """画一个纯色圆角方块图标，避免依赖外部 ico 文件。"""
    try:
        hdc_screen = user32.GetDC(None)
        hdc = gdi32.CreateCompatibleDC(hdc_screen)

        bmi = BITMAPINFOHEADER()
        bmi.biSize = sizeof(BITMAPINFOHEADER)
        bmi.biWidth = size
        bmi.biHeight = -size  # 负数 = 自上而下
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = BI_RGB

        bits = c_void_p()
        hbm = gdi32.CreateDIBSection(hdc, byref(bmi), DIB_RGB_COLORS, byref(bits), None, 0)
        r, g, b = color
        bits_addr = bits.value
        if not bits_addr:
            return None
        buf = (ctypes.c_ubyte * (size * size * 4)).from_address(bits_addr)
        for y in range(size):
            for x in range(size):
                i = (y * size + x) * 4
                buf[i + 0] = b
                buf[i + 1] = g
                buf[i + 2] = r
                buf[i + 3] = 255

        mask = gdi32.CreateBitmap(size, size, 1, 1, None)

        ii = ICONINFO()
        ii.fIcon = True
        ii.hbmMask = mask
        ii.hbmColor = hbm
        hicon = user32.CreateIconIndirect(byref(ii))

        gdi32.DeleteObject(hbm)
        gdi32.DeleteObject(mask)
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(None, hdc_screen)
        return hicon
    except Exception:
        return None


def default_icon():
    return user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))


# 图标与 winapi.py 同目录；找不到就回退自绘方块
# running=品牌蓝（运行中）/ paused=灰（已暂停）/ error=橙红（异常）
ICON_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_FILE = os.path.join(ICON_DIR, "icon.ico")
ICON_STATE_FILES = {
    "running": ICON_FILE,
    "paused": os.path.join(ICON_DIR, "icon-paused.ico"),
    "error": os.path.join(ICON_DIR, "icon-error.ico"),
}
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXSMICON = 49

user32.LoadImageW.argtypes = [wintypes.HINSTANCE, c_wchar_p, wintypes.UINT,
                              c_int, c_int, wintypes.UINT]
user32.LoadImageW.restype = wintypes.HANDLE
user32.GetSystemMetrics.argtypes = [c_int]
user32.GetSystemMetrics.restype = c_int


def load_icon_file(path=None, size=None):
    """从 .ico 加载托盘图标，按系统小图标尺寸取对应那一档。"""
    path = path or ICON_FILE
    try:
        if not os.path.exists(path):
            return None
        if not size:
            size = user32.GetSystemMetrics(SM_CXSMICON) or 16
        h = user32.LoadImageW(None, path, IMAGE_ICON, size, size, LR_LOADFROMFILE)
        return h or None
    except Exception:
        return None


# ---------------------------------------------------------------- 托盘

class Tray:
    """隐藏窗口 + 托盘图标 + 右键菜单。

    用法：
        tray = Tray("AutoPlace", on_command)
        tray.set_tip("AutoPlace 运行中")
        tray.run()          # 阻塞的消息循环
    """

    CLASS_NAME = "AutoPlaceHostWnd"

    def __init__(self, tooltip, on_command):
        self.on_command = on_command
        self.hwnd = None
        self._wndproc = WNDPROC(self._proc)   # 必须保住引用
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.icon = load_icon_file() or make_solid_icon() or default_icon()
        self._state_icons = {"running": self.icon}
        self.state = "running"
        self._last_tip = tooltip
        self.alive = True
        self._build_window()
        self.icon_ok, self.icon_err = self._add_icon(tooltip)

    def _build_window(self):
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = ctypes.cast(self._wndproc, c_void_p)
        wc.hInstance = hinst
        wc.lpszClassName = self.CLASS_NAME
        user32.RegisterClassExW(byref(wc))
        # 用普通隐藏窗口而非 HWND_MESSAGE：message-only 窗口在 Win10/11 上
        # 归属的桌面/线程不固定，Shell 通知区域有时不给它分配图标槽位。
        # WS_POPUP 不显示，WS_EX_TOOLWINDOW 保证不占任务栏和 Alt-Tab。
        self.hwnd = user32.CreateWindowExW(
            WS_EX_TOOLWINDOW, self.CLASS_NAME, "AutoPlace", WS_POPUP,
            0, 0, 0, 0, None, None, hinst, None)

    def _nic(self, tooltip=""):
        nid = NOTIFYICONDATAW()
        nid.cbSize = sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.icon
        nid.szTip = (tooltip or self._last_tip or "")[:120]
        return nid

    def _add_icon(self, tooltip, retries=3):
        """加图标；查返回值，失败重试。返回 (成功, 最后一次错误码)。

        Shell 还没就绪（开机早期、Explorer 重启中）时 NIM_ADD 会返回 0，
        以前静默失败，从日志上完全看不出托盘为什么没图标。
        """
        if not self.hwnd:
            return False, -1
        for i in range(retries):
            nid = self._nic(tooltip)
            if shell32.Shell_NotifyIconW(NIM_ADD, byref(nid)):
                # v4 才支持 lParam 携带消息类型，菜单不会错位
                nid.uVersion = NOTIFYICON_VERSION_4
                shell32.Shell_NotifyIconW(NIM_SETVERSION, byref(nid))
                return True, 0
            if i < retries - 1:
                time.sleep(0.5)
        return False, ctypes.get_last_error()

    def set_tip(self, tooltip):
        self._last_tip = tooltip
        if not self.hwnd:
            return
        nid = self._nic(tooltip)
        shell32.Shell_NotifyIconW(NIM_MODIFY, byref(nid))

    def set_state(self, state, tooltip=None):
        """切换托盘图标状态并更新悬停提示。

        state: running（蓝）/ paused（灰）/ error（橙红）。图标文件缺失时保持原图标；
        提示文字不传则沿用上一次的。托盘图标未注册成功时只记录状态，不抛异常。
        """
        if tooltip is not None:
            self._last_tip = tooltip
        state = state if state in ICON_STATE_FILES else "running"
        if state not in self._state_icons:
            self._state_icons[state] = load_icon_file(ICON_STATE_FILES[state])
        h = self._state_icons.get(state)
        if h:
            self.state = state
            self.icon = h
        if not self.hwnd or not getattr(self, "icon_ok", False):
            return
        try:
            nid = self._nic("")
            shell32.Shell_NotifyIconW(NIM_MODIFY, byref(nid))
        except Exception:
            pass

    def notify(self, title, text, warning=False):
        """弹一次托盘气泡提示。失败不抛异常（图标没注册成功时直接放弃）。"""
        if not self.hwnd or not getattr(self, "icon_ok", False):
            return False
        try:
            nid = self._nic("")
            nid.uFlags = NIF_INFO
            nid.szInfo = str(text)[:255]
            nid.szInfoTitle = str(title)[:63]
            nid.dwInfoFlags = NIIF_WARNING if warning else NIIF_INFO
            return bool(shell32.Shell_NotifyIconW(NIM_MODIFY, byref(nid)))
        except Exception:
            return False

    def _proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                low = lparam & 0xFFFF
                if low == WM_RBUTTONUP:
                    self._popup()
                elif low == WM_LBUTTONUP:
                    self.on_command("show")
                return 0
            if msg == WM_HOTKEY:
                try:
                    self.on_command(("hotkey", int(wparam)))
                except Exception:
                    pass
                return 0
            if msg == self.taskbar_created:
                # Explorer 重启后图标会消失，必须重新注册
                self.icon_ok, self.icon_err = self._add_icon(self._last_tip or i18n.t("AutoPlace 运行中"))
                return 0
            if msg == WM_CLOSE:
                self.stop()
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _popup(self):
        """菜单项为 (label, checked) 或 (cmd, label, checked)。

        cmd 是命令标识（回调里用，不随语言变化），label 是显示文本（可为译文）；
        checked=None 表示分隔线或禁用项；用 TPM_RETURNCMD 避免阻塞消息循环。
        """
        items = self.on_command("menu") or []
        menu = user32.CreatePopupMenu()
        cmds = {}
        nid = 100
        for it in items:
            if len(it) == 3:
                cmd, label, checked = it
            else:
                label, checked = it
                cmd = label
            if label == "-":
                user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                continue
            flags = MF_STRING
            if checked is None:
                flags |= MF_GRAYED
            elif checked:
                flags |= MF_CHECKED
            user32.AppendMenuW(menu, flags, nid, label)
            cmds[nid] = cmd
            nid += 1

        pt = POINT()
        user32.GetCursorPos(byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        chosen = user32.TrackPopupMenu(menu, TPM_LEFTALIGN | TPM_RIGHTBUTTON | TPM_RETURNCMD,
                                       pt.x, pt.y, 0, self.hwnd, None)
        user32.DestroyMenu(menu)
        if chosen:
            self.on_command(("pick", cmds.get(chosen, "")))

    def register_hotkeys(self, combos):
        """combos: [(id, modifiers, vk), ...]；被别的程序占用时跳过，不影响运行。"""
        if not self.hwnd:
            return []
        ok_ids = []
        for hid, mods, vk in combos:
            try:
                if user32.RegisterHotKey(self.hwnd, hid, mods | MOD_NOREPEAT, vk):
                    ok_ids.append(hid)
            except Exception:
                pass
        return ok_ids

    def unregister_hotkeys(self, ids):
        if not self.hwnd:
            return
        for hid in ids or []:
            try:
                user32.UnregisterHotKey(self.hwnd, hid)
            except Exception:
                pass

    def stop(self):
        self.alive = False
        if self.hwnd:
            nid = self._nic()
            shell32.Shell_NotifyIconW(NIM_DELETE, byref(nid))
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None

    def run(self):
        msg = MSG()
        while self.alive and user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            try:
                user32.TranslateMessage(byref(msg))
                user32.DispatchMessageW(byref(msg))
            except Exception:
                pass

    def quit(self):
        self.stop()
        try:
            user32.PostQuitMessage(0)
        except Exception:
            pass


# ---------------------------------------------------------------- 事件钩子

class ShowHook:
    """监听顶层窗口显示/标题变化/最小化结束事件。回调签名 callback(hwnd, event)。

    注册三个钩子：
      EVENT_OBJECT_SHOW         —— 窗口显示
      EVENT_OBJECT_NAMECHANGE   —— 标题变化。有些程序先显示空白窗口、稍后才设标题，
                                   那一刻 SHOW 已过（且因无标题被丢弃），只靠这条兜住。
      EVENT_SYSTEM_MINIMIZEEND  —— 最小化窗口被还原：之前还原靠 60 秒巡检兜底。

    注意：OutOfContext 钩子要求注册线程持续泵消息，所以必须在 Tray.run()
    所在的主线程里创建。
    """

    def __init__(self, callback):
        self.callback = callback
        self._proc = EVENTPROC(self._on_event)   # 保住引用
        self.handle = None
        self.handle_name = None
        self.handle_min = None

    def _on_event(self, hook, event, hwnd, id_object, id_child, tid, ts):
        if not hwnd or id_object != OBJID_WINDOW or id_child != 0:
            return
        # NAMECHANGE 对子控件（按钮、标签）也会触发，只认顶层窗口，
        # 否则控件改个文字就会被当成窗口搬走。
        if user32.GetAncestor(hwnd, GA_ROOT) != hwnd:
            return
        try:
            self.callback(hwnd, event)
        except Exception:
            pass

    def install(self):
        flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
        self.handle = user32.SetWinEventHook(
            EVENT_OBJECT_SHOW, EVENT_OBJECT_SHOW, None, self._proc, 0, 0, flags)
        self.handle_name = user32.SetWinEventHook(
            EVENT_OBJECT_NAMECHANGE, EVENT_OBJECT_NAMECHANGE, None, self._proc, 0, 0, flags)
        self.handle_min = user32.SetWinEventHook(
            EVENT_SYSTEM_MINIMIZEEND, EVENT_SYSTEM_MINIMIZEEND, None, self._proc, 0, 0, flags)
        return bool(self.handle)

    def uninstall(self):
        for h in (self.handle, self.handle_name, self.handle_min):
            if h:
                user32.UnhookWinEvent(h)
        self.handle = None
        self.handle_name = None
        self.handle_min = None


def pump(timeout=0):
    """在别的线程里手动泵一下消息（GUI 线程偶尔需要）。"""
    msg = MSG()
    while user32.PeekMessageW(byref(msg), None, 0, 0, 1):
        user32.TranslateMessage(byref(msg))
        user32.DispatchMessageW(byref(msg))


class UserMoveHook:
    """监听「用户亲手拖动/缩放窗口结束」这一个事件。

    关键区别：EVENT_SYSTEM_MOVESIZEEND 只在用户用鼠标拖标题栏或拉边框时触发，
    程序自己调 SetWindowPos 不会触发。所以它能精确区分「用户想把它放在这」
    和「软件自己把窗口挪走了」—— 这是旧版 seen 集合做不到的。
    """

    def __init__(self, callback):
        self.callback = callback
        self._proc = EVENTPROC(self._on_event)
        self.handle = None

    def _on_event(self, hook, event, hwnd, id_object, id_child, tid, ts):
        if not hwnd:
            return
        try:
            self.callback(int(hwnd))
        except Exception:
            pass

    def install(self):
        self.handle = user32.SetWinEventHook(
            EVENT_SYSTEM_MOVESIZEEND, EVENT_SYSTEM_MOVESIZEEND, None, self._proc,
            0, 0, WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS)
        return bool(self.handle)

    def uninstall(self):
        if self.handle:
            user32.UnhookWinEvent(self.handle)
        self.handle = None
