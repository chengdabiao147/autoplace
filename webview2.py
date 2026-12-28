"""内嵌 WebView2 设置窗口（纯 ctypes，不引入 Python 第三方依赖）。

通过随包分发的 WebView2Loader.dll 调 CreateCoreWebView2EnvironmentWithOptions，
在 AutoPlace 自己进程里的 Win32 窗口内嵌 WebView2 控件，加载本地设置页
（127.0.0.1 + 随机令牌），不再依赖系统 Edge/Chrome。

- 没装 WebView2 Runtime 或缺少 Loader DLL 时 available() 为 False，调用方回退浏览器方式
- 初始化失败 / 窗口被用户关掉，通过 on_error / on_closed 回调通知调用方
"""

import ctypes
import os
import sys
import threading
from ctypes import (
    POINTER,
    WINFUNCTYPE,
    byref,
    c_long,
    c_longlong,
    c_uint,
    c_ulong,
    c_ulonglong,
    c_void_p,
    c_wchar_p,
    cast,
    sizeof,
    wintypes,
)

import i18n
import winapi

BASE = os.path.dirname(os.path.abspath(__file__))
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_VISIBLE = 0x10000000
WM_SIZE = 0x0005
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
SIZE_MINIMIZED = 1
WM_APP = 0x8000
WM_APP_ACTIVATE = WM_APP + 10
WM_APP_FAIL = WM_APP + 11
IDC_ARROW = 32512
WND_CLASS = "AutoPlaceSettingsWnd"


class RECT(ctypes.Structure):
    _fields_ = [("left", c_long), ("top", c_long),
                ("right", c_long), ("bottom", c_long)]


user32.CreateWindowExW.argtypes = [c_uint, c_wchar_p, c_wchar_p, c_uint,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   c_void_p, c_void_p, c_void_p, c_void_p]
user32.CreateWindowExW.restype = c_void_p
user32.PostMessageW.argtypes = [c_void_p, c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
user32.PostMessageW.restype = ctypes.c_int
user32.ShowWindow.argtypes = [c_void_p, ctypes.c_int]
user32.IsIconic.argtypes = [c_void_p]
user32.IsIconic.restype = ctypes.c_int
user32.SetForegroundWindow.argtypes = [c_void_p]
user32.DestroyWindow.argtypes = [c_void_p]
user32.DestroyWindow.restype = ctypes.c_int
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.LoadCursorW.argtypes = [c_void_p, c_void_p]
user32.LoadCursorW.restype = c_void_p
user32.GetClientRect.argtypes = [c_void_p, POINTER(RECT)]
user32.GetClientRect.restype = ctypes.c_int
gdi32.CreateSolidBrush.argtypes = [wintypes.DWORD]
gdi32.CreateSolidBrush.restype = c_void_p
gdi32.DeleteObject.argtypes = [c_void_p]


def _loader_candidates():
    meipass = getattr(sys, "_MEIPASS", "")
    if getattr(sys, "frozen", False) and meipass:
        yield os.path.join(meipass, "WebView2Loader.dll")
    yield os.path.join(BASE, "WebView2Loader.dll")


def loader_path():
    for p in _loader_candidates():
        if os.path.exists(p):
            return p
    return None


def runtime_version():
    """本机 WebView2 Runtime 版本号；没装返回 ""。"""
    import winreg
    guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, path in (
            (winreg.HKEY_LOCAL_MACHINE, "Software\\WOW6432Node\\Microsoft\\EdgeUpdate\\Clients\\" + guid),
            (winreg.HKEY_LOCAL_MACHINE, "Software\\Microsoft\\EdgeUpdate\\Clients\\" + guid),
            (winreg.HKEY_CURRENT_USER, "Software\\Microsoft\\EdgeUpdate\\Clients\\" + guid)):
        try:
            with winreg.OpenKey(root, path) as k:
                v, _ = winreg.QueryValueEx(k, "pv")
                if v and str(v) != "0.0.0.0":
                    return str(v)
        except OSError:
            continue
    return ""


def available():
    return bool(loader_path() and runtime_version())


_LOADER = None
_LOADER_LOCK = threading.Lock()


def _load_loader():
    global _LOADER
    with _LOADER_LOCK:
        if _LOADER is None:
            p = loader_path()
            if not p:
                raise OSError("WebView2Loader.dll 缺失")
            try:
                os.add_dll_directory(os.path.dirname(p))
            except Exception:
                pass
            _LOADER = ctypes.WinDLL(p)
        return _LOADER


class _ComHandler:
    """最小 COM 对象：IUnknown + Invoke(hr, result)。

    供环境/控制器创建完成的 CompletedHandler 使用。AddRef/Release 恒返回 1：
    对象由 Python 持有到窗口销毁，不接受 COM 侧释放，避免回调悬空。
    """

    _QI = WINFUNCTYPE(c_long, c_void_p, c_void_p, POINTER(c_void_p))
    _REF = WINFUNCTYPE(c_ulong, c_void_p)
    _INVOKE = WINFUNCTYPE(c_long, c_void_p, c_long, c_void_p)

    def __init__(self, invoke):
        self._invoke_py = invoke
        self._qi_cb = self._QI(self._query_interface)
        self._add_cb = self._REF(self._add_ref)
        self._rel_cb = self._REF(self._release)
        self._inv_cb = self._INVOKE(self._do_invoke)
        self._vtbl = (c_void_p * 4)(
            cast(self._qi_cb, c_void_p), cast(self._add_cb, c_void_p),
            cast(self._rel_cb, c_void_p), cast(self._inv_cb, c_void_p))
        self._obj = (c_void_p * 1)(ctypes.addressof(self._vtbl))

    @property
    def ptr(self):
        return ctypes.addressof(self._obj)

    def _do_invoke(self, this, hr, arg):
        try:
            self._invoke_py(hr, arg)
        except Exception:
            pass
        return 0

    def _query_interface(self, this, riid, ppv):
        if ppv:
            ppv[0] = this
        return 0

    def _add_ref(self, this):
        return 1

    def _release(self, this):
        return 1


def _call(obj, index, restype, *argtypes):
    """按 vtable 下标取 COM 方法；调用时第一个参数传 obj 本身。"""
    vtbl = cast(obj, POINTER(POINTER(c_void_p)))[0]
    return WINFUNCTYPE(restype, c_void_p, *argtypes)(vtbl[index])


class SettingsWindow:
    """独立线程承载设置窗口 + WebView2 控件。

    url: 设置页地址（带随机令牌）
    work: 目标显示器工作区 (l, t, r, b)；None 时用默认 1280x800
    on_created(hwnd) / on_error(reason) / on_closed(hwnd)：可选回调
    """

    def __init__(self, url, work=None, user_data_dir=None, icon_path=None,
                 on_created=None, on_error=None, on_closed=None):
        self.url = url
        self.work = work
        self.user_data_dir = user_data_dir
        self.icon_path = icon_path
        self.on_created = on_created
        self.on_error = on_error
        self.on_closed = on_closed
        self.hwnd = 0
        self.ready = threading.Event()
        self.failed = ""
        self._notified = False
        self._dead = threading.Event()
        self._thread = None
        self._wndproc = None
        self._timer = None
        self._keep = []
        self._env = None
        self._controller = None
        self._webview = None
        self._brush = None
        self._closing = False

    # ---------------- 外部接口（任意线程可调）

    @property
    def alive(self):
        return not self._dead.is_set()

    def start(self):
        self._thread = threading.Thread(target=self._run, name="autoplace-settings",
                                        daemon=True)
        self._thread.start()
        return self

    def show(self):
        hwnd = self.hwnd
        if hwnd:
            user32.PostMessageW(hwnd, WM_APP_ACTIVATE, 0, 0)

    def close(self):
        hwnd = self.hwnd
        if hwnd:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    # ---------------- 线程内实现

    def _run(self):
        try:
            try:
                ole32.CoInitializeEx(None, 0x2)   # COINIT_APARTMENTTHREADED
            except Exception:
                pass
            self._create_window()
            if self.hwnd:
                self._create_environment()
                self._loop()
        except Exception as e:
            self._fail("设置窗口异常：%r" % (e,))
        finally:
            self._shutdown()

    def _create_window(self):
        hinst = kernel32.GetModuleHandleW(None)
        self._wndproc = winapi.WNDPROC(self._proc)
        hicon = winapi.load_icon_file(self.icon_path, 32) if self.icon_path else None
        hicon_sm = winapi.load_icon_file(self.icon_path, 16) if self.icon_path else None
        self._brush = gdi32.CreateSolidBrush(0x00140D0B)   # 深色底，避免白闪
        wc = winapi.WNDCLASSEXW()
        wc.cbSize = sizeof(winapi.WNDCLASSEXW)
        wc.lpfnWndProc = cast(self._wndproc, c_void_p)
        wc.hInstance = hinst
        wc.hIcon = hicon or 0
        wc.hIconSm = hicon_sm or 0
        wc.hCursor = user32.LoadCursorW(None, c_void_p(IDC_ARROW))
        wc.hbrBackground = self._brush or 0
        wc.lpszClassName = WND_CLASS
        user32.RegisterClassExW(byref(wc))   # 重复注册返回 0，忽略
        l, t, r, b = self.work or (0, 0, 1280, 800)
        hwnd = user32.CreateWindowExW(0, WND_CLASS, i18n.t("AutoPlace 设置"),
                                      WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                                      l, t, r - l, b - t, None, None, hinst, None)
        if not hwnd:
            self._fail("设置窗口创建失败")
            return
        self.hwnd = int(hwnd)
        user32.ShowWindow(hwnd, winapi.SW_SHOWNORMAL)
        user32.SetForegroundWindow(hwnd)
        if self.on_created:
            try:
                self.on_created(self.hwnd)
            except Exception:
                pass
        self._timer = threading.Timer(25.0, self._timeout)
        self._timer.daemon = True
        self._timer.start()

    def _create_environment(self):
        try:
            loader = _load_loader()
        except Exception as e:
            self._fail("WebView2Loader.dll 加载失败：%r" % (e,))
            return
        if self.user_data_dir:
            try:
                os.makedirs(self.user_data_dir, exist_ok=True)
            except OSError:
                pass
        self._env_handler = _ComHandler(self._on_env)
        self._keep.append(self._env_handler)
        try:
            fn = loader.CreateCoreWebView2EnvironmentWithOptions
            fn.argtypes = [c_wchar_p, c_wchar_p, c_void_p, c_void_p]
            fn.restype = c_long
            hr = fn(None, self.user_data_dir or "", None, c_void_p(self._env_handler.ptr))
        except Exception as e:
            self._fail("WebView2 环境创建调用失败：%r" % (e,))
            return
        if hr < 0:
            self._fail("WebView2 环境创建失败 0x%08X" % (hr & 0xFFFFFFFF))

    def _on_env(self, hr, env):
        if self.failed or not env:
            if not self.failed:
                self._fail("WebView2 环境创建失败 0x%08X" % (hr & 0xFFFFFFFF))
            return
        # 回调给的接口是借用的：不 AddRef 的话 Invoke 返回后对象即被释放，
        # 浏览器进程会立刻退出、导航无效（实测踩过）。
        _call(env, 1, c_ulong)(env)
        self._env = env
        self._ctrl_handler = _ComHandler(self._on_controller)
        self._keep.append(self._ctrl_handler)
        try:
            # ICoreWebView2Environment::CreateCoreWebView2Controller (index 3)
            fn = _call(env, 3, c_long, c_void_p, c_void_p)
            hr2 = fn(env, self.hwnd, self._ctrl_handler.ptr)
            if hr2 < 0:
                self._fail("WebView2 控制器创建失败 0x%08X" % (hr2 & 0xFFFFFFFF))
        except Exception as e:
            self._fail("WebView2 控制器创建异常：%r" % (e,))

    def _on_controller(self, hr, ctrl):
        if self.failed or not ctrl:
            if not self.failed:
                self._fail("WebView2 控制器创建失败 0x%08X" % (hr & 0xFFFFFFFF))
            return
        _call(ctrl, 1, c_ulong)(ctrl)   # AddRef，同上
        self._controller = ctrl
        try:
            self._sync_bounds()
            # ICoreWebView2Controller::get_CoreWebView2 (index 25)
            wv = c_void_p()
            fn = _call(ctrl, 25, c_long, POINTER(c_void_p))
            hr2 = fn(ctrl, byref(wv))
            if hr2 < 0 or not wv:
                self._fail("WebView2 取 CoreWebView2 失败 0x%08X" % (hr2 & 0xFFFFFFFF))
                return
            self._webview = wv
            # ICoreWebView2::Navigate (index 5)
            nav = _call(wv, 5, c_long, c_wchar_p)
            nav(wv, self.url)
        except Exception as e:
            self._fail("WebView2 导航异常：%r" % (e,))
            return
        if self._timer:
            self._timer.cancel()
        self.ready.set()

    def _sync_bounds(self):
        if not self._controller:
            return
        rc = RECT()
        if user32.GetClientRect(self.hwnd, byref(rc)):
            # ICoreWebView2Controller::put_Bounds (index 6)
            _call(self._controller, 6, c_long, RECT)(self._controller, rc)

    def _loop(self):
        msg = winapi.MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

    def _proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_SIZE:
                if wparam != SIZE_MINIMIZED:
                    self._sync_bounds()
                return 0
            if msg == WM_APP_ACTIVATE:
                if user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, winapi.SW_RESTORE)
                else:
                    user32.ShowWindow(hwnd, winapi.SW_SHOWNORMAL)
                user32.SetForegroundWindow(hwnd)
                return 0
            if msg == WM_APP_FAIL:
                if self.hwnd and not self._closing:
                    self._closing = True
                    self._destroy()
                return 0
            if msg == WM_CLOSE:
                self._closing = True
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        # 64 位下 WPARAM 无符号、LPARAM 有符号，显式转换后再调 DefWindowProcW，
        # 否则 ctypes 会因为参数越界报 OverflowError
        wp = c_ulonglong(wparam & 0xFFFFFFFFFFFFFFFF)
        lp = int(lparam) & 0xFFFFFFFFFFFFFFFF
        if lp >= (1 << 63):
            lp -= 1 << 64
        return user32.DefWindowProcW(c_void_p(int(hwnd) if hwnd else 0),
                                     c_uint(msg), wp, c_longlong(lp))

    def _destroy(self):
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)

    def _timeout(self):
        if not self.ready.is_set() and not self.failed:
            self._fail("WebView2 初始化超时")

    def _fail(self, reason):
        if not self.failed:
            self.failed = reason
        try:
            if self.hwnd:
                user32.PostMessageW(self.hwnd, WM_APP_FAIL, 0, 0)
        except Exception:
            pass
        if self._timer:
            self._timer.cancel()

    def _shutdown(self):
        # 不调 ICoreWebView2Controller::Close：它会在当前 Python 调用栈里同步回调
        # handler 的 Release，ctypes 回调重入在 Python 3.13 下会直接崩溃。
        # 宿主窗口销毁后 WebView2 自行回收；这里只置空引用。
        if self._timer:
            self._timer.cancel()
        self._controller = None
        self._webview = None
        self._env = None
        try:
            ole32.CoUninitialize()
        except Exception:
            pass
        if self._brush:
            try:
                gdi32.DeleteObject(self._brush)
            except Exception:
                pass
            self._brush = None
        hwnd = self.hwnd
        self._dead.set()
        if self.failed and not self._notified:
            self._notified = True
            if self.on_error:
                try:
                    self.on_error(self.failed)
                except Exception:
                    pass
        if self.on_closed:
            try:
                self.on_closed(hwnd)
            except Exception:
                pass
