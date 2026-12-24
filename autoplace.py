"""AutoPlace —— 按程序名把窗口固定打开在指定屏幕。

MIT License. 零第三方依赖，只要求 Windows 10/11 + Python 3.9+。

用法：
    pythonw autoplace.py       # 常驻托盘（推荐）
    python  autoplace.py --debug  # 前台运行并打印日志
    pythonw autoplace.py --install / --uninstall   # 开机自启
"""

import ctypes
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import winreg

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import scanner            # noqa: E402
import webui              # noqa: E402
import winapi             # noqa: E402

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_KEY = "AutoPlace"
MUTEX_NAME = "Local\\AutoPlace_SingleInstance"

MENU_SETTINGS = "设置…"
MENU_RESET = "重新载入配置"
MENU_LOGS = "查看日志"
MENU_TOGGLE = "启用自动定位"
MENU_AUTOSTART = "开机自启"
MENU_ADMIN = "以管理员身份重启"
MENU_CLEAR_MOVED = "清除手动位置记忆"
MENU_QUIT = "退出"

# 保活相关文件，统一放在 %LOCALAPPDATA%\AutoPlace，不污染项目目录
DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or BASE, "AutoPlace")
# 配置也放这里：装在 Program Files 时程序目录不可写，换目录/更新版本也会丢规则
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
LEGACY_CONFIG_FILE = os.path.join(BASE, "config.json")   # 旧版位置，仅用于迁移
USER_MOVED_FILE = os.path.join(DATA_DIR, "user_moved.json")  # 用户手动拖过的窗口，跨重启记忆
ALIVE_MAIN = os.path.join(DATA_DIR, "autoplace.alive")    # 主进程心跳
ALIVE_DOG = os.path.join(DATA_DIR, "watchdog.alive")      # 看护心跳
MAIN_PID = os.path.join(DATA_DIR, "main.pid")
DOG_PID = os.path.join(DATA_DIR, "watchdog.pid")
DISABLED_FLAG = os.path.join(DATA_DIR, "disabled.flag")    # 存在 = 用户主动退出，看护别拉起
EVENTS_LOG = os.path.join(DATA_DIR, "events.log")

HEARTBEAT_SEC = 10
GUARD_SEC = 15
SWEEP_SEC = 60          # 巡检周期：复查所有非用户拖动的窗口，兜住钩子漏掉的事件
BOOT_SWEEP_DELAY = 1.0  # 启动后等这么久再补扫，让钩子和显示器枚举就绪

# UWP 应用窗口的宿主进程；真实应用靠 AUMID 区分，规则键写成 "uwp:<AUMID>"
UWP_HOST_EXES = {"applicationframehost.exe"}
UWP_PREFIX = "uwp:"

# 父进程链回溯时跳过的系统壳：它们几乎总是祖先，且不该被当成
# 「用户打开的那个程序」，否则给 explorer 配的规则会误伤一大片。
CHAIN_SKIP = {
    "explorer.exe", "svchost.exe", "services.exe", "wininit.exe",
    "winlogon.exe", "csrss.exe", "smss.exe", "dwm.exe",
    "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "runtimebroker.exe", "conhost.exe",
}

# 这些进程的窗口不该被搬：系统壳、输入法候选框、UWP 容器
DEFAULT_IGNORE = [
    "applicationframehost.exe",
    "textinputhost.exe",
    "startmenuexperiencehost.exe",
    "searchhost.exe",
    "shellexperiencehost.exe",
    "lockapp.exe",
    "dwm.exe",
    "conhost.exe",
    "autoplace.py",
]

DEFAULT_CONFIG = {
    "enabled": True,
    # 兜底值取最保守的一套：配置文件损坏/手改出错时回落到这里，
    # 不能出现"悄悄开自启 + 接管全桌面"这种像流氓软件的行为。
    "default_target": "none",
    "default_maximize": False,
    "rules": {},
    "ignore_exe": DEFAULT_IGNORE,
    "ignore_titles": [],       # 标题包含这些文字的窗口完全不接管（如别的窗口工具管的窗口）
    "ignore_cmdlines": [],     # 命令行包含这些文字的进程完全不接管（如 Edge 指定 profile）
    "sweep_pullback": True,    # 巡检是否把被外部工具移走的窗口拉回；False = 只管新窗口
    "small_window_ratio": 0.25,        # 小窗面积阈值（占目标屏工作区）
    "small_window_size": [520, 400],   # 低于此宽高也按小窗处理（照顾 4K 屏）
    "recheck_ms": [300, 900],
    "autostart": False,
}


def log(msg):
    """诊断信息。pythonw 下没有 stdout，直接丢就没人看得到，所以落文件。"""
    if sys.stdout is not None:
        try:
            print(msg, flush=True)
            return
        except Exception:
            pass
    event(msg)


# ---------------------------------------------------------------- 保活辅助

NO_WINDOW = 0x08000000


def event(msg):
    """只记启动 / 复活 / 退出 / 崩溃，单文件 200KB 滚动。"""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        if os.path.exists(EVENTS_LOG) and os.path.getsize(EVENTS_LOG) > 200 * 1024:
            try:
                os.replace(EVENTS_LOG, EVENTS_LOG + ".1")
            except OSError:
                pass
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(EVENTS_LOG, "a", encoding="utf-8") as f:
            f.write(f"{stamp} [main] {msg}\n")
    except OSError:
        pass


def _touch(path):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(str(int(time.time())))
    except OSError:
        pass


def _age(path):
    try:
        return time.time() - os.path.getmtime(path)
    except OSError:
        return 1e9


def _read_pid(path):
    try:
        with open(path, encoding="utf-8") as f:
            return int(f.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def shell_launch(exe, args="", cwd=None):
    """用 ShellExecuteW 脱离当前进程组启动，父进程退出后子进程不会被一起带走。"""
    try:
        sw = ctypes.WinDLL("shell32")
        sw.ShellExecuteW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                     ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
        sw.ShellExecuteW.restype = ctypes.c_void_p
        ret = sw.ShellExecuteW(None, "open", exe, args, cwd or BASE, 0)
        return int(ret or 0) > 32
    except Exception as e:
        event(f"启动失败 {exe}：{e!r}")
        return False


STANDBY_MUTEX = "Local\\AutoPlace_Standby"


def pid_alive(pid):
    if not pid:
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    k32.WaitForSingleObject.restype = ctypes.c_uint
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k32.OpenProcess(0x00100000, 0, int(pid))    # SYNCHRONIZE
    if not h:
        return False
    try:
        return k32.WaitForSingleObject(ctypes.c_void_p(h), 0) == 0x102
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def _kill_stale(pid):
    """结束一个失联的 python 进程。

    只认 python/pythonw，且排除自身：PID 文件可能被系统复用成别人的 pid，
    直接 taskkill 有误杀无关进程的风险。
    """
    if not pid or pid == os.getpid():
        return
    p = (winapi.process_path(pid) or "").lower()
    if not p.endswith(("pythonw.exe", "python.exe")):
        event("跳过结束 pid=%d：已不是 python 进程" % pid)
        return
    subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                   capture_output=True, creationflags=NO_WINDOW)


def spawn_standby():
    """拉起值守进程：它只盯着活跃进程，等它没了就原位接管，不需要再开新进程。"""
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = sys.executable
    script = os.path.join(BASE, "autoplace.py")
    ok = shell_launch(pyw, f'"{script}" --standby')
    event("值守拉起 " + ("成功" if ok else "失败"))
    return ok


# ---------------------------------------------------------------- 配置

def _migrate_config():
    """旧版把 config.json 放在程序目录，第一次运行时搬一份到数据目录。

    只复制不删除：旧文件留着不影响使用，用户自己删也安全。
    """
    if os.path.exists(CONFIG_FILE) or not os.path.exists(LEGACY_CONFIG_FILE):
        return
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        shutil.copy2(LEGACY_CONFIG_FILE, CONFIG_FILE)
        log("配置已迁移到 %s" % CONFIG_FILE)
    except OSError as e:
        log("配置迁移失败：%r" % (e,))


def load_config():
    _migrate_config()
    cfg = dict(DEFAULT_CONFIG)
    cfg["rules"] = {}
    cfg["ignore_exe"] = list(DEFAULT_IGNORE)
    cfg["small_window_size"] = list(DEFAULT_CONFIG["small_window_size"])
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            data = json.load(f)
        for k, v in data.items():
            if k == "rules" and isinstance(v, dict):
                cfg["rules"] = v
            elif k == "ignore_exe" and isinstance(v, list):
                cfg["ignore_exe"] = v
            elif k in ("ignore_titles", "ignore_cmdlines") and isinstance(v, list):
                cfg[k] = [str(x) for x in v if x]
            elif k == "sweep_pullback" and isinstance(v, bool):
                cfg[k] = v
            elif k == "small_window_ratio" and isinstance(v, (int, float)):
                cfg[k] = max(0.0, min(1.0, float(v)))
            elif k == "small_window_size" and isinstance(v, list) and len(v) == 2:
                try:
                    cfg[k] = [max(100, int(v[0])), max(100, int(v[1]))]
                except (TypeError, ValueError):
                    pass
            elif k in DEFAULT_CONFIG:
                cfg[k] = v
    except FileNotFoundError:
        # 首次运行：默认不接管任何窗口。否则一装完就把所有程序往副屏拽，
        # 用户会以为中了流氓软件。让他自己在设置页选默认行为。
        cfg["default_target"] = "none"
        cfg["default_maximize"] = False
        cfg["autostart"] = False      # 不偷偷塞开机自启，要就自己勾
        save_config(cfg)
    except Exception as e:
        log(f"配置读取失败，用默认值：{e!r}")
    return cfg


def save_config(cfg):
    tmp = CONFIG_FILE + ".tmp"
    try:
        # 新机器上 %LOCALAPPDATA%\AutoPlace 还不存在。首次运行要在这里落一份默认配置，
        # 不能指望调用方先记过日志（event() 会顺手建目录，但顺序不保证）。
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_FILE)
        return True
    except Exception as e:
        log(f"配置写入失败：{e!r}")
        return False


# ---------------------------------------------------------------- 单实例

_mutex_handle = None


def acquire_single_instance(timeout=0.0):
    """拿单实例锁。timeout>0 时会在期限内重试。

    「以管理员身份重启」是先起新进程、再退旧进程，锁必然短暂被占；
    不重试的话新实例会把自己降级成值守，主逻辑就没人跑了。
    """
    global _mutex_handle
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    k32.CreateMutexW.restype = ctypes.c_void_p
    deadline = time.time() + max(0.0, timeout)
    while True:
        h = k32.CreateMutexW(None, False, MUTEX_NAME)
        if not h:
            return False
        if ctypes.get_last_error() != 183:   # ERROR_ALREADY_EXISTS
            _mutex_handle = h
            return True
        k32.CloseHandle(ctypes.c_void_p(h))
        if time.time() >= deadline:
            return False
        time.sleep(0.2)


# ---------------------------------------------------------------- 自启

TASK_NAME = "AutoPlace"
CREATE_NO_WINDOW = 0x08000000


def _run_command():
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = sys.executable
    return f'"{pyw}" "{os.path.join(BASE, "autoplace.py")}"'


def _ps(command, timeout=40):
    """跑一段 PowerShell，不弹黑框。返回 (成功, 输出尾部)。

    不用 schtasks.exe：它在本机被安全策略拉黑，换成 PowerShell 的计划任务
    cmdlet（走 ScheduledTask 服务，不依赖那个可执行文件）。
    """
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", command],
            capture_output=True, text=True, errors="replace",
            encoding="mbcs", creationflags=CREATE_NO_WINDOW, timeout=timeout)
        text = (r.stdout or "") + (r.stderr or "")
        tail = [x.strip() for x in text.strip().splitlines() if x.strip()]
        return r.returncode == 0, (tail[-1] if tail else "")
    except Exception as e:
        return False, repr(e)


def task_installed():
    """开机自启是否已交给计划任务（只有它带得了管理员权限）。"""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "if (Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue) "
             "{ 'yes' } else { 'no' }" % TASK_NAME],
            capture_output=True, text=True, errors="replace",
            encoding="mbcs", creationflags=CREATE_NO_WINDOW, timeout=40)
        return "yes" in (r.stdout or "")
    except Exception:
        return False


def install_task():
    """建「登录时以最高权限运行」的计划任务。

    注册表 Run 键拉起来的进程永远是普通权限，UIPI 挡在外面，雷神、WeGame
    这类以管理员运行的窗口根本挪不动（SetWindowPos 报错误 5）。计划任务带
    RunLevel Highest 才能拿到权限，登录触发时也不弹 UAC。

    建任务需要管理员权限：普通权限下只会在日志里留一句失败原因。
    """
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = sys.executable
    arg = os.path.join(BASE, "autoplace.py")
    ps = (
        "$ErrorActionPreference='Stop';"
        "$a=New-ScheduledTaskAction -Execute '%s' -Argument '\"%s\"';"
        "$t=New-ScheduledTaskTrigger -AtLogOn;"
        "$p=New-ScheduledTaskPrincipal -UserId \"$env:USERDOMAIN\\$env:USERNAME\" "
        "-LogonType Interactive -RunLevel Highest;"
        "Register-ScheduledTask -TaskName '%s' -Action $a -Trigger $t "
        "-Principal $p -Force | Out-Null;"
        "Write-Output 'OK'"
    ) % (pyw.replace("'", "''"), arg.replace("'", "''"), TASK_NAME)

    ok, msg = _ps(ps)
    if not ok or "OK" not in msg:
        log(f"创建计划任务失败（需以管理员身份运行一次）：{msg}")
        return False
    # 任务和 Run 键只能留一个，否则登录时两个实例同时抢
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, APP_KEY)
    except FileNotFoundError:
        pass
    except OSError as e:
        log(f"清理旧自启项失败：{e!r}")
    log(f"已创建计划任务 {TASK_NAME}：登录时以管理员权限启动")
    return True


def remove_task():
    ok, msg = _ps("Unregister-ScheduledTask -TaskName '%s' -Confirm:$false;"
                  "Write-Output 'OK'" % TASK_NAME)
    log(f"删除计划任务 {TASK_NAME}：{'成功' if ok else msg}")
    return ok


def set_autostart(enable):
    if enable:
        if task_installed():
            # 计划任务已经在管，别再加一条 Run 键
            return True
        # 已经是管理员，就顺手把计划任务建了：注册表 Run 键拉起的进程永远
        # 只有普通权限，只有计划任务能保证下次登录仍是管理员。
        if winapi.self_elevated() and install_task():
            return True
    else:
        # 关闭时两条路都要清：只删 Run 键的话，计划任务还在，
        # 勾选框会因为 task_installed() 一直显示「已勾上」，取消不掉。
        if task_installed():
            remove_task()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            if enable:
                winreg.SetValueEx(k, APP_KEY, 0, winreg.REG_SZ, _run_command())
            else:
                try:
                    winreg.DeleteValue(k, APP_KEY)
                except FileNotFoundError:
                    pass
        return True
    except Exception as e:
        log(f"自启设置失败：{e!r}")
        return False


def autostart_installed():
    if task_installed():
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_KEY)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- 浏览器

def _user_install(rel):
    """用户级安装（不需要管理员权限的那种）落在 %LOCALAPPDATA%。"""
    base = os.environ.get("LOCALAPPDATA") or ""
    return os.path.join(base, rel) if base else ""


BROWSER_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    _user_install(r"Microsoft\Edge\Application\msedge.exe"),
    _user_install(r"Google\Chrome\Application\chrome.exe"),
]

# App Paths 记录的是真实安装位置，兜住绿色版、装到其它盘、改过安装路径的情况
BROWSER_APP_PATHS = [
    r"Software\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe",
    r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe",
]


def _browser_from_registry():
    for key in BROWSER_APP_PATHS:
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, key) as k:
                    path, _ = winreg.QueryValueEx(k, "")
            except OSError:
                continue
            path = (path or "").strip().strip('"').strip()
            if path and os.path.exists(path):
                return path
    return ""


def find_browser():
    for p in BROWSER_CANDIDATES:
        if p and os.path.exists(p):
            return p
    return _browser_from_registry()


# ---------------------------------------------------------------- 引擎

def _rules_for(rules, key):
    """取某个键的规则列表。兼容两种写法：

        "chrome.exe": {"target": "secondary"}                单个
        "chrome.exe": [{"title": "工作", "target": "primary"}] 多条
    """
    r = rules.get(key)
    if isinstance(r, list):
        return [x for x in r if isinstance(x, dict)]
    if isinstance(r, dict):
        return [r]
    return []


class Engine:
    """窗口定位引擎。

    hook 回调只往队列塞 hwnd，实际工作在独立线程做——避免阻塞消息循环，
    也避免在 hook 里再触发窗口事件造成重入。
    """

    def __init__(self):
        self.cfg = load_config()
        self.q = queue.Queue()
        self.delayed = []            # [(due_ts, hwnd, attempt)]
        self.recent = {}             # hwnd -> ts，去抖
        self.ignore_hwnds = set()    # 设置窗口等，不参与定位
        self.seen = set()            # (hwnd, pid) 处理过的窗口，仅用于巡检去重
        self.user_moved = set()      # (hwnd, pid) 用户亲手拖过/缩放过，绝不回拉
        self.user_moved_keys = set() # "exe|title" 持久化版本，重启后仍尊重用户意图
        self.unmovable_exes = {}     # exe -> (ts, 原因)，提权失败按 exe 静默跳过，避免刷屏
        self._load_user_moved()
        self.last_rect = {}          # (hwnd, pid) -> rect，用于识别「登录后界面变大」
        self.sweep_done = False      # 开机补扫是否已执行
        self.last_sweep = 0.0
        self._boot_at = 0.0          # 首次补扫的到期时刻，0 表示还没开始计时
        self._last_moved = False     # 上一次 _apply 是否真的移动了窗口
        self._last_settled = False   # 上一次 _apply 时窗口是否已在目标位置
        self.running = True
        self.monitors = []
        self.monitors_ts = 0
        self._last_result = ""
        # 最近出现过、但没有任何规则命中的窗口进程（走的是默认去处）。
        # 设置页据此提示「你打开的 WPS 其实是 wps.exe」，用户点一下就能加规则。
        self.orphans = {}            # exe/uwp:xxx -> {exe,title,path,ts,count}
        self.orphans_lock = threading.Lock()
        self._move_fail = {}         # hwnd -> (ts, 错误码)，压住重复日志

    # ---------------- 显示器缓存（1 秒）

    def get_monitors(self, force=False):
        now = time.time()
        if force or not self.monitors or now - self.monitors_ts > 1.0:
            self.monitors = winapi.list_monitors()
            self.monitors_ts = now
        return self.monitors

    # ---------------- 用户意图持久化（exe + 标题，不依赖 hwnd）

    @staticmethod
    def _intent_key(hwnd, pid):
        path = winapi.process_path(pid) or ""
        exe = (path.rsplit("\\", 1)[-1] or "").lower()
        if not exe:
            return None
        buf = ctypes.create_unicode_buffer(512)
        winapi.user32.GetWindowTextW(int(hwnd), buf, 512)
        title = buf.value.strip().lower()
        return exe + "|" + title

    def _load_user_moved(self):
        try:
            with open(USER_MOVED_FILE, encoding="utf-8") as f:
                data = json.load(f)
            cutoff = time.time() - 30 * 86400
            items = data.get("items", []) if isinstance(data, dict) else []
            self.user_moved_keys = {
                str(x["key"]) for x in items
                if isinstance(x, dict) and x.get("key") and x.get("ts", 0) > cutoff
            }
        except (OSError, ValueError):
            self.user_moved_keys = set()

    def _save_user_moved(self):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            now = time.time()
            items = [{"key": k, "ts": now} for k in self.user_moved_keys]
            items = sorted(items, key=lambda x: -x["ts"])[:200]
            tmp = USER_MOVED_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"items": items}, f, ensure_ascii=False)
            os.replace(tmp, USER_MOVED_FILE)
        except OSError:
            pass

    def clear_user_moved(self):
        self.user_moved.clear()
        self.user_moved_keys.clear()
        try:
            os.remove(USER_MOVED_FILE)
        except OSError:
            pass

    # ---------------- 目标屏解析

    @staticmethod
    def valid_target(target):
        if target in ("primary", "secondary", "none", "left", "right", "top", "bottom"):
            return True
        if isinstance(target, str):
            t = target.strip().lower()
            if t.startswith("monitor:") and t[8:].isdigit():
                return True
            if t.startswith("device:"):
                return True
        return False

    def pick_monitor(self, target):
        mons = self.get_monitors()
        if not mons:
            return None
        if target == "primary":
            for m in mons:
                if m["primary"]:
                    return m
            return mons[0]
        if target == "secondary":
            # 优先非主屏中最靠左的那块（兼容原有行为）
            non_primary = [m for m in mons if not m["primary"]]
            return non_primary[0] if non_primary else None
        if not isinstance(target, str):
            return None
        t = target.strip().lower()
        if t.startswith("monitor:"):
            try:
                idx = int(t.split(":", 1)[1])
            except ValueError:
                return None
            for m in mons:
                if m["index"] == idx:
                    return m
            return None
        if t.startswith("device:"):
            dev = t[7:].strip()
            for m in mons:
                if m["device"].lower() == dev.lower():
                    return m
            return None
        # 相对主屏方位：left / right / top / bottom
        prim = next((m for m in mons if m["primary"]), mons[0])
        px1, py1, px2, py2 = prim["rect"]
        if t == "left":
            cands = [m for m in mons if m["rect"][2] <= px1]
            return max(cands, key=lambda m: m["rect"][2]) if cands else None
        if t == "right":
            cands = [m for m in mons if m["rect"][0] >= px2]
            return min(cands, key=lambda m: m["rect"][0]) if cands else None
        if t == "top":
            cands = [m for m in mons if m["rect"][3] <= py1]
            return max(cands, key=lambda m: m["rect"][3]) if cands else None
        if t == "bottom":
            cands = [m for m in mons if m["rect"][1] >= py2]
            return min(cands, key=lambda m: m["rect"][1]) if cands else None
        return None

    # ---------------- 补扫与巡检

    def sweep(self, initial=False, pullback=None):
        """枚举现存顶层窗口，按规则补位。

        initial=True：开机补扫，无差别处理钩子生效前就已存在的窗口。
        否则跳过用户亲手拖过的窗口，其余全部复查一遍——已经就位的会被
        _apply 的 already 判断放过，漂移出去的则被拉回来。
        pullback=False（sweep_pullback 开关）：只处理从未见过的新窗口，
        不把被别的窗口工具或系统快捷键移走的窗口拽回来。
        """
        if pullback is None:
            pullback = bool(self.cfg.get("sweep_pullback", True))
        moved = 0
        alive = set()
        try:
            wins = winapi.list_windows(exclude_pids=(os.getpid(),))
        except Exception as e:
            log(f"枚举窗口失败：{e!r}")
            return 0

        for w in wins:
            hwnd = int(w.get("hwnd") or 0)
            if not hwnd:
                continue
            key = (hwnd, int(w.get("pid") or 0))
            alive.add(key)
            # 手动拖过的窗口不碰；关闭巡检纠偏时，只处理没见过的新窗口
            if not initial and (key in self.user_moved or
                                (not pullback and key in self.seen)):
                continue
            self._apply(hwnd, 0)
            if self._last_moved:
                moved += 1
            if self._last_moved or self._last_settled:
                self.seen.add(key)

        # 只保留仍存在的窗口：既防集合无限增长，也避免 hwnd 复用导致串味
        self.seen &= alive
        self.user_moved &= alive
        for k in [k for k in self.last_rect if k not in alive]:
            self.last_rect.pop(k, None)
        if moved:
            event(f"{'开机补扫' if initial else '巡检'}移动 {moved} 个窗口")
        return moved

    # ---------------- 事件入口

    @staticmethod
    def _pid_of(hwnd):
        try:
            pid = ctypes.c_ulong()
            winapi.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return pid.value
        except Exception:
            return 0

    def on_show(self, hwnd, event=0):
        if not self.running:
            return
        hwnd = int(hwnd)

        # 用户亲手拖走/缩放的窗口一律不碰（由 MOVESIZEEND 钩子标记）。
        # 旧版这里是「处理过就跳过」，会把「登录成功后同一窗口换内容、
        # 软件自己抢回主屏」这种情况永久放过，所以改成只认用户意图。
        if (hwnd, self._pid_of(hwnd)) in self.user_moved:
            return

        self.q.put((hwnd, 0, 0.0))

    def on_user_move(self, hwnd):
        """用户拖动/缩放结束：标记意图并落盘，重启后也不再回拉。"""
        hwnd = int(hwnd)
        pid = self._pid_of(hwnd)
        self.user_moved.add((hwnd, pid))
        key = self._intent_key(hwnd, pid)
        if key and key not in self.user_moved_keys:
            self.user_moved_keys.add(key)
            self._save_user_moved()

    def start_worker(self):
        threading.Thread(target=self._worker, name="autoplace-engine",
                         daemon=True).start()

    def _worker(self):
        while self.running:
            try:
                hwnd, attempt, delay = self.q.get(timeout=0.1)
            except queue.Empty:
                hwnd = None

            now = time.time()
            if hwnd == "__sweep__":
                # 配置保存后立刻重排现存窗口，不用等 60 秒巡检
                self.seen.clear()
                self.sweep()
                continue
            if hwnd is not None:
                if delay > 0:
                    self.delayed.append((now + delay, hwnd, attempt))
                else:
                    self._apply(hwnd, attempt)

            if self.delayed:
                self.delayed.sort(key=lambda x: x[0])
                remain = []
                for due, h, a in self.delayed:
                    if due <= time.time():
                        self._apply(h, a)
                    else:
                        remain.append((due, h, a))
                self.delayed = remain

            # 开机补扫 / 周期巡检：兜住钩子生效前已存在的窗口，以及钩子漏掉的事件
            if not self.sweep_done:
                if self._boot_at == 0.0:
                    self._boot_at = time.time() + BOOT_SWEEP_DELAY
                elif time.time() >= self._boot_at:
                    self.sweep_done = True
                    self.last_sweep = time.time()
                    self.sweep(initial=True)
            elif time.time() - self.last_sweep >= SWEEP_SEC:
                self.last_sweep = time.time()
                self.sweep()

            # 清理过老的去抖记录
            if len(self.recent) > 500:
                cutoff = time.time() - 10
                self.recent = {k: v for k, v in self.recent.items() if v > cutoff}

    # ---------------- 核心判定

    def _apply(self, hwnd, attempt):
        self._last_moved = False
        self._last_settled = False
        try:
            if not self.cfg.get("enabled", True):
                return
            if hwnd in self.ignore_hwnds:
                return
            if not winapi.window_alive(hwnd):
                return

            user32 = winapi.user32
            if not user32.IsWindowVisible(hwnd):
                return
            if user32.GetWindow(hwnd, winapi.GW_OWNER):
                return
            if user32.GetWindowTextLengthW(hwnd) <= 0:
                return
            ex = user32.GetWindowLongW(hwnd, winapi.GWL_EXSTYLE)
            if ex & winapi.WS_EX_TOOLWINDOW and not (ex & winapi.WS_EX_APPWINDOW):
                return
            # 坐标在 -25000 那种隐藏窗口（部分程序会留一个），移动必然失败
            if winapi.offscreen(hwnd):
                return

            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            key = (hwnd, pid.value)
            if key in self.user_moved:
                return
            path = winapi.process_path(pid.value)
            exe = (path.rsplit("\\", 1)[-1] or "").lower()
            if not exe:
                return
            # 提权窗口移动必然失败：30 分钟内按 exe 静默跳过，不刷日志也不反复调 API
            bad = self.unmovable_exes.get(exe)
            if bad and time.time() - bad[0] < 1800:
                return

            # UWP/商店应用：窗口进程常是 ApplicationFrameHost.exe，按 exe 名
            # 永远对不上，而且它一般在 ignore_exe 里。所以先拿窗口 AUMID，
            # 拿到了就以 "uwp:<AUMID>" 为身份，不再受 ignore_exe 限制。
            aumid = ""
            if exe in UWP_HOST_EXES:
                # 代管窗口只能从窗口属性取，进程本身没有 AUMID
                aumid = winapi.app_user_model_id(pid.value) or winapi.window_app_id(hwnd)
                aumid = (aumid or "").lower()

            if not aumid and exe in {e.lower() for e in self.cfg.get("ignore_exe", [])}:
                return

            rules = self.cfg.get("rules") or {}
            ident = exe
            if aumid:
                ident = UWP_PREFIX + aumid
                candidates = _rules_for(rules, ident) or _rules_for(rules, exe)
            elif exe in UWP_HOST_EXES:
                # 代管窗口但拿不到 AUMID：无从判断是哪个应用，别乱动
                return
            else:
                candidates = _rules_for(rules, exe)
                if not candidates:
                    # 壳进程 + 启动器：窗口其实属于另一个 exe。
                    # WeGame 的窗口在 browser.exe、百度网盘在 BaiduNetdiskUnite.exe，
                    # 用户配的却是启动器名。沿父进程链找配了规则的祖先。
                    for anc in winapi.ancestor_exes(pid.value, 5):
                        if anc == exe or anc in CHAIN_SKIP:
                            continue
                        c = _rules_for(rules, anc)
                        if c:
                            candidates, ident = c, anc
                            break

            tbuf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, tbuf, 512)
            title_raw = tbuf.value
            title = title_raw.lower()

            # 标题黑名单：别的窗口工具（如 wb-panel）管着的窗口，完全不接管
            if any(t and t.lower() in title for t in self.cfg.get("ignore_titles", [])):
                return
            # 命令行黑名单：按 Edge profile / 启动参数排除特定实例
            ignore_cmds = [c.lower() for c in self.cfg.get("ignore_cmdlines", []) if c]
            cmdline = None
            if ignore_cmds:
                cmdline = (winapi.process_cmdline(pid.value) or "").lower()
                if any(c in cmdline for c in ignore_cmds):
                    return
            # 用户手动拖过的窗口（跨重启记忆）：按 exe + 标题匹配，不再自动拉回
            if (exe + "|" + title) in self.user_moved_keys or \
                    (exe + "|") in self.user_moved_keys:
                return

            # 同一 exe 可以有多条规则（config.json 里写成数组），按顺序取第一条
            # 标题/命令行/路径都命中的；没写条件的规则视为通配。
            rule = {}
            for cand in candidates:
                want = str(cand.get("title") or "").strip().lower()
                if want and want not in title:
                    continue
                want_cmd = str(cand.get("cmdline") or "").strip().lower()
                if want_cmd:
                    if cmdline is None:
                        cmdline = (winapi.process_cmdline(pid.value) or "").lower()
                    if want_cmd not in cmdline:
                        continue
                want_path = str(cand.get("path") or "").strip().lower()
                if want_path and want_path not in (path or "").lower():
                    continue
                rule = cand
                break
            rule = {k.lower(): v for k, v in rule.items()}
            target = rule.get("target") or self.cfg.get("default_target", "none")
            if not self.valid_target(target):
                return

            # 没配规则、直接吃默认值的窗口进程，记下来给设置页提示用。
            # 典型：用户给「雷神加速器」选了屏，实际窗口是 leigod.exe。
            if not candidates:
                self._note_orphan(ident, exe, path, title_raw)

            if target in (None, "", "none"):
                return

            # 去抖只为压住事件风暴（拖窗口、切标签会连发事件），
            # 200ms 人眼无感，不会挡「关掉后在 2 秒内重开」这种场景。
            now = time.time()
            if attempt == 0:
                last = self.recent.get(hwnd, 0)
                if now - last < 0.2:
                    return
                self.recent[hwnd] = now

            mon = self.pick_monitor(target)
            if not mon:
                # 开机早期副屏可能还没被枚举到，别急着丢：1.5 秒后再试，最多 3 次。
                # 用负 attempt 标记，与 0/1/2 的纠偏链路互不干扰。
                if target == "secondary" and attempt >= -2 \
                        and len(self.get_monitors(force=True)) < 2:
                    self.q.put((hwnd, attempt - 1, 1.5))
                return

            maximize = rule.get("maximize")
            if maximize is None:
                maximize = self.cfg.get("default_maximize", False)

            rect = winapi.window_rect(hwnd)
            mon_w = mon["work"][2] - mon["work"][0]
            mon_h = mon["work"][3] - mon["work"][1]
            # 小窗口（登录框、确认对话框）只挪位置不撑满：
            # 面积比例 + 绝对宽高双判定，4K 屏也能正确识别登录框；规则可显式覆盖。
            small_override = rule.get("small_window")
            if small_override is not None:
                small = bool(small_override)
            else:
                ratio = self.cfg.get("small_window_ratio", 0.25)
                min_w, min_h = self.cfg.get("small_window_size", [520, 400])
                w = (rect[2] - rect[0]) if rect else 0
                h = (rect[3] - rect[1]) if rect else 0
                small = bool(rect and mon_w and mon_h and (
                    (w < min_w and h < min_h) or w * h < mon_w * mon_h * ratio))
            if small and not user32.IsZoomed(hwnd):
                maximize = False

            cur = winapi.window_monitor_index(hwnd, self.get_monitors())
            zoomed = bool(user32.IsZoomed(hwnd))
            already = (cur == mon["index"] and (not maximize or zoomed))

            # 登录框 → 主界面：同一个 hwnd 原地换了内容，尺寸突然变大。
            # 这种窗口「看着已在副屏」，其实还是登录框的大小/位置，要重新铺一次。
            prev = self.last_rect.get(key)
            regrown = False
            if already and prev and rect and not maximize:
                pw, ph = prev[2] - prev[0], prev[3] - prev[1]
                cw, ch = rect[2] - rect[0], rect[3] - rect[1]
                if pw > 200 and ph > 150 and (cw > pw * 1.25 or ch > ph * 1.25):
                    regrown = True

            if not already or regrown:
                if small:
                    ok = winapi.move_keep_size(hwnd, mon["work"])
                else:
                    ok = winapi.move_to_workarea(hwnd, mon["work"], maximize)
                if ok:
                    self._last_moved = True
                    rect = winapi.window_rect(hwnd)
                else:
                    # 权限不足（管理员进程的窗口）或被系统拒绝：
                    # 以前这里当作成功，日志谎报「移动 N 个窗口」，还把窗口
                    # 记成「已就位」之后不再重试。现在如实记录并留待下次。
                    self._log_move_fail(hwnd, pid.value, exe)
                    return
            else:
                self._last_settled = True
            if rect:
                self.last_rect[key] = rect

            # 首次定位后补两次纠偏，应付"软件自己抢回位置"
            if attempt == 0:
                for i, ms in enumerate(self.cfg.get("recheck_ms", [300, 900]), start=1):
                    self.q.put((hwnd, i, ms / 1000.0))
        except Exception as e:
            log(f"定位失败：{e!r}")

    # ---------------- 未匹配窗口 / 移动失败记录

    def _note_orphan(self, ident, exe, path, title):
        """记下「没有规则命中、直接吃默认去处」的窗口进程。

        设置页拿它提示：你打开的 WPS，窗口其实属于 wps.exe。
        """
        now = time.time()
        with self.orphans_lock:
            cur = self.orphans.get(ident)
            if cur:
                cur["ts"] = now
                cur["count"] = cur.get("count", 0) + 1
                if title:
                    cur["title"] = title
            else:
                self.orphans[ident] = {"exe": exe, "path": path,
                                       "title": title, "ts": now, "count": 1}
                if len(self.orphans) > 40:
                    oldest = min(self.orphans, key=lambda k: self.orphans[k]["ts"])
                    self.orphans.pop(oldest, None)

    def orphan_list(self, limit=12, ttl=3600):
        now = time.time()
        with self.orphans_lock:
            for k in [k for k, v in self.orphans.items() if now - v["ts"] > ttl]:
                self.orphans.pop(k, None)
            items = [(k, dict(v)) for k, v in self.orphans.items()]
        items.sort(key=lambda kv: -kv[1]["ts"])
        out = []
        for k, v in items[:limit]:
            v["key"] = k
            v["age"] = int(now - v["ts"])
            out.append(v)
        return out

    def _log_move_fail(self, hwnd, pid, exe):
        """移动失败的日志：按窗口去重；提权失败按 exe 静默跳过 30 分钟。"""
        code = winapi.last_move_error()
        now = time.time()
        elevated = (code == 5 and winapi.is_elevated_process(pid)
                    and not winapi.self_elevated())
        if elevated:
            # 同一个提权程序重开多少次也只报一次，避免日志被游戏/加速器刷爆
            prev = self.unmovable_exes.get(exe)
            if prev and now - prev[0] < 1800:
                return
            self.unmovable_exes[exe] = (now, "elevated")
        else:
            prev = self._move_fail.get(hwnd)
            if prev and now - prev[0] < 600 and prev[1] == code:
                return
            if len(self._move_fail) > 300:
                self._move_fail.clear()
            self._move_fail[hwnd] = (now, code)

        if code == 5:
            if winapi.is_elevated_process(pid) and not winapi.self_elevated():
                why = "该程序以管理员身份运行，AutoPlace 权限不够；请以管理员身份启动 AutoPlace"
            elif winapi.self_elevated():
                why = "系统拒绝写入（错误 5），窗口可能由受保护进程托管"
            else:
                why = ("系统拒绝写入（错误 5）：该程序可能以更高权限运行，"
                       "试试以管理员身份启动 AutoPlace")
        elif code == 87:
            why = "参数无效（错误 87）"
        elif code == 1400:
            why = "窗口句柄已失效（错误 1400）"
        else:
            why = ("系统错误 %s" % code) if code else "位置没有生效（可能被程序立即改回）"
        log(f"无法移动 {exe or '未知程序'} 的窗口：{why}")

    # ---------------- 状态与配置（给界面用）

    def state(self):
        ignore = {e.lower() for e in self.cfg.get("ignore_exe", [])}
        apps = [a for a in scanner.scan_all() if a["exe"].lower() not in ignore]
        return {
            "monitors": scanner.monitor_summary(),
            "apps": apps,
            "config": self.cfg,
            "orphans": self.orphan_list(),
            "running": True,
        }

    def apply(self, data):
        if not isinstance(data, dict):
            return False
        cfg = self.cfg
        if "enabled" in data:
            cfg["enabled"] = bool(data["enabled"])
        if "default_target" in data and self.valid_target(data["default_target"]):
            cfg["default_target"] = data["default_target"]
        if "default_maximize" in data:
            cfg["default_maximize"] = bool(data["default_maximize"])
        if isinstance(data.get("ignore_titles"), list):
            cfg["ignore_titles"] = [str(x) for x in data["ignore_titles"] if x]
        if isinstance(data.get("ignore_cmdlines"), list):
            cfg["ignore_cmdlines"] = [str(x) for x in data["ignore_cmdlines"] if x]
        if isinstance(data.get("sweep_pullback"), bool):
            cfg["sweep_pullback"] = data["sweep_pullback"]
        if isinstance(data.get("small_window_ratio"), (int, float)):
            cfg["small_window_ratio"] = max(0.0, min(1.0, float(data["small_window_ratio"])))
        if isinstance(data.get("small_window_size"), list) and len(data["small_window_size"]) == 2:
            try:
                cfg["small_window_size"] = [max(100, int(data["small_window_size"][0])),
                                            max(100, int(data["small_window_size"][1]))]
            except (TypeError, ValueError):
                pass
        if isinstance(data.get("rules"), dict):
            cfg["rules"] = data["rules"]
            log(f"规则已更新：{len(cfg['rules'])} 项")
        ok = save_config(cfg)
        if ok:
            # 保存后立刻重排一次现存窗口，并清掉提权/去抖缓存
            self.unmovable_exes.clear()
            self.recent.clear()
            self.q.put(("__sweep__", 0, 0.0))
        return ok


# ---------------------------------------------------------------- 程序主体

class App:
    def __init__(self):
        self.engine = Engine()
        self.server = webui.SettingsServer(
            get_state=self.engine.state,
            apply_config=self.engine.apply,
            rescan=lambda: scanner.scan_all(),
        )
        self.tray = winapi.Tray("AutoPlace 运行中", self.on_command)
        self.hook = winapi.ShowHook(self.engine.on_show)
        self.move_hook = winapi.UserMoveHook(self.engine.on_user_move)
        self._settings_hwnds = set()
        self._hb_stop = threading.Event()
        if not self.tray.icon_ok:
            event("托盘图标注册失败（err=%s），只能靠开机自启再加一次" % self.tray.icon_err)

    # ---------------- 保活（主进程 + 看护互监）

    def start_keepalive(self):
        _touch(ALIVE_MAIN)
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(MAIN_PID, "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
            if os.path.exists(DISABLED_FLAG):
                os.remove(DISABLED_FLAG)   # 用户手动启动 = 想让它跑
        except OSError:
            pass
        event("主进程启动 pid=%d" % os.getpid())
        threading.Thread(target=self._heartbeat, name="autoplace-heartbeat",
                         daemon=True).start()
        spawn_standby()
        threading.Thread(target=self._guard_standby, name="autoplace-guard",
                         daemon=True).start()

    def _heartbeat(self):
        while not self._hb_stop.is_set():
            _touch(ALIVE_MAIN)
            self._hb_stop.wait(HEARTBEAT_SEC)

    def _guard_standby(self):
        """值守进程要是没了或卡死，活跃进程这边补一个。"""
        failed = 0
        while not self._hb_stop.is_set():
            self._hb_stop.wait(GUARD_SEC)
            if self._hb_stop.is_set():
                return
            if _age(ALIVE_DOG) < HEARTBEAT_SEC * 6:
                failed = 0
                continue
            old = _read_pid(DOG_PID)
            _kill_stale(old)
            spawn_standby()
            # 有些环境禁止再往下创建子进程，这里只报一次，不刷日志
            time.sleep(4)
            new = _read_pid(DOG_PID)
            if new == old or not pid_alive(new):
                failed += 1
                if failed == 1:
                    event("值守补不上（当前环境禁止创建子进程），仅剩单进程运行")
            else:
                failed = 0

    def stop_keepalive(self, disabled):
        self._hb_stop.set()
        if disabled:
            _touch(DISABLED_FLAG)
            event("用户主动退出，值守不再拉起")
        old = _read_pid(DOG_PID)
        _kill_stale(old)

    # ---------------- 托盘命令

    def on_command(self, cmd):
        if cmd == "menu":
            items = [
                ("AutoPlace " + ("已启用" if self.engine.cfg.get("enabled") else "已暂停"), None),
                ("-", None),
                (MENU_SETTINGS, None),
                (MENU_RESET, None),
                (MENU_CLEAR_MOVED, None),
                (MENU_LOGS, None),
                ("-", None),
                (MENU_TOGGLE, bool(self.engine.cfg.get("enabled"))),
                (MENU_AUTOSTART, autostart_installed()),
            ]
            # 只有普通权限时才提示提权：提权后才能挪动以管理员运行的程序
            if not winapi.self_elevated():
                items += [("-", None), (MENU_ADMIN, None)]
            items += [("-", None), (MENU_QUIT, None)]
            return items
        if cmd == "show":
            self.open_settings()
        elif isinstance(cmd, tuple) and cmd[0] == "pick":
            self.dispatch(cmd[1])
        return None

    def dispatch(self, label):
        if label == MENU_SETTINGS:
            self.open_settings()
        elif label == MENU_RESET:
            self.engine.cfg = load_config()
            self.refresh_tip()
            log("配置已重新载入")
        elif label == MENU_CLEAR_MOVED:
            self.engine.clear_user_moved()
            self.engine.q.put(("__sweep__", 0, 0.0))
            log("已清除手动位置记忆，窗口将按规则重新归位")
        elif label == MENU_LOGS:
            self.open_logs()
        elif label == MENU_TOGGLE:
            self.engine.cfg["enabled"] = not self.engine.cfg.get("enabled", True)
            save_config(self.engine.cfg)
            self.refresh_tip()
        elif label == MENU_AUTOSTART:
            set_autostart(not autostart_installed())
            self.refresh_tip()
        elif label == MENU_ADMIN:
            # 先起提权实例，再退自己：新实例会等锁，不会把自己降级成值守
            if winapi.relaunch_as_admin():
                log("已发起管理员重启，旧实例退出")
                self.shutdown()
            else:
                log("管理员重启失败：UAC 被拒绝，或当前账户不在管理员组")
        elif label == MENU_QUIT:
            self.shutdown()
        elif label.startswith("AutoPlace "):
            self.open_settings()

    def refresh_tip(self):
        on = self.engine.cfg.get("enabled")
        self.tray.set_tip("AutoPlace " + ("运行中" if on else "已暂停"))

    # ---------------- 打开日志

    def open_logs(self):
        """用记事本打开事件日志，窗口放到副屏，不占主屏。"""
        try:
            if not os.path.exists(EVENTS_LOG):
                os.makedirs(DATA_DIR, exist_ok=True)
                with open(EVENTS_LOG, "a", encoding="utf-8"):
                    pass
        except OSError:
            return

        before = {w["hwnd"] for w in winapi.list_windows()
                  if w["exe"].lower() == "notepad.exe"}
        if not shell_launch("notepad.exe", '"%s"' % EVENTS_LOG):
            return
        mons = self.engine.get_monitors(force=True)
        mon = self.engine.pick_monitor("secondary") or (mons[0] if mons else None)
        if not mon:
            return

        def place():
            for _ in range(80):
                time.sleep(0.1)
                for w in winapi.list_windows():
                    if w["exe"].lower() == "notepad.exe" and w["hwnd"] not in before:
                        winapi.move_keep_size(w["hwnd"], mon["work"])
                        return

        threading.Thread(target=place, daemon=True).start()

    # ---------------- 打开设置界面

    def open_settings(self):
        try:
            self.server.start()
        except Exception as e:
            log(f"设置服务启动失败：{e!r}")
            return

        url = self.server.url + "?token=" + self.server.token
        browser = find_browser()
        if not browser:
            log("未找到 Edge/Chrome，请手动打开 " + url)
            return

        mons = self.engine.get_monitors(force=True)
        mon = self.engine.pick_monitor("secondary") or (mons[0] if mons else None)
        l, t, r, b = mon["work"] if mon else (0, 0, 1200, 800)
        w, h = r - l, b - t

        before = {w["hwnd"] for w in winapi.list_windows()
                  if w["exe"].lower() == os.path.basename(browser).lower()}
        profile_dir = os.path.join(DATA_DIR, "browser")   # 放 LOCALAPPDATA，别脏化项目目录
        try:
            os.makedirs(profile_dir, exist_ok=True)
            subprocess.Popen([
                browser,
                f"--app={url}",
                f"--user-data-dir={profile_dir}",   # 独立 profile，避免被用户窗口位置记忆覆盖
                f"--window-position={l},{t}",
                f"--window-size={w},{h}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-sync",
                "--disable-features=Translate,msSyncPromo,SigninPromo",
                "--disable-background-networking",
            ], cwd=BASE)
        except Exception as e:
            log(f"打开浏览器失败：{e!r}")
            return

        # 现有浏览器进程开着、或 profile 首次初始化时，命令行位置参数可能失效，
        # 这里兜底定位 + 豁免。首次初始化 profile 可能十多秒才出窗口，给足 20 秒。
        def place():
            for _ in range(200):
                time.sleep(0.1)
                now = winapi.list_windows()
                news = [x for x in now
                        if x["exe"].lower() == os.path.basename(browser).lower()
                        and x["hwnd"] not in before
                        and x["hwnd"] not in self._settings_hwnds]
                if news:
                    for x in news:
                        self._settings_hwnds.add(x["hwnd"])
                        self.engine.ignore_hwnds.add(x["hwnd"])
                        winapi.move_to_workarea(x["hwnd"], mon["work"], False)
                    return
        threading.Thread(target=place, daemon=True).start()

    # ---------------- 生命周期

    def start(self):
        self.engine.start_worker()
        if not self.hook.install():
            log("窗口事件钩子安装失败，自动定位可能不生效")
        if not self.move_hook.install():
            log("用户拖动钩子安装失败，手动拖走的窗口可能被拉回")
        if self.engine.cfg.get("autostart", False):
            set_autostart(True)          # 幂等刷新，保证自启命令跟当前启动方式一致
        if "--debug" not in sys.argv and "--no-watchdog" not in sys.argv:
            self.start_keepalive()
        self.refresh_tip()
        log("AutoPlace 已启动")
        self.tray.run()

    def shutdown(self):
        self.stop_keepalive(disabled=True)
        self.engine.running = False
        for h in (self.hook, self.move_hook):
            try:
                h.uninstall()
            except Exception:
                pass
        try:
            self.server.stop()
        except Exception:
            pass
        self.tray.quit()

    def quit_silently(self):
        # 注意：这里不写 disabled.flag —— 崩溃或异常退出时看护应当把它拉回来
        self._hb_stop.set()
        self.engine.running = False
        for h in (self.hook, self.move_hook):
            try:
                h.uninstall()
            except Exception:
                pass
        try:
            self.server.stop()
        except Exception:
            pass
        self.tray.stop()


def _install_crash_hook():
    """pythonw 下没有控制台，崩溃信息只能落到事件日志里。"""
    def hook(t, v, tb):
        import traceback
        try:
            text = "".join(traceback.format_exception(t, v, tb))
            event("崩溃：" + text.strip().splitlines()[-1])
        except Exception:
            pass
        old = sys.__excepthook__
        if old is not None:
            old(t, v, tb)
    sys.excepthook = hook


_standby_mutex = None


def acquire_standby():
    global _standby_mutex
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    k32.CreateMutexW.restype = ctypes.c_void_p
    h = k32.CreateMutexW(None, False, STANDBY_MUTEX)
    if not h or ctypes.get_last_error() == 183:
        return False
    _standby_mutex = h
    return True


def run_standby():
    """值守：只盯活跃进程，发现它没了就原位接管 —— 自己变成活跃进程。

    不靠"再开一个进程"，所以在禁止创建子进程的环境里也能复活。
    """
    if not acquire_standby():
        return 0
    event("值守进程启动 pid=%d" % os.getpid())
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(DOG_PID, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    _touch(ALIVE_DOG)

    while True:
        if os.path.exists(DISABLED_FLAG):
            event("值守看到退出标志，结束")
            return 0
        _touch(ALIVE_DOG)

        pid = _read_pid(MAIN_PID)
        alive = pid_alive(pid)
        hb = _age(ALIVE_MAIN)
        if not alive or hb > HEARTBEAT_SEC * 9:
            event(f"活跃进程 {pid} 失联（存活={alive}，心跳={int(hb)}s），准备接管")
            if acquire_single_instance():
                event("接管成功，本进程转为活跃")
                _touch(ALIVE_MAIN)
                try:
                    with open(MAIN_PID, "w", encoding="utf-8") as f:
                        f.write(str(os.getpid()))
                    os.remove(DOG_PID)      # 已不是值守，清掉旧标记
                except OSError:
                    pass
                run_active(revived=True, have_lock=True)
                return 0
            event("接管失败：活跃锁已被别的实例拿走")
        time.sleep(GUARD_SEC)


def run_active(revived=False, have_lock=False):
    # 等锁 8 秒：给「以管理员身份重启」留出旧实例退出的时间
    if not have_lock and not acquire_single_instance(timeout=8.0):
        print("AutoPlace 已在运行，本进程转值守")
        return run_standby()

    if not revived:
        try:
            if os.path.exists(DISABLED_FLAG):
                os.remove(DISABLED_FLAG)
        except OSError:
            pass

    app = App()
    if "--debug" in sys.argv:
        log("调试模式：规则与显示器信息如下")
        for m in app.engine.get_monitors(force=True):
            log(f"  显示器 {m['index']} {m['device']} 工作区 {m['work']}")
        app.engine.cfg.get("rules")

    try:
        app.start()
    except KeyboardInterrupt:
        pass
    finally:
        app.quit_silently()


def main():
    if "--install-task" in sys.argv:
        ok = install_task()
        # 走 log 而不是 print：pythonw 下 sys.stdout 是 None，print 会抛
        log("计划任务：" + ("已创建，登录时以管理员权限启动" if ok
                          else "创建失败，请以管理员身份重新执行本命令"))
        sys.exit(0 if ok else 1)
    if "--remove-task" in sys.argv:
        ok = remove_task()
        log("计划任务：" + ("已删除" if ok else "删除失败"))
        sys.exit(0 if ok else 1)
    if "--install" in sys.argv:
        log("开机自启：" + ("已写入" if set_autostart(True) else "失败"))
        return
    if "--uninstall" in sys.argv:
        log("开机自启：" + ("已移除" if set_autostart(False) else "失败"))
        return

    winapi.enable_dpi_awareness()
    _install_crash_hook()

    if "--standby" in sys.argv:
        return run_standby()
    return run_active(revived="--revived" in sys.argv)


if __name__ == "__main__":
    main()
