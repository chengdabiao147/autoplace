"""AutoPlace —— 按程序名把窗口固定打开在指定屏幕。

MIT License. 零第三方依赖，只要求 Windows 10/11 + Python 3.9+。

用法：
    pythonw autoplace.py       # 常驻托盘（推荐）
    python  autoplace.py --debug  # 前台运行并打印日志
    AutoPlace.exe --install-autostart / --uninstall-autostart  # 一键开机自启（自动请求提权）
"""

import copy
import ctypes
import fnmatch
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
import winreg

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import i18n  # noqa: E402
import scanner  # noqa: E402
import webui  # noqa: E402
import webview2  # noqa: E402
import winapi  # noqa: E402

APP_VERSION = "1.5.0"
CONFIG_VERSION = 2
IS_FROZEN = bool(getattr(sys, "frozen", False))   # PyInstaller 打包版

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_KEY = "AutoPlace"
MUTEX_NAME = "Local\\AutoPlace_SingleInstance"

MENU_SETTINGS = "设置…"
MENU_RESET = "重新载入配置"
MENU_LOGS = "查看日志"
MENU_CHECK_UPDATE = "检查更新"
MENU_TOGGLE = "启用自动定位"
MENU_AUTOSTART = "开机自启"
MENU_ADMIN = "以管理员身份重启"
MENU_CLEAR_MOVED = "清除手动位置记忆"
MENU_FG_PRIMARY = "当前窗口 → 主屏"
MENU_FG_SECONDARY = "当前窗口 → 副屏"
MENU_FG_MAX = "当前窗口最大化"
MENU_PAUSE_1H = "暂停 1 小时"
MENU_UNDO = "撤销上次配置修改"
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
ADMIN_TIP_FLAG = os.path.join(DATA_DIR, "admin_tip.flag")  # 已提示过「普通权限无法移动提权窗口」
GUIDE_FLAG = os.path.join(DATA_DIR, "guide.flag")          # 已做过首次启动引导（打开设置页 + 托盘气泡）
CONFIG_HISTORY_FILE = os.path.join(DATA_DIR, "config.history.json")  # 最近几次配置快照，用于撤销
UPDATE_CACHE_FILE = os.path.join(DATA_DIR, "update_check.json")  # 最近一次检查更新的结果
GITHUB_REPO = "chengdabiao147/autoplace"
RELEASE_LATEST_API = "https://api.github.com/repos/%s/releases/latest" % GITHUB_REPO
RELEASE_LATEST_URL = "https://github.com/%s/releases/latest" % GITHUB_REPO
UPDATE_CHECK_SEC = 24 * 3600   # 启动检查结果缓存 24 小时，避免频繁请求 GitHub API

HEARTBEAT_SEC = 10
GUARD_SEC = 15
SWEEP_SEC = 60          # 巡检周期：复查所有非用户拖动的窗口，兜住钩子漏掉的事件
BOOT_SWEEP_DELAY = 1.0  # 启动后等这么久再补扫，让钩子和显示器枚举就绪

# UWP 应用窗口的宿主进程；真实应用靠 AUMID 区分，规则键写成 "uwp:<AUMID>"
UWP_HOST_EXES = {"applicationframehost.exe"}
UWP_PREFIX = "uwp:"
# 只有浏览器进程才可能是设置页（独立 profile），其它进程无须查命令行
BROWSER_EXES = {"msedge.exe", "chrome.exe"}

# 父进程链回溯时跳过的系统壳：它们几乎总是祖先，且不该被当成
# 「用户打开的那个程序」，否则给 explorer 配的规则会误伤一大片。
CHAIN_SKIP = {
    "explorer.exe", "svchost.exe", "services.exe", "wininit.exe",
    "winlogon.exe", "csrss.exe", "smss.exe", "dwm.exe",
    "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "runtimebroker.exe", "conhost.exe",
}

# 通用命令宿主 / 解释器：从它们启动的 GUI 子进程跟用户配的规则无关。
# 祖先链匹配遇到它们就停止，避免给 cmd / powershell 配规则后误伤所有子进程。
CHAIN_HOSTS = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "wt.exe",
    "openconsole.exe", "bash.exe", "wsl.exe", "wscript.exe", "cscript.exe",
    "mshta.exe", "python.exe", "pythonw.exe", "node.exe", "java.exe", "javaw.exe",
    "explorer.exe", "rundll32.exe",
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
    "config_version": CONFIG_VERSION,
    "enabled": True,
    # 兜底值取最保守的一套：配置文件损坏/手改出错时回落到这里，
    # 不能出现"悄悄开自启 + 接管全桌面"这种像流氓软件的行为。
    "default_target": "none",
    "default_maximize": False,
    "rules": {},
    "ignore_exe": DEFAULT_IGNORE,
    "hidden_exe": [],          # 设置页里主动隐藏的扫描项（仅界面隐藏，不影响窗口定位）
    "scan_dirs": [],           # 设置页手动添加的程序 exe / 文件夹（自定义扫描来源）
    "monitor_names": {},       # 设备名 -> 用户自定义别名，如 \\.\DISPLAY2 = "副屏1"
    "ignore_titles": [],       # 标题包含这些文字的窗口完全不接管（如别的窗口工具管的窗口）
    "ignore_cmdlines": [],     # 命令行包含这些文字的进程完全不接管（如 Edge 指定 profile）
    "sweep_pullback": True,    # 巡检是否把被外部工具移走的窗口拉回；False = 只管新窗口
    "small_window_ratio": 0.25,        # 小窗面积阈值（占目标屏工作区）
    "small_window_size": [520, 400],   # 低于此宽高也按小窗处理（照顾 4K 屏）
    "recheck_ms": [120, 900],
    "autostart": False,
    "language": "zh",        # 界面语言："zh" 中文 / "en" 英文
}


def log(msg):
    """诊断信息。pythonw 下没有 stdout，直接丢就没人看得到，所以落文件。"""
    msg = i18n.t(msg)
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
    msg = i18n.t(msg)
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


def read_recent_events(limit=15, path=None, max_bytes=64 * 1024):
    """读事件日志最后 limit 行（只从文件尾读，日志再大也不整份加载）。"""
    target = path or EVENTS_LOG
    try:
        with open(target, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = max(0, size - max_bytes)
            f.seek(start)
            data = f.read()
    except OSError:
        return []
    lines = data.decode("utf-8", "replace").splitlines()
    if start > 0 and lines:
        lines = lines[1:]     # 第一行可能从半截开始
    return [ln for ln in lines if ln.strip()][-limit:]


def _rotate_events_log():
    """切换界面语言后把旧语言的事件挪到 events.log.old，最近事件从新语言重新记。"""
    try:
        if os.path.exists(EVENTS_LOG) and os.path.getsize(EVENTS_LOG) > 0:
            os.replace(EVENTS_LOG, EVENTS_LOG + ".old")
    except OSError:
        pass


def switch_language(old_lang, new_lang):
    """配置里的 language 变了：切换翻译、轮转旧语言事件，并记一条切换记录。"""
    old = i18n.normalize_lang(old_lang)
    new = i18n.normalize_lang(new_lang)
    if old == new:
        return
    i18n.set_language(new)
    _rotate_events_log()
    event("界面语言已切换：English" if new == "en" else "界面语言已切换：中文")


# ---------------------------------------------------------------- 版本与更新检查


def version_tuple(v):
    """把 "1.5.0" / "v1.5.0" 解析成可比较的整数元组。"""
    out = []
    for part in str(v or "").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


def is_newer_version(latest, current):
    """latest 是否比 current 新（按数字段比较，缺的段补 0）。"""
    a, b = version_tuple(latest), version_tuple(current)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def fetch_latest_release(timeout=6):
    """查询 GitHub 最新 Release，返回 latest/url/notes；失败抛异常。"""
    req = urllib.request.Request(RELEASE_LATEST_API, headers={
        "User-Agent": "AutoPlace/" + APP_VERSION,
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    tag = str(data.get("tag_name") or "").strip().lstrip("vV")
    return {
        "latest": tag,
        "url": str(data.get("html_url") or RELEASE_LATEST_URL),
        "notes": str(data.get("body") or "")[:500],
    }


def check_update(force=False):
    """检查最新版本；24 小时内复用缓存。返回 dict 或 None（无缓存且失败）。"""
    cache = {}
    try:
        with open(UPDATE_CACHE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            cache = raw
    except (OSError, ValueError):
        cache = {}
    fresh = time.time() - float(cache.get("checked") or 0) < UPDATE_CHECK_SEC
    if fresh and not force and cache.get("latest"):
        return cache
    try:
        info = fetch_latest_release()
    except Exception as e:
        log("检查更新失败：%r" % (e,))
        return cache if cache.get("latest") else None
    same = cache.get("latest") == info["latest"]
    new_cache = {
        "checked": time.time(),
        "latest": info["latest"],
        "url": info["url"],
        "notes": info["notes"],
        "notified": cache.get("notified") if same else "",
    }
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(UPDATE_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(new_cache, f, ensure_ascii=False)
    except OSError:
        pass
    return new_cache


def mark_update_notified(latest):
    """记下已提示过的版本，避免每次启动都弹同一个更新气泡。"""
    try:
        with open(UPDATE_CACHE_FILE, "r", encoding="utf-8") as f:
            cache = json.load(f)
        if not isinstance(cache, dict):
            return
        cache["notified"] = latest
        with open(UPDATE_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
    except (OSError, ValueError):
        pass



def _touch(path):
    """写心跳：存单调开机毫秒数（不受系统时间调整影响，休眠误判由接收入口兜底）。"""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(str(winapi.ticks_ms()))
    except OSError:
        pass


def _read_tick(path):
    try:
        with open(path, encoding="utf-8") as f:
            return int((f.read() or "").strip() or 0)
    except (OSError, ValueError):
        return 0


def _age(path):
    """心跳距今秒数：优先按单调毫秒值算，读不到再退回文件 mtime。"""
    try:
        with open(path, encoding="utf-8") as f:
            v = int((f.read() or "").strip() or 0)
        if v > 0:
            age = (winapi.ticks_ms() - v) / 1000.0
            if 0 <= age < 86400 * 7:
                return age
    except (OSError, ValueError):
        pass
    try:
        return max(0.0, time.time() - os.path.getmtime(path))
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
    if not p.endswith(("pythonw.exe", "python.exe", "autoplace.exe")):
        event("跳过结束 pid=%d：已不是 python 进程" % pid)
        return
    subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                   capture_output=True, creationflags=NO_WINDOW)


def spawn_standby():
    """拉起值守进程：它只盯着活跃进程，等它没了就原位接管，不需要再开新进程。"""
    if IS_FROZEN:
        ok = shell_launch(sys.executable, "--standby")
    else:
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.exists(pyw):
            pyw = sys.executable
        script = os.path.join(BASE, "autoplace.py")
        ok = shell_launch(pyw, f'"{script}" --standby')
    event("值守拉起 " + ("成功" if ok else "失败"))
    return ok


# ---------------------------------------------------------------- 配置

LAYOUTS = {
    "max", "fill", "keep", "cover", "custom",
    "left", "right", "top", "bottom",
    "topleft", "topright", "bottomleft", "bottomright",
}


def _valid_target(target):
    if target in ("primary", "secondary", "none", "left", "right", "top", "bottom"):
        return True
    if isinstance(target, str):
        t = target.strip().lower()
        if t.startswith("monitor:") and t[8:].isdigit():
            return True
        if t.startswith("device:") and len(t) > 7:
            return True
        if t.startswith("id:") and len(t) > 3:
            return True
    return False


def _default_config():
    """一套全新的默认配置（不与 DEFAULT_CONFIG 共享可变对象）。"""
    cfg = dict(DEFAULT_CONFIG)
    cfg["rules"] = {}
    cfg["ignore_exe"] = list(DEFAULT_IGNORE)
    cfg["hidden_exe"] = []
    cfg["scan_dirs"] = []
    cfg["monitor_names"] = {}
    cfg["ignore_titles"] = []
    cfg["ignore_cmdlines"] = []
    cfg["small_window_size"] = list(DEFAULT_CONFIG["small_window_size"])
    cfg["recheck_ms"] = list(DEFAULT_CONFIG["recheck_ms"])
    return cfg


def _clean_rect(raw):
    """自定义布局 rect：[x, y, w, h]，数字（像素）或 "50%" 字符串；非法返回 None。"""
    if not isinstance(raw, list) or len(raw) != 4:
        return None
    out = []
    for v in raw:
        if isinstance(v, bool):
            return None
        if isinstance(v, (int, float)):
            if v < 0:
                return None
            out.append(int(round(v)))
        elif isinstance(v, str):
            s = v.strip()
            if s.endswith("%"):
                try:
                    pct = float(s[:-1])
                except ValueError:
                    return None
                if pct < 0 or pct > 200:
                    return None
                out.append(str(int(round(pct))) + "%" if pct == int(pct) else str(pct) + "%")
            else:
                try:
                    num = float(s)
                except ValueError:
                    return None
                if num < 0:
                    return None
                out.append(int(round(num)))
        else:
            return None
    return out


def _clean_rule(d):
    r = {str(a).lower(): b for a, b in d.items()}
    t = r.get("target")
    if isinstance(t, str):
        t = t.strip().lower()
        if t == "default":
            # 界面里的「默认」表示跟随全局默认，不写死成无效 target
            r.pop("target", None)
        else:
            r["target"] = t
    if "fullscreen" in r:
        fs = r.get("fullscreen")
        fs = fs.strip().lower() if isinstance(fs, str) else ""
        if fs in ("skip", "move"):
            r["fullscreen"] = fs
        else:
            r.pop("fullscreen", None)
    # ---- v1.4 新增字段；旧规则没有这些字段，保持原语义不受影响 ----
    if "layout" in r:
        lay = r.get("layout")
        lay = lay.strip().lower() if isinstance(lay, str) else ""
        if lay in LAYOUTS:
            r["layout"] = lay
        else:
            r.pop("layout", None)
    if "rect" in r:
        rc = _clean_rect(r.get("rect"))
        if rc is not None:
            r["rect"] = rc
        else:
            r.pop("rect", None)
    if "class" in r or "window_class" in r:
        wc = r.pop("window_class", None) or r.get("class")
        wc = str(wc).strip() if isinstance(wc, str) else ""
        if wc:
            r["class"] = wc
        else:
            r.pop("class", None)
    if "enabled" in r:
        r["enabled"] = bool(r.get("enabled"))
        if r["enabled"]:
            r.pop("enabled", None)      # 默认就是启用，不写多余字段
    if "delay_ms" in r:
        try:
            dm = int(r.get("delay_ms") or 0)
        except (TypeError, ValueError):
            dm = 0
        if 0 < dm <= 10000:
            r["delay_ms"] = dm
        else:
            r.pop("delay_ms", None)
    if "force_max" in r:
        r["force_max"] = bool(r.get("force_max"))
        if not r["force_max"]:
            r.pop("force_max", None)
    if "fallback" in r:
        fb = r.get("fallback")
        fb = fb.strip().lower() if isinstance(fb, str) else ""
        if fb in ("primary", "secondary") or _valid_target(fb):
            r["fallback"] = fb
        else:
            r.pop("fallback", None)
    return r


def _normalize_rules(raw):
    """规则键与条件字段统一转小写，非法条目丢弃。

    手写配置里的 "Chrome.exe" / {"Title": ...} 曾导致规则静默失效甚至变通配。
    """
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, val in raw.items():
        if not isinstance(key, str) or not key.strip():
            continue
        k = key.strip().lower()
        if isinstance(val, dict):
            out[k] = _clean_rule(val)
        elif isinstance(val, list):
            items = [_clean_rule(x) for x in val if isinstance(x, dict)]
            if items:
                out[k] = items
    return out


def _normalize_recheck(raw):
    """recheck_ms 必须是 [先, 后] 两个非降序毫秒数，非法回落默认值。"""
    default = list(DEFAULT_CONFIG["recheck_ms"])
    if not isinstance(raw, list) or len(raw) != 2:
        return default
    try:
        a, b = int(raw[0]), int(raw[1])
    except (TypeError, ValueError):
        return default
    if 20 <= a <= b <= 10000:
        return [a, b]
    return default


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


def _read_config_file(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write_config_file(cfg):
    """原子写入 config.json（不动 .bak）。调用方负责备份与异常处理。"""
    tmp = CONFIG_FILE + ".tmp"
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_FILE)


def load_config():
    _migrate_config()
    cfg = _default_config()
    recovered = False
    try:
        data = _read_config_file(CONFIG_FILE)
    except FileNotFoundError:
        # 首次运行：默认不接管任何窗口。否则一装完就把所有程序往副屏拽，
        # 用户会以为中了流氓软件。让他自己在设置页选默认行为。
        cfg["default_target"] = "none"
        cfg["default_maximize"] = False
        cfg["autostart"] = False      # 不偷偷塞开机自启，要就自己勾
        save_config(cfg)
        return cfg
    except Exception as e:
        # 损坏/半截写入：尝试上一份自动备份；都没有才退回默认值
        log(f"配置读取失败，尝试备份：{e!r}")
        try:
            data = _read_config_file(CONFIG_FILE + ".bak")
            recovered = True
            log("已从 config.json.bak 恢复配置")
        except Exception:
            log("备份也不可用，使用默认值")
            return cfg

    if not isinstance(data, dict):
        log("配置顶层不是对象，使用默认值")
        return cfg
    cfg = _merge_config(cfg, data)
    if recovered:
        # 把恢复出来的配置写回主文件：否则下一次 save_config 会把损坏的
        # config.json 复制成 .bak，把唯一的好备份也覆盖掉。
        try:
            _write_config_file(cfg)
        except Exception as e:
            log(f"修复 config.json 失败：{e!r}")
    return cfg


# 配置文件里认得的字段（用于判断导入的 JSON 是不是 AutoPlace 配置）
CONFIG_KEYS = (
    "config_version", "enabled", "default_target", "default_maximize", "rules",
    "ignore_exe", "hidden_exe", "scan_dirs", "monitor_names", "ignore_titles",
    "ignore_cmdlines", "sweep_pullback", "small_window_ratio", "small_window_size",
    "recheck_ms", "autostart", "language",
)


def _normalize_scan_dirs(raw):
    """scan_dirs：去空白、去空项、按忽略大小写去重，保留用户原写法。"""
    out = []
    seen = set()
    if not isinstance(raw, list):
        return out
    for x in raw:
        if not isinstance(x, str):
            continue
        p = x.strip().strip('"')
        if not p:
            continue
        key = os.path.normcase(p.rstrip("\\/"))
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def _merge_config(cfg, data):
    """把已读入的配置数据逐字段校验后并入 cfg（就地修改并返回）。

    load_config 与设置页「导入配置」共用这一段：类型不对的字段一律忽略并保留
    cfg 原值，避免 "false"/"0" 之类的字符串被当成真值。
    """
    for k in ("enabled", "default_maximize", "sweep_pullback", "autostart"):
        if isinstance(data.get(k), bool):
            cfg[k] = data[k]
    # 旧配置没有 config_version：读入后统一标记为当前版本，其余字段全部保留
    cv = data.get("config_version")
    if isinstance(cv, int) and not isinstance(cv, bool) and cv > 0:
        cfg["config_version"] = cv
    else:
        cfg["config_version"] = CONFIG_VERSION
    if isinstance(data.get("default_target"), str):
        t = data["default_target"].strip().lower()
        if _valid_target(t):
            cfg["default_target"] = t
    if isinstance(data.get("rules"), (dict, list)):
        cfg["rules"] = _normalize_rules(data.get("rules"))
    if isinstance(data.get("ignore_exe"), list):
        cfg["ignore_exe"] = [str(x) for x in data["ignore_exe"] if x]
    if isinstance(data.get("hidden_exe"), list):
        cfg["hidden_exe"] = [str(x).lower() for x in data["hidden_exe"] if x]
    if isinstance(data.get("scan_dirs"), list):
        cfg["scan_dirs"] = _normalize_scan_dirs(data["scan_dirs"])
    for k in ("ignore_titles", "ignore_cmdlines"):
        if isinstance(data.get(k), list):
            cfg[k] = [str(x) for x in data[k] if x]
    if isinstance(data.get("monitor_names"), dict):
        cfg["monitor_names"] = {
            str(a): str(b).strip() for a, b in data["monitor_names"].items()
            if a and str(b).strip()
        }
    ratio = data.get("small_window_ratio")
    if isinstance(ratio, (int, float)) and not isinstance(ratio, bool):
        cfg["small_window_ratio"] = max(0.0, min(1.0, float(ratio)))
    size = data.get("small_window_size")
    if isinstance(size, list) and len(size) == 2:
        try:
            cfg["small_window_size"] = [max(100, int(size[0])), max(100, int(size[1]))]
        except (TypeError, ValueError):
            pass
    cfg["recheck_ms"] = _normalize_recheck(data.get("recheck_ms"))
    lang = data.get("language")
    if isinstance(lang, str) and lang.strip().lower() in ("zh", "en"):
        cfg["language"] = lang.strip().lower()
    i18n.set_language(cfg.get("language"))
    return cfg


def save_config(cfg):
    try:
        # 新机器上 %LOCALAPPDATA%\AutoPlace 还不存在。首次运行要在这里落一份默认配置，
        # 不能指望调用方先记过日志（event() 会顺手建目录，但顺序不保证）。
        os.makedirs(DATA_DIR, exist_ok=True)
        # 覆盖前留一份上一版，配置写坏时还能从 .bak 恢复
        if os.path.exists(CONFIG_FILE):
            try:
                shutil.copy2(CONFIG_FILE, CONFIG_FILE + ".bak")
            except OSError:
                pass
        _write_config_file(cfg)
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
    if IS_FROZEN:
        return f'"{sys.executable}"'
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


_TASK_CACHE = (0.0, False)   # (检查时刻, 是否有计划任务)
_TASK_REFRESHING = False     # 后台刷新中，避免重复起 PowerShell
TASK_CACHE_SEC = 15


def task_installed(force=False):
    """开机自启是否已交给计划任务（只有它带得了管理员权限）。

    注意：未命中缓存时会同步跑 PowerShell（实测 2 秒左右），
    界面/托盘路径不要直接调用，改用 autostart_installed()。
    """
    global _TASK_CACHE
    now = time.time()
    if not force and now - _TASK_CACHE[0] < TASK_CACHE_SEC:
        return _TASK_CACHE[1]
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "if (Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue) "
             "{ 'yes' } else { 'no' }" % TASK_NAME],
            capture_output=True, text=True, errors="replace",
            encoding="mbcs", creationflags=CREATE_NO_WINDOW, timeout=40)
        val = "yes" in (r.stdout or "")
    except Exception:
        val = False
    _TASK_CACHE = (time.time(), val)
    return val


def _refresh_task_cache_async():
    """后台线程刷新计划任务缓存，不阻塞调用方（右键菜单弹出等）。"""
    global _TASK_REFRESHING
    if _TASK_REFRESHING:
        return
    _TASK_REFRESHING = True

    def _run():
        global _TASK_REFRESHING
        try:
            task_installed(force=True)
        finally:
            _TASK_REFRESHING = False

    threading.Thread(target=_run, name="autoplace-task-cache", daemon=True).start()


def install_task():
    """建「登录时以最高权限运行」的计划任务。

    注册表 Run 键拉起来的进程永远是普通权限，UIPI 挡在外面，雷神、WeGame
    这类以管理员运行的窗口根本挪不动（SetWindowPos 报错误 5）。计划任务带
    RunLevel Highest 才能拿到权限，登录触发时也不弹 UAC。

    建任务需要管理员权限：普通权限下只会在日志里留一句失败原因。
    """
    if IS_FROZEN:
        exe, arg, arg_part = sys.executable, "", ""
    else:
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.exists(pyw):
            pyw = sys.executable
        exe, arg = pyw, os.path.join(BASE, "autoplace.py")
        arg_part = "-Argument '\"%s\"' " % arg.replace("'", "''")
    ps = (
        "$ErrorActionPreference='Stop';"
        "$a=New-ScheduledTaskAction -Execute '%s' %s;"
        "$t=New-ScheduledTaskTrigger -AtLogOn;"
        "$p=New-ScheduledTaskPrincipal -UserId \"$env:USERDOMAIN\\$env:USERNAME\" "
        "-LogonType Interactive -RunLevel Highest;"
        "Register-ScheduledTask -TaskName '%s' -Action $a -Trigger $t "
        "-Principal $p -Force | Out-Null;"
        "Write-Output 'OK'"
    ) % (exe.replace("'", "''"), arg_part, TASK_NAME)

    ok, msg = _ps(ps)
    if not ok or "OK" not in msg:
        log(f"创建计划任务失败（需以管理员身份运行一次）：{msg}")
        return False
    global _TASK_CACHE
    _TASK_CACHE = (time.time(), True)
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
    global _TASK_CACHE
    ok, msg = _ps("Unregister-ScheduledTask -TaskName '%s' -Confirm:$false;"
                  "Write-Output 'OK'" % TASK_NAME)
    if ok:
        _TASK_CACHE = (time.time(), False)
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
        # 任务删不掉（普通权限）时如实返回失败，不能假装关掉了。
        if task_installed() and not remove_task():
            log("关闭自启失败：计划任务需要以管理员身份才能删除")
            return False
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
    """开机自启状态（托盘菜单/界面路径用）：只读缓存与注册表，绝不阻塞。

    计划任务缓存过期时交给后台线程去刷（PowerShell 查询约 2 秒），
    本次先用旧值，下次取即为最新。
    """
    if time.time() - _TASK_CACHE[0] >= TASK_CACHE_SEC:
        _refresh_task_cache_async()
    if _TASK_CACHE[1]:
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_KEY)
        return True
    except OSError:
        return False


def _cli_say(msg):
    """命令行子命令的输出：有控制台就打印，没有（pythonw / 窗口化 exe）弹提示框。"""
    msg = i18n.t(msg)
    try:
        log(msg)
    except Exception:
        pass
    try:
        if sys.stdout is not None:
            print(msg, flush=True)
            return
    except Exception:
        pass
    try:
        ctypes.windll.user32.MessageBoxW(None, msg, "AutoPlace", 0x40)   # MB_ICONINFORMATION
    except Exception:
        pass


def _update_cfg_autostart(enable):
    """把配置里的 autostart 同步成真实状态（start() 会按它重新断言自启）。"""
    try:
        cfg = load_config()
        cfg["autostart"] = bool(enable)
        save_config(cfg)
    except Exception as e:
        log("同步 autostart 配置失败：%r" % e)


def _autostart_cli(enable):
    """--install-autostart / --uninstall-autostart（以及旧的 --install / --uninstall）。

    已是管理员：直接执行（安装会注册「登录时以最高权限运行」的计划任务，并清掉 Run 键）。
    不是管理员：先用 UAC 把自己以管理员身份带同一参数重启；UAC 被拒时安装退而写
    普通权限的 Run 键（能自启但挪不动管理员程序的窗口），卸载则如实报失败。
    返回退出码。
    """
    if enable and task_installed():
        _update_cfg_autostart(True)
        _cli_say("开机自启已安装：登录时以管理员权限启动（计划任务 %s）。" % TASK_NAME)
        return 0
    if not winapi.self_elevated():
        spec = "--install-autostart" if enable else "--uninstall-autostart"
        # 安装总是希望走最高权限计划任务；卸载只有删计划任务时才需要管理员
        if (enable or task_installed()) and winapi.relaunch_as_admin(spec):
            _cli_say("已发起管理员提权（%s）：请在 UAC 弹窗点「是」，确认后自动完成。" % spec)
            return 0
        # UAC 被拒：安装退回普通权限 Run 键，卸载只能删 Run 键
        ok = set_autostart(enable)
        _update_cfg_autostart(enable if ok else not enable)
        if enable:
            _cli_say("未获得管理员权限，已用普通权限登记开机自启（Run 键）。"
                     "注意：这样启动的 AutoPlace 无法移动以管理员运行的程序的窗口。"
                     if ok else "开机自启安装失败：UAC 被拒绝，且写入 Run 键也失败，详见 %s" % EVENTS_LOG)
        else:
            _cli_say("开机自启已关闭。" if ok else
                     "关闭开机自启失败：计划任务需要管理员权限才能删除，详见 %s" % EVENTS_LOG)
        return 0 if ok else 1

    ok = set_autostart(enable)
    _update_cfg_autostart(enable if ok else not enable)
    if enable:
        if ok and task_installed(force=True):
            _cli_say("开机自启已安装：登录时以管理员权限启动（计划任务 %s）。" % TASK_NAME)
        elif ok:
            _cli_say("开机自启已安装（Run 键）。")
        else:
            _cli_say("开机自启安装失败，详见 %s" % EVENTS_LOG)
    else:
        _cli_say("开机自启已移除。" if ok else "开机自启移除失败，详见 %s" % EVENTS_LOG)
    return 0 if ok else 1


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


def auto_monitor_names_from(mons):
    """按主屏相对位置生成默认名；与分辨率、排列顺序无关。"""
    prim = next((m for m in mons if m["primary"]), mons[0] if mons else None)
    out, counts = {}, {}
    for m in mons:
        if prim and m["device"] == prim["device"]:
            name = "主屏"
        elif prim:
            px1, py1, px2, py2 = prim["rect"]
            x1, y1, x2, y2 = m["rect"]
            if y1 >= py2 - 20:
                side = "下屏"
            elif y2 <= py1 + 20:
                side = "上屏"
            elif x1 >= px2 - 20:
                side = "右屏"
            elif x2 <= px1 + 20:
                side = "左屏"
            else:
                side = "屏幕"
            counts[side] = counts.get(side, 0) + 1
            name = side if counts[side] == 1 else f"{side}{counts[side]}"
        else:
            name = f"屏幕{m['index']}"
        out[m["device"]] = name
    return out


def pick_monitor_from(mons, target):
    """在给定显示器列表里解析目标屏。纯函数，不碰全局状态，方便单测。"""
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
    if t.startswith("id:"):
        sid = t[3:].strip()
        for m in mons:
            if (m.get("stable") or "").lower() == sid:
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


def match_ancestor_rule(rules, exe, ancestors):
    """沿祖先进程链（由近到远）找配了规则的启动器，返回 (exe, 规则列表)。

    遇到通用命令宿主/解释器（CHAIN_HOSTS）立即停止：从 cmd、powershell 等
    启动的窗口跟祖先规则无关，继续往上找只会误伤。找不到返回 (None, [])。
    """
    for anc in ancestors:
        anc = (anc or "").lower()
        if anc in CHAIN_HOSTS:
            break
        if not anc or anc == exe or anc in CHAIN_SKIP:
            continue
        c = _rules_for(rules, anc)
        if c:
            return anc, c
    return None, []


def _cond_match(want, actual):
    """条件匹配：含 * ? [ 时按通配符（fnmatch），否则为不区分大小写的包含。"""
    if not want:
        return True
    if any(ch in want for ch in "*?["):
        # 通配符仍是「包含」语义：工作*台 命中「我的工作台」
        pat = want if want.startswith("*") else "*" + want
        if not pat.endswith("*"):
            pat += "*"
        return fnmatch.fnmatchcase(actual or "", pat)
    return want in (actual or "")


def match_rule(candidates, title, path="", cmdline_getter=None, cls=""):
    """从候选规则里第一条命中标题/命令行/路径/窗口类的规则，返回字段名小写化的副本。

    - title / cmdline / path 支持「包含」（不区分大小写）或通配符 * ? []；留空 = 通配。
    - class 为窗口类名条件（包含或通配），需要调用方传入 cls。
    - enabled:false 的规则直接跳过；cmdline 只在真的遇到带 cmdline 条件的规则时才读取。
    """
    cmdline = None
    title = (title or "").lower()
    path_l = (path or "").lower()
    cls_l = (cls or "").lower()
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        if cand.get("enabled") is False:
            continue
        want = str(cand.get("title") or "").strip().lower()
        if not _cond_match(want, title):
            continue
        want_cmd = str(cand.get("cmdline") or "").strip().lower()
        if want_cmd:
            if cmdline is None:
                raw = cmdline_getter() if cmdline_getter else ""
                cmdline = (raw or "").lower()
            if not _cond_match(want_cmd, cmdline):
                continue
        want_path = str(cand.get("path") or "").strip().lower()
        if not _cond_match(want_path, path_l):
            continue
        want_cls = str(cand.get("class") or "").strip().lower()
        if want_cls and not _cond_match(want_cls, cls_l):
            continue
        return {k.lower(): v for k, v in cand.items()}
    return {}


def _pct(value, base):
    """rect 元素：数字为像素，'50%' 为 base 的百分比（向下取整）。"""
    if isinstance(value, str) and value.endswith("%"):
        try:
            return int(round(base * float(value[:-1]) / 100.0))
        except ValueError:
            return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def layout_rects(work, layout, mon_rect=None, custom=None):
    """把布局名换算为 (l,t,r,b)。支持 rect 之外的所有预设；custom 用 custom 四元组。"""
    l, t, r, b = work
    w, h = r - l, b - t
    if layout in ("fill", "max", ""):
        return (l, t, r, b)
    if layout == "cover" and mon_rect:
        return (int(mon_rect[0]), int(mon_rect[1]), int(mon_rect[2]), int(mon_rect[3]))
    if layout == "left":
        return (l, t, l + w // 2, b)
    if layout == "right":
        return (l + w // 2, t, r, b)
    if layout == "top":
        return (l, t, r, t + h // 2)
    if layout == "bottom":
        return (l, t + h // 2, r, b)
    if layout == "topleft":
        return (l, t, l + w // 2, t + h // 2)
    if layout == "topright":
        return (l + w // 2, t, r, t + h // 2)
    if layout == "bottomleft":
        return (l, t + h // 2, l + w // 2, b)
    if layout == "bottomright":
        return (l + w // 2, t + h // 2, r, b)
    if layout == "custom" and custom:
        x = _pct(custom[0], w)
        y = _pct(custom[1], h)
        cw = _pct(custom[2], w)
        ch = _pct(custom[3], h)
        if cw >= 80 and ch >= 60:
            return (l + x, t + y, l + x + cw, t + y + ch)
    return None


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
        self.hotkeys_active = 0      # 已注册的全局快捷键数量（状态接口读取）
        self.seen = set()            # (hwnd, pid) 处理过的窗口，仅用于巡检去重
        self.user_moved = set()      # (hwnd, pid) 用户亲手拖过/缩放过，绝不回拉
        self.user_moved_keys = {}    # "exe|title" -> 最后记录时间，重启后仍尊重用户意图
        self._moved_save_ts = 0.0    # 意图文件最近落盘时间（节流用）
        self.unmovable_exes = {}     # exe -> (ts, 原因)，提权失败按 exe 静默跳过，避免刷屏
        self._no_max = set()         # (hwnd, pid) 无法最大化的窗口，后续按不最大化处理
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
        # 设置页的独立浏览器 profile：按命令行整体豁免其全部窗口。
        # 不靠「抓第一个新窗口」的竞态，避免 profile 初始化晚弹出的第二个页面被拽到主屏。
        self.settings_marker = "--user-data-dir=" + os.path.join(
            DATA_DIR, "browser").lower().replace("/", "\\")
        self._settings_pids = set()
        self._missing_mon = {}       # target -> 上次提示时间（找不到目标屏时只记一次）
        self._apps_cache = None
        self._apps_ts = 0.0
        self._apps_lock = threading.Lock()
        # 进程历史：pid -> (ts, ppid, exe)，兜住启动器瞬退后祖先链断裂
        self.proc_hist = {}
        self._hist_ts = 0.0
        self._delay_done = set()     # 已排过延时的 (hwnd, pid)，避免反复排队
        self.cfg_history = []        # 配置快照（旧→新），用于撤销
        self._load_cfg_history()

    def is_settings_proc(self, pid):
        """该进程是否为 AutoPlace 设置页的独立浏览器 profile。"""
        if not pid:
            return False
        if pid in self._settings_pids:
            return True
        try:
            # 去掉引号：带空格的用户名会让命令行变成 --user-data-dir="C:\..."
            cl = (winapi.process_cmdline(pid) or "").lower().replace("/", "\\").replace('"', "")
        except Exception:
            return False
        if self.settings_marker in cl:
            self._settings_pids.add(pid)
            return True
        return False

    def _prune_settings_pids(self):
        """设置页对应的浏览器进程已退出或被系统复用 PID 时清掉缓存。"""
        if not self._settings_pids:
            return
        keep = set()
        for pid in list(self._settings_pids):
            try:
                cl = (winapi.process_cmdline(pid) or "").lower().replace("/", "\\").replace('"', "")
            except Exception:
                cl = ""
            if self.settings_marker in cl:
                keep.add(pid)
        self._settings_pids = keep

    # ---------------- 显示器缓存（1 秒）

    def get_monitors(self, force=False):
        now = time.time()
        if force or not self.monitors or now - self.monitors_ts > 1.0:
            self.monitors = winapi.list_monitors()
            self.monitors_ts = now
        return self.monitors

    # ---------------- 屏幕命名（按 Windows 位置自动命名，用户可改别名）
    def auto_monitor_names(self):
        """按主屏相对位置生成默认名；与分辨率、排列顺序无关。"""
        return auto_monitor_names_from(self.get_monitors())

    def monitor_name(self, device):
        custom = {str(k).lower(): v for k, v in (self.cfg.get("monitor_names") or {}).items()}
        hit = custom.get(str(device).lower())
        if hit and str(hit).strip():
            return str(hit).strip()
        return self.auto_monitor_names().get(device, device)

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
        # 手动拖动/缩放记忆永久有效，只在托盘「清除手动位置记忆」或超过条数上限时淘汰
        try:
            with open(USER_MOVED_FILE, encoding="utf-8") as f:
                data = json.load(f)
            items = data.get("items", []) if isinstance(data, dict) else []
            self.user_moved_keys = {
                str(x["key"]): float(x.get("ts", 0) or 0) for x in items
                if isinstance(x, dict) and x.get("key")
            }
        except (OSError, ValueError, TypeError):
            self.user_moved_keys = {}

    def _save_user_moved(self):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            items = sorted(
                ({"key": k, "ts": ts} for k, ts in self.user_moved_keys.items()),
                key=lambda x: -x["ts"]
            )[:200]
            tmp = USER_MOVED_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"items": items}, f, ensure_ascii=False)
            os.replace(tmp, USER_MOVED_FILE)
            self.user_moved_keys = {x["key"]: x["ts"] for x in items}
        except OSError:
            pass

    def _remember_moved_key(self, hwnd, pid):
        """把窗口当前的 exe|title 记为「用户手动放置」；标题变了也补记新键。

        浏览器切标签、聊天软件换会话都会改标题，只记拖动那一刻的标题的话，
        下次巡检/重启就会因为标题对不上把窗口拉回去。
        落盘做 15 秒节流：标题频繁变化的窗口（播放器、浏览器）不至于反复写文件。
        """
        key = self._intent_key(hwnd, pid)
        if key and key not in self.user_moved_keys:
            now = time.time()
            self.user_moved_keys[key] = now
            if now - self._moved_save_ts >= 15:
                self._moved_save_ts = now
                self._save_user_moved()

    def clear_user_moved(self):
        """只是清空内存与文件；不写空文件，避免下次保存又读回旧条目。"""
        self.user_moved.clear()
        self.user_moved_keys.clear()
        self._moved_save_ts = time.time()
        try:
            os.remove(USER_MOVED_FILE)
        except OSError:
            pass

    # ---------------- 进程历史 / 配置历史（撤销）

    def _load_cfg_history(self):
        try:
            with open(CONFIG_HISTORY_FILE, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                self.cfg_history = [x for x in data if isinstance(x, dict)][-10:]
        except (OSError, ValueError):
            self.cfg_history = []

    def _push_cfg_history(self, old_cfg):
        """把改动前的配置压入历史（最多 10 份），供「撤销上次修改」/API 使用。"""
        try:
            snap = copy.deepcopy(old_cfg)
            snap.pop("autostart", None)
            if self.cfg_history:
                prev = copy.deepcopy(self.cfg_history[-1])
                prev.pop("autostart", None)
                if prev == snap:
                    return
            self.cfg_history.append(snap)
            self.cfg_history = self.cfg_history[-10:]
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = CONFIG_HISTORY_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.cfg_history, f, ensure_ascii=False)
            os.replace(tmp, CONFIG_HISTORY_FILE)
        except Exception as e:
            log(f"配置历史写入失败：{e!r}")

    def _sample_procs(self, force=False):
        """每 2 秒记一次进程表（pid→ppid/exe），保 10 分钟；启动器瞬退也能回溯。"""
        now = time.time()
        if not force and now - self._hist_ts < 2.0:
            return
        self._hist_ts = now
        try:
            table = winapi.proc_table(0.5)
        except Exception:
            return
        for pid, row in table.items():
            ppid, exe = row
            old = self.proc_hist.get(pid)
            name = (exe or "").lower()
            if old and old[1] == ppid and old[2] == name:
                continue
            self.proc_hist[pid] = (now, ppid, name)
        cutoff = now - 600
        for pid in [p for p, v in self.proc_hist.items() if v[0] < cutoff]:
            self.proc_hist.pop(pid, None)
        if len(self.proc_hist) > 3000:
            keep = sorted(self.proc_hist.items(), key=lambda kv: -kv[1][0])[:2000]
            self.proc_hist = dict(keep)

    def _ancestor_exes(self, pid, depth=5):
        """父进程链 exe：先用实时快照，断链处用进程历史补全（启动器已退出的情况）。"""
        names = list(winapi.ancestor_exes(pid, depth))
        cur = int(pid)
        for _ in range(depth):
            live = winapi.proc_table(0.5)
            row = live.get(cur)
            if row:
                ppid = row[0]
            else:
                h = self.proc_hist.get(cur)
                if not h:
                    break
                ppid = h[1]
            if not ppid or ppid == cur:
                break
            parent = live.get(ppid)
            pname = (parent[1] if parent else (self.proc_hist.get(ppid) or (0, 0, ""))[2] or "").lower()
            if pname and pname not in names:
                names.append(pname)
            cur = ppid
        return names

    # ---------------- 目标屏解析

    @staticmethod
    def valid_target(target):
        return _valid_target(target)

    def pick_monitor(self, target):
        return pick_monitor_from(self.get_monitors(), target)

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
            self._apply(hwnd, 0, from_sweep=True)
            if self._last_moved:
                moved += 1
            if self._last_moved or self._last_settled:
                self.seen.add(key)

        # 只保留仍存在的窗口：既防集合无限增长，也避免 hwnd 复用导致串味
        self.seen &= alive
        self.user_moved &= alive
        self._no_max &= alive
        self._delay_done &= alive
        alive_hwnds = {h for h, _ in alive}
        self.ignore_hwnds &= alive_hwnds
        self.recent = {h: ts for h, ts in self.recent.items() if h in alive_hwnds}
        self._prune_settings_pids()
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
        key = (hwnd, self._pid_of(hwnd))
        if key in self.user_moved:
            # 标题变了（切标签、换会话）就补记新键，重启后也能认出这是用户拖过的
            self._remember_moved_key(hwnd, key[1])
            return

        self.q.put((hwnd, 0, 0.0))

    def on_user_move(self, hwnd):
        """用户拖动/缩放结束：标记意图并落盘，重启后也不再回拉。"""
        hwnd = int(hwnd)
        pid = self._pid_of(hwnd)
        self.user_moved.add((hwnd, pid))
        self._moved_save_ts = 0.0     # 用户刚拖完：不吃节流，立即落盘
        self._remember_moved_key(hwnd, pid)

    def start_worker(self):
        threading.Thread(target=self._worker, name="autoplace-engine",
                         daemon=True).start()

    def _worker(self):
        while self.running:
            try:
                hwnd, attempt, delay = self.q.get(timeout=0.1)
            except queue.Empty:
                hwnd = None
                attempt, delay = 0, 0

            now = time.time()
            # 进程历史采样：让父进程瞬退的启动器链也能回溯（每 2 秒最多一次）
            self._sample_procs()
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

    def _apply(self, hwnd, attempt, from_sweep=False):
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
            # 最小化窗口不碰（还原后等下一次巡检或事件再处理，避免把用户最小化的窗口弹出来）
            if user32.IsIconic(hwnd):
                return
            if user32.GetWindow(hwnd, winapi.GW_OWNER):
                return
            # 无标题窗口不直接丢弃：Electron/WPF 等程序常先显示空白窗、稍后才设标题。
            # 只要命中不依赖标题的明确规则，就提前定位；只走默认兜底的仍等标题出现，
            # 避免误挪 splash / 临时无标题弹窗。
            title_empty = user32.GetWindowTextLengthW(hwnd) <= 0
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
                self._remember_moved_key(hwnd, pid.value)
                return
            path = winapi.process_path(pid.value)
            exe = (path.rsplit("\\", 1)[-1] or "").lower()
            if not exe:
                return
            # 只有浏览器进程才可能是设置页；其它 exe 省掉一次读命令行的系统调用
            if exe in BROWSER_EXES and self.is_settings_proc(pid.value):
                return
            # 提权窗口移动必然失败：30 分钟内按 exe 静默跳过，不刷日志也不反复调 API
            bad = self.unmovable_exes.get(exe)
            if bad and time.time() - bad[0] < 1800:
                return

            # 后台 UWP / 其他虚拟桌面的窗口不接管
            if winapi.is_cloaked(hwnd) or not winapi.is_on_current_virtual_desktop(hwnd):
                return

            # UWP/商店应用：优先拿 AUMID。v1.3 只在进程是 ApplicationFrameHost 时取，
            # Win11 很多商店应用由自身 exe 承载窗口，导致 uwp: 规则永远对不上。
            # 现在任意 WindowsApps 进程、宿主进程，或配置里存在 uwp: 规则时都读一次。
            rules = self.cfg.get("rules") or {}
            has_uwp_rules = any(str(k).lower().startswith(UWP_PREFIX) for k in rules)
            aumid = ""
            if (exe in UWP_HOST_EXES or "\\windowsapps\\" in (path or "").lower()
                    or has_uwp_rules):
                aumid = (winapi.app_user_model_id(pid.value)
                         or winapi.window_app_id(hwnd) or "").strip().lower()

            if not aumid and exe in {e.lower() for e in self.cfg.get("ignore_exe", [])}:
                return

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
                    # 壳进程 + 启动器：祖先链用实时快照 + 进程历史合并，
                    # 启动器瞬退（git-gui → wish 这类）也能回溯到用户配的名字。
                    anc_exe, anc_rules = match_ancestor_rule(
                        rules, exe, self._ancestor_exes(pid.value, 5))
                    if anc_rules:
                        candidates, ident = anc_rules, anc_exe
            if isinstance(candidates, dict):
                candidates = [candidates]
            elif not isinstance(candidates, list):
                candidates = []
            # 全局规则 "*" 兜底，排在具体规则之后（具体规则优先）
            global_rules = [g for g in _rules_for(rules, "*") if isinstance(g, dict)]
            if global_rules:
                candidates = list(candidates) + global_rules

            tbuf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, tbuf, 512)
            title_raw = tbuf.value
            title = title_raw.lower()
            cbuf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cbuf, 256)
            cls = cbuf.value.lower()

            # 标题黑名单：别的窗口工具（如 other-tool）管着的窗口，完全不接管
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
            # 标题/命令行/路径/窗口类都命中的；没写条件的规则视为通配。
            rule = match_rule(
                candidates, title, path,
                lambda: cmdline if cmdline is not None
                else (winapi.process_cmdline(pid.value) or ""), cls)
            # 无标题时只有明确规则命中才提前定位；带 title 条件的规则不会进入 rule
            if title_empty and not rule:
                return
            target = rule.get("target") or self.cfg.get("default_target", "none")
            if not self.valid_target(target):
                return

            # 没配规则、直接吃默认值的窗口进程，记下来给设置页提示用。
            if not candidates:
                self._note_orphan(ident, exe, path, title_raw,
                                  count=(attempt == 0 and not from_sweep))

            if target in (None, "", "none"):
                return

            # 全屏窗口（独占/无边框全屏、F11、全屏视频）默认不动：
            # 挪屏可能导致黑闪、退出全屏或重设分辨率。规则显式 fullscreen:"move" 才移动。
            if str(rule.get("fullscreen") or "skip").strip().lower() != "move" \
                    and winapi.is_fullscreen(hwnd):
                return

            # 单条规则可延迟生效（例如等启动器/加载动画结束再归位）
            delay_ms = rule.get("delay_ms")
            if attempt == 0 and delay_ms and key not in self._delay_done:
                try:
                    ms = int(delay_ms)
                except (TypeError, ValueError):
                    ms = 0
                if 0 < ms <= 10000:
                    self._delay_done.add(key)
                    self.q.put((hwnd, 0, ms / 1000.0))
                    return

            # 去抖只为压住事件风暴（拖窗口、切标签会连发事件），
            # 200ms 人眼无感，不会挡「关掉后在 2 秒内重开」这种场景。
            # 无标题的提前定位不占去抖窗口，否则随后的 NAMECHANGE 会被挡掉。
            now = time.time()
            if attempt == 0:
                last = self.recent.get(hwnd, 0)
                if now - last < 0.2:
                    return
                if not title_empty:
                    self.recent[hwnd] = now

            mon = self.pick_monitor(target)
            if not mon and rule.get("fallback") not in (None, "", "none"):
                mon = self.pick_monitor(rule.get("fallback"))
            if not mon:
                # 开机早期显示器可能还没枚举完（副屏、按设备名/编号指定的屏都可能缺席），
                # 别急着丢：1.5 秒后再试，最多 3 次。用负 attempt 标记，与 0/1/2 的纠偏链路互不干扰。
                if attempt >= -2:
                    self.q.put((hwnd, attempt - 1, 1.5))
                else:
                    self._log_missing_monitor(target)
                return

            work = mon["work"]
            mon_rect = mon["rect"]
            layout = str(rule.get("layout") or "").strip().lower()
            if layout not in LAYOUTS:
                layout = ""
            maximize = rule.get("maximize")
            if maximize is None:
                maximize = self.cfg.get("default_maximize", False)
            if layout == "max":
                maximize = True
            elif layout:
                maximize = False
            if maximize and key in self._no_max:
                # 这个窗口试过最大化但系统/程序不认，别再每轮巡检重复搬
                maximize = False

            rect = winapi.window_rect(hwnd)
            mon_w = work[2] - work[0]
            mon_h = work[3] - work[1]
            # 小窗口（登录框、确认对话框）只挪位置不撑满：
            # 面积比例 + 绝对宽高双判定，4K 屏也能正确识别登录框；
            # 显式 layout / force_max 时不做小窗降级，规则 small_window 依然可强制。
            small_override = rule.get("small_window")
            if layout or rule.get("force_max"):
                small = False
            elif small_override is not None:
                small = bool(small_override)
            else:
                ratio = self.cfg.get("small_window_ratio", 0.25)
                min_w, min_h = self.cfg.get("small_window_size", [520, 400])
                w = (rect[2] - rect[0]) if rect else 0
                h = (rect[3] - rect[1]) if rect else 0
                small = bool(rect and mon_w and mon_h and (
                    (w < min_w and h < min_h) or w * h < mon_w * mon_h * ratio))

            # 计算目标布局类型/矩形：
            #   max   = 工作区最大化；fill = 铺满工作区但不带最大化；
            #   legacy= 旧默认（非最大化）：只要求窗口在该屏上，不强行改尺寸；
            #   keep  = 保持原尺寸居中；rect = 半屏/四象限/铺满整屏(cover)/自定义 rect
            if small:
                kind, target_rect, move_max = "keep", work, False
            elif layout == "keep":
                kind, target_rect, move_max = "keep", work, False
            elif layout == "max" or (not layout and maximize):
                kind, target_rect, move_max = "max", work, True
            elif layout == "cover":
                kind, target_rect, move_max = "rect", mon_rect, False
            elif layout in ("left", "right", "top", "bottom", "topleft", "topright",
                            "bottomleft", "bottomright", "custom"):
                target_rect = layout_rects(work, layout, mon_rect, rule.get("rect"))
                if target_rect:
                    kind, move_max = "rect", False
                else:
                    kind, target_rect, move_max = "fill", work, False
            elif layout == "fill":
                kind, target_rect, move_max = "fill", work, False
            else:
                kind, move_max = "legacy", False
                target_rect = work

            cur = winapi.window_monitor_index(hwnd, self.get_monitors())
            zoomed = bool(user32.IsZoomed(hwnd))
            if kind == "max":
                already = (cur == mon["index"] and zoomed)
            elif kind == "legacy":
                already = (cur == mon["index"])
            elif kind == "keep":
                if rect and winapi.rect_in(rect, work, tol=8):
                    w0 = rect[2] - rect[0]
                    h0 = rect[3] - rect[1]
                    ex = work[0] + max(0, (mon_w - w0) // 2)
                    ey = work[1] + max(0, (mon_h - h0) // 2)
                    already = abs(rect[0] - ex) <= 10 and abs(rect[1] - ey) <= 10
                else:
                    already = False
            else:
                already = bool(not zoomed and rect and
                               winapi.rect_matches(rect, target_rect, tol=16))
            if small and zoomed:
                already = False

            # 登录框 → 主界面：同一个 hwnd 原地换了内容，尺寸突然变大。
            # 这种窗口「看着已在副屏」，其实还是登录框的大小/位置，要重新铺一次。
            prev = self.last_rect.get(key)
            regrown = False
            if already and prev and rect and not maximize:
                pw, ph = prev[2] - prev[0], prev[3] - prev[1]
                cw, ch = rect[2] - rect[0], rect[3] - rect[1]
                if pw > 200 and ph > 150 and (cw > pw * 1.25 or ch > ph * 1.25):
                    regrown = True
                    if kind == "legacy":
                        # 变了尺寸的窗口也要重新按目标区域铺开/居中
                        already = False

            if not already or regrown:
                if kind == "keep":
                    ok = winapi.move_keep_size(hwnd, work)
                elif kind == "max":
                    ok = winapi.move_to_workarea(hwnd, work, True)
                elif kind in ("legacy", "fill"):
                    ok = winapi.move_to_workarea(hwnd, work, False)
                else:
                    ok = winapi.move_to_rect(hwnd, target_rect, False)
                if ok:
                    self._last_moved = True
                    if move_max and not user32.IsZoomed(hwnd):
                        # 已铺到工作区但没能最大化：记下来，下次按「不最大化」判定
                        self._no_max.add(key)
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

            # 首次定位（真的移动过）后补两次纠偏，应付"软件自己抢回位置"。
            # 已经就位的窗口（含 60 秒巡检复查）不再排纠偏，省掉大量无谓复查。
            if attempt == 0 and self._last_moved:
                for i, ms in enumerate(self.cfg.get("recheck_ms") or [], start=1):
                    self.q.put((hwnd, i, ms / 1000.0))
        except Exception as e:
            log(f"定位失败：{e!r}")

    def _log_missing_monitor(self, target):
        """目标屏找不到时记一条日志（同一目标 10 分钟内只记一次）。

        显示器换接口/重编号后 `device:\\\\.\\DISPLAYn` 规则可能失效，以前完全静默。
        """
        now = time.time()
        if now - self._missing_mon.get(target, 0) < 600:
            return
        self._missing_mon[target] = now
        mons = self.get_monitors(force=True)
        avail = "、".join(self.monitor_name(m["device"]) + f"({m['device']})" for m in mons) or "无"
        log(f"目标屏幕不存在：{target}（当前可用：{avail}）")

    # ---------------- 未匹配窗口 / 移动失败记录

    def _note_orphan(self, ident, exe, path, title, count=True):
        """记下「没有规则命中、直接吃默认去处」的窗口进程。

        设置页拿它提示：你打开的 WPS，窗口其实属于 wps.exe。
        count=False 用于巡检/纠偏复查：只维持存活，不把「最近打开次数」灌水。
        """
        now = time.time()
        with self.orphans_lock:
            cur = self.orphans.get(ident)
            if cur:
                cur["alive"] = now      # 巡检保活：窗口还开着就不该因 TTL 过期消失
                if not count:
                    return
                # 同一窗口反复触发事件（切标题、纠偏复查）不重复计数
                if now - cur.get("last_count", 0) < 5:
                    return
                cur["ts"] = now
                cur["count"] = cur.get("count", 0) + 1
                cur["last_count"] = now
                if title:
                    cur["title"] = title
            else:
                self.orphans[ident] = {"exe": exe, "path": path, "title": title,
                                       "ts": now, "alive": now,
                                       "count": 1, "last_count": now}
                if len(self.orphans) > 40:
                    oldest = min(self.orphans, key=lambda k: self.orphans[k]["ts"])
                    self.orphans.pop(oldest, None)

    def orphan_list(self, limit=12, ttl=3600):
        now = time.time()
        with self.orphans_lock:
            for k in [k for k, v in self.orphans.items()
                      if now - max(v.get("alive", 0), v["ts"]) > ttl]:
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

    APPS_TTL = 30

    def apps(self, force=False):
        """扫描结果缓存：设置页每 6 秒轮询 state，不该每次都全量扫开始菜单/桌面/注册表/Program Files/AppsFolder。"""
        now = time.time()
        with self._apps_lock:
            if force or self._apps_cache is None or now - self._apps_ts > self.APPS_TTL:
                self._apps_cache = scanner.scan_all(self.cfg.get("scan_dirs") or [])
                self._apps_ts = now
            return self._apps_cache

    def state(self):
        ignore = {e.lower() for e in self.cfg.get("ignore_exe", [])}
        # 不在后端按 hidden_exe 过滤：设置页靠全量列表找回隐藏项
        apps = [a for a in self.apps() if a["exe"].lower() not in ignore]
        auto_names = self.auto_monitor_names()
        custom_names = {str(k).lower(): v for k, v in (self.cfg.get("monitor_names") or {}).items()}
        monitors = []
        for m in scanner.monitor_summary():
            m["name"] = (custom_names.get(str(m["device"]).lower())
                         or auto_names.get(m["device"], m["label"]))
            monitors.append(m)
        now = time.time()
        blocked = sorted(e for e, (ts, why) in self.unmovable_exes.items()
                         if why == "elevated" and now - ts < 1800)
        return {
            "monitors": monitors,
            "apps": apps,
            "config": self.cfg,
            "orphans": self.orphan_list(),
            "events": read_recent_events(15),
            "running": True,
            "version": APP_VERSION,
            "elevated": winapi.self_elevated(),
            "blocked_exes": blocked,
            "needs_admin": bool(blocked),
            "config_history": len(self.cfg_history),
            "hotkeys": getattr(self, "hotkeys_active", 0),
        }

    def apply(self, data):
        """校验并保存配置；写盘成功后才替换运行中的配置，失败时内存/磁盘保持旧值。"""
        if not isinstance(data, dict):
            return False
        cfg = copy.deepcopy(self.cfg)
        if "enabled" in data and isinstance(data["enabled"], bool):
            cfg["enabled"] = data["enabled"]
        if isinstance(data.get("language"), str) and data["language"].strip().lower() in ("zh", "en"):
            cfg["language"] = data["language"].strip().lower()
        if "default_target" in data:
            if not _valid_target(data["default_target"]):
                log(f"保存被拒绝：无效的默认目标屏 {data['default_target']!r}")
                return False
            cfg["default_target"] = str(data["default_target"]).strip().lower()
        if "default_maximize" in data and isinstance(data["default_maximize"], bool):
            cfg["default_maximize"] = data["default_maximize"]
        if isinstance(data.get("ignore_titles"), list):
            cfg["ignore_titles"] = [str(x) for x in data["ignore_titles"] if x]
        if isinstance(data.get("ignore_cmdlines"), list):
            cfg["ignore_cmdlines"] = [str(x) for x in data["ignore_cmdlines"] if x]
        if isinstance(data.get("hidden_exe"), list):
            cfg["hidden_exe"] = [str(x).lower() for x in data["hidden_exe"] if x]
        if isinstance(data.get("scan_dirs"), list):
            cfg["scan_dirs"] = _normalize_scan_dirs(data["scan_dirs"])
        if isinstance(data.get("monitor_names"), dict):
            cfg["monitor_names"] = {
                str(a): str(b).strip() for a, b in data["monitor_names"].items()
                if a and str(b).strip()
            }
        if isinstance(data.get("sweep_pullback"), bool):
            cfg["sweep_pullback"] = data["sweep_pullback"]
        ratio = data.get("small_window_ratio")
        if isinstance(ratio, (int, float)) and not isinstance(ratio, bool):
            cfg["small_window_ratio"] = max(0.0, min(1.0, float(ratio)))
        if isinstance(data.get("small_window_size"), list) and len(data["small_window_size"]) == 2:
            try:
                cfg["small_window_size"] = [max(100, int(data["small_window_size"][0])),
                                            max(100, int(data["small_window_size"][1]))]
            except (TypeError, ValueError):
                pass
        if "recheck_ms" in data:
            cfg["recheck_ms"] = _normalize_recheck(data["recheck_ms"])
        if isinstance(data.get("rules"), dict):
            cfg["rules"] = _normalize_rules(data["rules"])
            log(f"规则已更新：{len(cfg['rules'])} 项")
        old_cfg = self.cfg
        if not save_config(cfg):
            return False
        # 写盘成功才替换：worker / state 读到的是完整的一版
        if cfg != old_cfg:
            self._push_cfg_history(old_cfg)
        dirs_changed = cfg.get("scan_dirs") != self.cfg.get("scan_dirs")
        self.cfg = cfg
        if cfg.get("language") != old_cfg.get("language"):
            switch_language(old_cfg.get("language"), cfg.get("language"))
        if dirs_changed:
            self._apps_ts = 0.0        # 扫描目录变了，下次取列表重新扫
        # 保存后立刻重排一次现存窗口，并清掉提权/去抖/不可最大化缓存
        self.unmovable_exes.clear()
        self.recent.clear()
        self._missing_mon.clear()
        self._no_max.clear()
        self.q.put(("__sweep__", 0, 0.0))
        return True

    def update_scan_dirs(self, data):
        """设置页「添加程序 / 添加文件夹」：把路径记进 scan_dirs 并立即重扫。

        action=add/remove，path=exe 文件或文件夹。返回 {ok, scan_dirs, apps} 或 {ok:False, error}。
        """
        if not isinstance(data, dict):
            return {"ok": False, "error": "参数错误"}
        action = str(data.get("action") or "").strip().lower()
        raw = str(data.get("path") or "").strip().strip('"')
        if not raw:
            return {"ok": False, "error": "路径为空"}
        path = os.path.abspath(os.path.expandvars(raw))
        if action == "add":
            if not os.path.exists(path):
                return {"ok": False, "error": "路径不存在：" + path}
            if not os.path.isdir(path) and not path.lower().endswith(".exe"):
                return {"ok": False, "error": "只支持 exe 文件或文件夹"}
        elif action != "remove":
            return {"ok": False, "error": "未知操作"}
        dirs = list(self.cfg.get("scan_dirs") or [])
        key = os.path.normcase(path.rstrip("\\/"))
        if action == "add":
            if any(os.path.normcase(x.rstrip("\\/")) == key for x in dirs):
                return {"ok": False, "error": "这个路径已经在列表里"}
            dirs.append(path)
        else:
            remain = [x for x in dirs if os.path.normcase(x.rstrip("\\/")) != key]
            if len(remain) == len(dirs):
                return {"ok": False, "error": "列表里没有这个路径"}
            dirs = remain
        cfg = copy.deepcopy(self.cfg)
        cfg["scan_dirs"] = _normalize_scan_dirs(dirs)
        old_cfg = self.cfg
        if not save_config(cfg):
            return {"ok": False, "error": "写入配置失败"}
        self._push_cfg_history(old_cfg)
        self.cfg = cfg
        self._apps_ts = 0.0
        log(f"自定义扫描目录已更新：{len(cfg['scan_dirs'])} 项")
        return {"ok": True, "scan_dirs": cfg["scan_dirs"], "apps": self.apps(force=True)}

    # ---------------- 配置导出 / 导入（给设置页用）

    def export_config(self):
        """当前生效配置的完整副本，供导出为 JSON 文件。"""
        return copy.deepcopy(self.cfg)

    def import_config(self, data):
        """整份替换配置：按字段校验后落盘，成功才替换运行中的配置。

        与 apply() 的「局部更新」不同，这里以默认配置为底，缺失字段回默认值，
        避免导入一份残缺文件后残留旧规则。autostart 由托盘菜单单独管，不随导入变。
        覆盖前 save_config 会把旧文件留成 config.json.bak。
        """
        if not isinstance(data, dict):
            raise ValueError("配置必须是 JSON 对象")
        if not any(k in data for k in CONFIG_KEYS):
            raise ValueError("不是有效的 AutoPlace 配置（缺少 rules / default_target 等字段）")
        cfg = _merge_config(_default_config(), data)
        cfg["autostart"] = bool(self.cfg.get("autostart", False))
        old_cfg = self.cfg
        if not save_config(cfg):
            raise RuntimeError("写入配置失败，已保留原配置")
        self._push_cfg_history(old_cfg)
        self.cfg = cfg
        if cfg.get("language") != old_cfg.get("language"):
            switch_language(old_cfg.get("language"), cfg.get("language"))
        self._apps_ts = 0.0          # 导入可能带了新的 scan_dirs
        self.unmovable_exes.clear()
        self.recent.clear()
        self._missing_mon.clear()
        self._no_max.clear()
        self.q.put(("__sweep__", 0, 0.0))
        log(f"已导入配置：{len(cfg.get('rules') or {})} 条规则")
        return {"ok": True, "rules": len(cfg.get("rules") or {})}

    # ---------------- 撤销 / 孤儿规则采纳 / 诊断

    def _save_cfg_history(self):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = CONFIG_HISTORY_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.cfg_history[-10:], f, ensure_ascii=False)
            os.replace(tmp, CONFIG_HISTORY_FILE)
        except OSError:
            pass

    def undo_config(self):
        """撤销到上一次保存前的配置快照。"""
        if not self.cfg_history:
            return {"ok": False, "error": "没有可撤销的配置"}
        snap = self.cfg_history[-1]
        data = copy.deepcopy(snap)
        data.pop("autostart", None)
        cfg = _merge_config(_default_config(), data)
        cfg["autostart"] = bool(self.cfg.get("autostart", False))
        if not save_config(cfg):
            return {"ok": False, "error": "写入配置失败，原配置未动"}
        self.cfg_history.pop()
        self._save_cfg_history()
        old_lang = self.cfg.get("language")
        self.cfg = cfg
        if old_lang != cfg.get("language"):
            switch_language(old_lang, cfg.get("language"))
        self._apps_ts = 0.0
        self.unmovable_exes.clear()
        self.recent.clear()
        self._missing_mon.clear()
        self._no_max.clear()
        self.q.put(("__sweep__", 0, 0.0))
        log("已撤销上次配置修改")
        return {"ok": True, "rules": len(cfg.get("rules") or {})}

    def adopt_orphan(self, data):
        """把最近打开但没命中规则的窗口进程一键加为规则。"""
        if not isinstance(data, dict):
            return {"ok": False, "error": "参数错误"}
        key = str(data.get("key") or "").strip().lower()
        if not key:
            return {"ok": False, "error": "缺少程序标识"}
        target = str(data.get("target") or "secondary").strip().lower()
        if not _valid_target(target):
            return {"ok": False, "error": "目标屏无效"}
        rules = copy.deepcopy(self.cfg.get("rules") or {})
        rule: dict = {"target": target}
        if data.get("maximize") is True:
            rule["maximize"] = True
        lay = str(data.get("layout") or "").strip().lower()
        if lay in LAYOUTS:
            rule["layout"] = lay
        rules[key] = rule
        ok = self.apply({"rules": rules})
        return {"ok": bool(ok), "key": key}

    def _resolve_window(self, hwnd, pid, exe, path, title, cls, cmdline_getter):
        """给诊断用：解析某窗口命中的规则与候选链。返回 (ident, candidates, rule)。"""
        rules = self.cfg.get("rules") or {}
        has_uwp = any(str(k).lower().startswith(UWP_PREFIX) for k in rules)
        aumid = ""
        if (exe in UWP_HOST_EXES or "\\windowsapps\\" in (path or "").lower() or has_uwp):
            aumid = (winapi.app_user_model_id(pid) or winapi.window_app_id(hwnd) or "").strip().lower()
        ident = UWP_PREFIX + aumid if aumid else exe
        if aumid:
            candidates = _rules_for(rules, ident) or _rules_for(rules, exe)
        else:
            candidates = _rules_for(rules, exe)
            if not candidates:
                anc_exe, anc_rules = match_ancestor_rule(
                    rules, exe, self._ancestor_exes(pid, 5))
                if anc_rules:
                    candidates, ident = anc_rules, anc_exe
        if isinstance(candidates, dict):
            candidates = [candidates]
        candidates = list(candidates or [])
        gl = [g for g in _rules_for(rules, "*") if isinstance(g, dict)]
        if gl:
            candidates = candidates + gl
        rule = match_rule(candidates, title, path, cmdline_getter, cls)
        return ident, candidates, rule

    def diagnose(self):
        """规则调试器：列出当前顶层窗口，说明每个窗口会命中什么规则、下一步做什么。"""
        mons = self.get_monitors(force=True)
        out = []
        try:
            wins = winapi.list_windows(exclude_pids=(os.getpid(),))
        except Exception as e:
            return {"windows": [], "error": str(e)}
        for w in wins[:40]:
            hwnd = int(w.get("hwnd") or 0)
            pid = int(w.get("pid") or 0)
            exe = (w.get("exe") or "").lower()
            path = w.get("path") or ""
            title = w.get("title") or ""
            cls = w.get("class") or ""
            item = {"hwnd": hwnd, "title": title, "exe": exe, "class": cls}
            try:
                if self.is_settings_proc(pid):
                    item["result"] = "设置页窗口，不参与定位"
                    out.append(item)
                    continue
                if exe in {e.lower() for e in self.cfg.get("ignore_exe", [])}:
                    item["result"] = "在忽略名单 ignore_exe 中"
                    out.append(item)
                    continue
                cmd_cache = [""]
                def _cmd():
                    if not cmd_cache[0]:
                        cmd_cache[0] = (winapi.process_cmdline(pid) or "").lower()
                    return cmd_cache[0]
                ident, cands, rule = self._resolve_window(hwnd, pid, exe, path, title.lower(), cls.lower(), _cmd)
                item["ident"] = ident
                item["rule_count"] = len(cands)
                item["matched"] = bool(rule)
                if rule:
                    item["target"] = rule.get("target") or self.cfg.get("default_target", "none")
                    item["layout"] = rule.get("layout") or ("max" if rule.get("maximize") or (rule.get("maximize") is None and self.cfg.get("default_maximize")) else "legacy")
                    item["fullscreen"] = bool(winapi.is_fullscreen(hwnd))
                    if item["fullscreen"] and str(rule.get("fullscreen") or "skip") != "move":
                        item["result"] = "命中规则，但处于全屏保护（不移动）"
                    elif item["target"] == "none":
                        item["result"] = "命中规则但目标为「不干预」"
                    else:
                        item["result"] = "命中规则 → " + str(item["target"])
                else:
                    dt = self.cfg.get("default_target", "none")
                    item["target"] = dt
                    item["fullscreen"] = bool(winapi.is_fullscreen(hwnd))
                    if dt == "none":
                        item["result"] = "未命中规则，默认不干预"
                    elif item["fullscreen"]:
                        item["result"] = "未命中规则，全屏保护"
                    else:
                        item["result"] = "未命中规则，走默认 → " + str(dt)
                key = (exe + "|" + title.lower())
                if key in self.user_moved_keys or (exe + "|") in self.user_moved_keys:
                    item["result"] += "（用户手动拖过，已豁免）"
                item["monitor"] = winapi.window_monitor_index(hwnd, mons)
            except Exception as e:
                item["result"] = "诊断失败：%r" % (e,)
            out.append(item)
        out.sort(key=lambda x: (bool(x.get("matched")), x.get("exe", "")))
        return {
            "windows": out,
            "rules_count": len(self.cfg.get("rules") or {}),
            "monitors": [{"device": m.get("device"), "stable": m.get("stable"),
                          "primary": m.get("primary"), "w": m.get("w"), "h": m.get("h")}
                         for m in mons],
        }

    def diagnostics(self, sanitized=True):
        """导出诊断信息；sanitized=True 时不含路径/标题/程序名/事件正文。"""
        mons = self.get_monitors(force=True)
        info = {
            "version": APP_VERSION,
            "config_version": self.cfg.get("config_version"),
            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "windows_version": f"{sys.getwindowsversion().major}.{sys.getwindowsversion().minor}",
            "elevated": winapi.self_elevated(),
            "config_dir_set": bool(os.path.isdir(DATA_DIR)),
            "enabled": bool(self.cfg.get("enabled")),
            "monitors": [{"primary": bool(m.get("primary")), "width": m.get("w"),
                          "height": m.get("h"),
                          "stable": m.get("stable") if not sanitized else bool(m.get("stable"))}
                         for m in mons],
            "rules_count": len(self.cfg.get("rules") or {}),
            "proc_history": len(self.proc_hist),
            "orphans_count": len(self.orphans),
        }
        if sanitized:
            summary = {}
            for i, (k, v) in enumerate((self.cfg.get("rules") or {}).items()):
                lst = v if isinstance(v, list) else [v]
                summary["rule-%d" % (i + 1)] = [
                    {"target": str(r.get("target") or "default"),
                     "maximize": r.get("maximize"),
                     "layout": r.get("layout"),
                     "fullscreen": r.get("fullscreen"),
                     "conditions": [f for f in ("title", "cmdline", "path", "class") if r.get(f)],
                     "enabled": r.get("enabled") is not False}
                    for r in lst if isinstance(r, dict)
                ]
            info["rules"] = summary
        else:
            info["config"] = self.export_config()
            info["events"] = read_recent_events(80)
            info["orphans"] = self.orphan_list(50)
        return info


# ---------------------------------------------------------------- 程序主体

class App:
    def __init__(self):
        self.engine = Engine()
        self.server = webui.SettingsServer(
            get_state=self.engine.state,
            apply_config=self.engine.apply,
            rescan=lambda: self.engine.apps(force=True),
            restart_admin=lambda: self.restart_as_admin(from_http=True),
            export_config=self.engine.export_config,
            import_config=self.engine.import_config,
            update_scan_dirs=self.engine.update_scan_dirs,
            diagnose=self.engine.diagnose,
            undo_config=self.engine.undo_config,
            diagnostics=self.engine.diagnostics,
            adopt_orphan=self.engine.adopt_orphan,
            version=APP_VERSION,
        )
        self.tray = winapi.Tray(i18n.t("AutoPlace 运行中"), self.on_command)
        self.hook = winapi.ShowHook(self.engine.on_show)
        self.move_hook = winapi.UserMoveHook(self.engine.on_user_move)
        # 全局快捷键：Ctrl+Alt+1/2/3（被占用则自动跳过，不影响其它功能）
        self.hotkeys = self.tray.register_hotkeys([
            (1, winapi.MOD_CONTROL | winapi.MOD_ALT, 0x31),   # 当前窗口 → 主屏
            (2, winapi.MOD_CONTROL | winapi.MOD_ALT, 0x32),   # 当前窗口 → 副屏
            (3, winapi.MOD_CONTROL | winapi.MOD_ALT, 0x33),   # 当前窗口最大化
        ])
        self.engine.hotkeys_active = len(self.hotkeys)
        self._pause_timer = None
        self._settings_hwnds = set()
        self._settings_lock = threading.Lock()
        self._settings_launching = False   # 正在启动设置页（连点只认一次，慢机也不双开）
        self._settings_wv = None           # 内嵌 WebView2 设置窗口（webview2.SettingsWindow）
        self._embedded_settings_failed = False   # 本次运行内嵌失败过，之后固定走浏览器
        self._hb_stop = threading.Event()
        self._tray_error = ""          # 非空时托盘图标显示异常橙色，并写明原因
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
        next_try = 0.0
        last_loop = time.monotonic()
        while not self._hb_stop.is_set():
            self._hb_stop.wait(GUARD_SEC)
            if self._hb_stop.is_set():
                return
            now_m = time.monotonic()
            gap = now_m - last_loop
            last_loop = now_m
            if gap > GUARD_SEC * 2 + 5:
                # 刚从休眠/挂起恢复：给值守一个心跳周期自证，不急着杀
                continue
            if _age(ALIVE_DOG) < HEARTBEAT_SEC * 6:
                failed = 0
                next_try = 0.0
                continue
            # 补不上时退避（30s→60s→…上限 5 分钟），别每 15 秒空拉一个必然退出的进程
            if time.time() < next_try:
                continue
            old = _read_pid(DOG_PID)
            _kill_stale(old)
            spawn_standby()
            # 有些环境禁止再往下创建子进程，这里只报一次，不刷日志
            time.sleep(4)
            new = _read_pid(DOG_PID)
            if new == old or not pid_alive(new):
                failed += 1
                next_try = time.time() + min(300, 30 * (2 ** (failed - 1)))
                if failed == 1:
                    event("值守补不上（当前环境禁止创建子进程），仅剩单进程运行")
            else:
                failed = 0
                next_try = 0.0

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
            self.refresh_tip()
            enabled = bool(self.engine.cfg.get("enabled"))
            state = "已启用" if enabled else "已暂停"
            items = [
                ("AutoPlace " + state, "AutoPlace " + i18n.t(state), None),
                ("-", None),
                (MENU_SETTINGS, i18n.t(MENU_SETTINGS), None),
                (MENU_RESET, i18n.t(MENU_RESET), None),
                (MENU_CLEAR_MOVED, i18n.t(MENU_CLEAR_MOVED), None),
                (MENU_LOGS, i18n.t(MENU_LOGS), None),
                (MENU_CHECK_UPDATE, i18n.t(MENU_CHECK_UPDATE), None),
                ("-", None),
                (MENU_FG_PRIMARY, i18n.t(MENU_FG_PRIMARY) + "  (Ctrl+Alt+1)", None),
                (MENU_FG_SECONDARY, i18n.t(MENU_FG_SECONDARY) + "  (Ctrl+Alt+2)", None),
                (MENU_FG_MAX, i18n.t(MENU_FG_MAX) + "  (Ctrl+Alt+3)", None),
                ("-", None),
                (MENU_TOGGLE, i18n.t(MENU_TOGGLE), enabled),
                (MENU_PAUSE_1H, i18n.t(MENU_PAUSE_1H), None),
                (MENU_UNDO, i18n.t(MENU_UNDO), None),
                (MENU_AUTOSTART, i18n.t(MENU_AUTOSTART), autostart_installed()),
            ]
            # 只有普通权限时才提示提权：提权后才能挪动以管理员运行的程序
            if not winapi.self_elevated():
                items += [("-", None), (MENU_ADMIN, i18n.t(MENU_ADMIN), None)]
            items += [("-", None), (MENU_QUIT, i18n.t(MENU_QUIT), None)]
            return items
        if cmd == "show":
            self.open_settings()
        elif isinstance(cmd, tuple) and cmd[0] == "pick":
            self.dispatch(cmd[1])
        elif isinstance(cmd, tuple) and cmd[0] == "hotkey":
            self._hotkey_action(int(cmd[1]))
        return None

    # ---------------- 快捷动作（托盘 / 全局热键）

    def _foreground_window(self):
        try:
            hwnd = int(winapi.user32.GetForegroundWindow() or 0)
        except Exception:
            return 0
        return hwnd

    def _move_foreground(self, target):
        hwnd = self._foreground_window()
        if not hwnd or hwnd == getattr(self.tray, "hwnd", None):
            return False
        try:
            if not winapi.window_alive(hwnd) or self.engine._pid_of(hwnd) == os.getpid():
                return False
        except Exception:
            return False
        mon = self.engine.pick_monitor(target)
        if not mon:
            return False
        ok = winapi.move_to_workarea(hwnd, mon["work"], True)
        if ok:
            event("快捷动作：当前窗口 → %s" % target)
        return ok

    def _maximize_foreground(self):
        hwnd = self._foreground_window()
        if not hwnd:
            return False
        try:
            if not winapi.window_alive(hwnd) or self.engine._pid_of(hwnd) == os.getpid():
                return False
            r = winapi.window_rect(hwnd)
            if not r:
                return False
            cx, cy = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
            mons = self.engine.get_monitors()
            mon = next((m for m in mons
                        if m["rect"][0] <= cx <= m["rect"][2] and m["rect"][1] <= cy <= m["rect"][3]),
                       None) or self.engine.pick_monitor("primary")
            if not mon:
                return False
            return winapi.move_to_workarea(hwnd, mon["work"], True)
        except Exception:
            return False

    def _hotkey_action(self, hid):
        if hid == 1:
            self._move_foreground("primary")
        elif hid == 2:
            self._move_foreground("secondary")
        elif hid == 3:
            self._maximize_foreground()

    def _pause_for(self, seconds):
        """临时暂停自动定位若干秒，到点自动恢复。"""
        def _set(enabled):
            cfg = dict(self.engine.cfg)
            if cfg.get("enabled") == enabled:
                return
            cfg["enabled"] = enabled
            old = self.engine.cfg
            if save_config(cfg):
                self.engine._push_cfg_history(old)
                self.engine.cfg = cfg
            self.refresh_tip()
        _set(False)
        if self._pause_timer is not None:
            try:
                self._pause_timer.cancel()
            except Exception:
                pass
        t = threading.Timer(max(1, seconds), lambda: _set(True))
        t.daemon = True
        t.start()
        self._pause_timer = t
        event("已暂停自动定位 %d 分钟" % max(1, seconds // 60))

    def dispatch(self, label):
        if label == MENU_SETTINGS:
            self.open_settings()
        elif label == MENU_RESET:
            self.engine.cfg = load_config()
            self.engine.unmovable_exes.clear()
            self.engine.recent.clear()
            self.engine._missing_mon.clear()
            self.engine._no_max.clear()
            self.engine.q.put(("__sweep__", 0, 0.0))
            self.refresh_tip()
            log("配置已重新载入")
        elif label == MENU_CLEAR_MOVED:
            self.engine.clear_user_moved()
            self.engine.q.put(("__sweep__", 0, 0.0))
            log("已清除手动位置记忆，窗口将按规则重新归位")
        elif label.startswith(MENU_FG_PRIMARY):
            self._move_foreground("primary")
        elif label.startswith(MENU_FG_SECONDARY):
            self._move_foreground("secondary")
        elif label.startswith(MENU_FG_MAX):
            self._maximize_foreground()
        elif label == MENU_PAUSE_1H:
            self._pause_for(3600)
        elif label == MENU_UNDO:
            res = self.engine.undo_config()
            log("撤销配置：" + ("成功" if res.get("ok") else str(res.get("error"))))
        elif label == MENU_LOGS:
            self.open_logs()
        elif label == MENU_CHECK_UPDATE:
            self._check_update_manual()
        elif label == MENU_TOGGLE:
            cfg = dict(self.engine.cfg)
            cfg["enabled"] = not cfg.get("enabled", True)
            if save_config(cfg):
                self.engine.cfg = cfg
            self.refresh_tip()
        elif label == MENU_AUTOSTART:
            want = not autostart_installed()
            ok = set_autostart(want)
            if ok:
                # 同步配置里的 autostart：否则托盘关掉后，下次启动 start() 看到
                # 旧值 True 又会把自启装回去
                cfg = dict(self.engine.cfg)
                cfg["autostart"] = want
                if save_config(cfg):
                    self.engine.cfg = cfg
            else:
                log("开机自启设置失败")
            self.refresh_tip()
        elif label == MENU_ADMIN:
            self.restart_as_admin()
        elif label == MENU_QUIT:
            self.shutdown()
        elif label.startswith("AutoPlace "):
            self.open_settings()

    def refresh_tip(self):
        """按当前状态刷新托盘图标与提示：暂停=灰，异常=橙，正常=品牌蓝。"""
        if not self.engine.cfg.get("enabled"):
            self.tray.set_state("paused", i18n.t("AutoPlace 已暂停"))
        elif getattr(self, "_tray_error", ""):
            why = i18n.join_labels(self._tray_error.split("、"))
            self.tray.set_state("error", i18n.t("AutoPlace 异常：%s" % why))
        else:
            self.tray.set_state("running", i18n.t("AutoPlace 运行中"))

    def restart_as_admin(self, from_http=False):
        """发起管理员重启：先起提权实例，再退自己（新实例会等锁，不会降级成值守）。

        从设置页 HTTP 线程调用时不能同步 shutdown（托盘窗口属于主线程），所以延迟退出。
        """
        if not winapi.relaunch_as_admin():
            log("管理员重启失败：UAC 被拒绝，或当前账户不在管理员组")
            return False
        log("已发起管理员重启，旧实例退出")
        if from_http:
            # HTTP 线程不能直接走 shutdown（托盘窗口属于主线程，跨线程 DestroyWindow/
            # PostQuitMessage 都不可靠），延迟后写退出标志、收掉值守再直接结束进程。
            # 新实例启动时会清掉 DISABLED_FLAG 并等单实例锁，不会和旧实例并存。
            threading.Timer(0.8, self._exit_for_restart).start()
        else:
            self.shutdown()
        return True

    def _exit_for_restart(self):
        try:
            _touch(DISABLED_FLAG)
            _kill_stale(_read_pid(DOG_PID))
            self._hb_stop.set()
            self.engine.running = False
        finally:
            os._exit(0)

    def maybe_admin_tip(self):
        """首次以普通权限启动时提示一次：提权程序的窗口挪不动，不是程序坏了。"""
        if winapi.self_elevated() or os.path.exists(ADMIN_TIP_FLAG):
            return
        try:
            self.tray.notify(
                i18n.t("AutoPlace 以普通权限运行"),
                i18n.t("以管理员身份运行的程序（如部分游戏加速器）窗口无法移动。"
                       "右键托盘图标 →「以管理员身份重启」即可。"))
        except Exception:
            pass
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(ADMIN_TIP_FLAG, "w", encoding="utf-8") as f:
                f.write(str(int(time.time())))
        except OSError:
            pass

    def maybe_first_run_guide(self):
        """首次启动引导：没配置过任何规则时提示一次并直接打开设置页。

        默认 default_target=none，新用户什么都不配就看不到任何效果，容易以为坏了。
        老用户（已有规则）只补写标记，不打扰。
        """
        if os.path.exists(GUIDE_FLAG):
            return
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(GUIDE_FLAG, "w", encoding="utf-8") as f:
                f.write(str(int(time.time())))
        except OSError:
            return
        if self.engine.cfg.get("rules"):
            return
        try:
            self.tray.notify(
                i18n.t("AutoPlace 已启动：先配置一个程序吧"),
                i18n.t("默认所有窗口都保持原位。已打开设置页：右栏选程序 → 选屏幕（可选全屏）→ 点「保存并应用」。"))
        except Exception:
            pass
        t = threading.Timer(1.2, self.open_settings)
        t.daemon = True
        t.start()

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
        with self._settings_lock:
            self._open_settings_locked()

    def _open_settings_locked(self):
        # 已有内嵌 WebView2 设置窗口：还原置前即可，点 100 次也只保留一个窗口
        wv = self._settings_wv
        if wv is not None:
            if wv.alive:
                wv.show()
                return
            self._settings_wv = None

        # 之前用浏览器开过的设置页窗口还在：继续复用
        wins = winapi.list_windows()
        self._settings_hwnds &= {int(x["hwnd"]) for x in wins}
        mons = self.engine.get_monitors(force=True)
        mon = self.engine.pick_monitor("secondary") or (mons[0] if mons else None)
        found = [int(x["hwnd"]) for x in wins if self.engine.is_settings_proc(x["pid"])]
        if found:
            # 历史遗留多个窗口时收敛到 1 个
            for extra in found[1:]:
                try:
                    winapi.user32.PostMessageW(extra, 0x0010, 0, 0)   # WM_CLOSE
                except Exception:
                    pass
            hwnd = found[0]
            self._settings_hwnds.add(hwnd)
            self.engine.ignore_hwnds.add(hwnd)
            if mon:
                # 直接最大化到副屏工作区（视觉上铺满整屏），而不是普通尺寸恰好贴边
                winapi.move_to_workarea(hwnd, mon["work"], True)
            else:
                winapi.user32.ShowWindow(hwnd, 9)   # SW_RESTORE
            try:
                winapi.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
            self._settings_launching = False
            return

        # 上一次启动的窗口还没出来：直接忽略这次点击，等它冒出来
        if self._settings_launching:
            return

        try:
            self.server.start()
        except Exception as e:
            log(f"设置服务启动失败：{e!r}")
            return

        url = self.server.url + "?token=" + self.server.token
        if self._start_embedded_settings(url, mon):
            return
        self._open_settings_browser(url, mon)

    def _start_embedded_settings(self, url, mon):
        """优先用内嵌 WebView2 打开设置页；不可用时返回 False 走浏览器。"""
        if self._embedded_settings_failed or not webview2.available():
            return False
        work = mon["work"] if mon else None
        try:
            wv = webview2.SettingsWindow(
                url, work=work,
                user_data_dir=os.path.join(DATA_DIR, "webview2"),
                icon_path=os.path.join(BASE, "icon.ico"),
                on_created=self._on_embedded_created,
                on_error=lambda reason: self._on_embedded_error(reason, mon),
                on_closed=self._on_embedded_closed)
            self._settings_wv = wv
            wv.start()
        except Exception as e:
            self._settings_wv = None
            log(f"内嵌设置窗口启动失败：{e!r}")
            return False
        return True

    def _on_embedded_created(self, hwnd):
        # 自己的设置窗口不能被规则引擎当成普通窗口挪走
        self.engine.ignore_hwnds.add(hwnd)
        self._settings_hwnds.add(hwnd)

    def _on_embedded_closed(self, hwnd):
        wv = self._settings_wv
        if wv is not None and wv.hwnd == hwnd:
            self._settings_wv = None
        self.engine.ignore_hwnds.discard(hwnd)
        self._settings_hwnds.discard(hwnd)

    def _on_embedded_error(self, reason, mon):
        # 内嵌失败（缺运行库/初始化超时等）→ 本次运行退回家浏览器方式
        log(f"内嵌 WebView2 不可用，改用浏览器打开设置页：{reason}")
        self._embedded_settings_failed = True

        def fallback():
            with self._settings_lock:
                if self._settings_wv is not None and self._settings_wv.alive:
                    return
                try:
                    self.server.start()
                except Exception:
                    return
                self._open_settings_browser(
                    self.server.url + "?token=" + self.server.token, mon)

        threading.Thread(target=fallback, daemon=True).start()

    def _open_settings_browser(self, url, mon):
        """旧方式：用系统 Edge/Chrome 的 --app 窗口打开设置页（无 WebView2 时兜底）。"""
        if self._settings_launching:
            return
        browser = find_browser()
        if not browser:
            log("未找到 Edge/Chrome，请手动打开 " + url)
            return

        l, t, r, b = mon["work"] if mon else (0, 0, 1200, 800)
        w, h = r - l, b - t

        before = {w["hwnd"] for w in winapi.list_windows()
                  if w["exe"].lower() == os.path.basename(browser).lower()}
        profile_dir = os.path.join(DATA_DIR, "browser")   # 放 LOCALAPPDATA，别脏化项目目录
        # 关闭会话恢复：否则 profile 初始化时可能额外弹一个恢复页，
        # 看起来像「主屏一个页面、副屏一个页面」。
        settings_alive = any(self.engine.is_settings_proc(w["pid"])
                             for w in winapi.list_windows())
        if not settings_alive:
            try:
                default_dir = os.path.join(profile_dir, "Default")
                os.makedirs(default_dir, exist_ok=True)
                pref_file = os.path.join(default_dir, "Preferences")
                prefs = {}
                if os.path.exists(pref_file):
                    try:
                        with open(pref_file, encoding="utf-8") as f:
                            prefs = json.load(f)
                    except Exception:
                        prefs = {}
                prefs.setdefault("session", {})["restore_on_startup"] = 5
                prefs.setdefault("profile", {}).update({
                    "exit_type": "Normal", "exited_cleanly": True})
                with open(pref_file, "w", encoding="utf-8") as f:
                    json.dump(prefs, f, ensure_ascii=False)
                sessions = os.path.join(default_dir, "Sessions")
                if os.path.isdir(sessions):
                    import shutil
                    shutil.rmtree(sessions, ignore_errors=True)
            except Exception as e:
                log(f"清理设置页会话状态失败：{e!r}")
        work = mon["work"] if mon else None
        self._settings_launching = True
        try:
            subprocess.Popen([
                browser,
                f"--app={url}",
                f"--user-data-dir={profile_dir}",   # 独立 profile，避免被用户窗口位置记忆覆盖
                f"--window-position={l},{t}",
                f"--window-size={w},{h}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-session-crashed-bubble",
                "--disable-sync",
                "--disable-features=Translate,msSyncPromo,SigninPromo",
                "--disable-background-networking",
            ], cwd=BASE)
        except Exception as e:
            self._settings_launching = False
            log(f"打开浏览器失败：{e!r}")
            return

        # 现有浏览器进程开着、或 profile 首次初始化时，命令行位置参数可能失效，
        # 首次初始化 profile 可能十多秒才出窗口，给足 20 秒。
        # 只认带独立 profile 标记的窗口，不抢同时新开的普通浏览器窗口。
        def place():
            try:
                for _ in range(200):
                    time.sleep(0.1)
                    for x in winapi.list_windows():
                        if x["exe"].lower() != os.path.basename(browser).lower():
                            continue
                        if x["hwnd"] in before or x["hwnd"] in self._settings_hwnds:
                            continue
                        if not self.engine.is_settings_proc(x["pid"]):
                            continue
                        self._settings_hwnds.add(x["hwnd"])
                        self.engine.ignore_hwnds.add(x["hwnd"])
                        self._settings_launching = False
                        if work:
                            winapi.move_to_workarea(x["hwnd"], work, True)
                        try:
                            # 只是抢一次前台焦点，不置顶；避免被其他最大化窗口盖住
                            winapi.user32.SetForegroundWindow(x["hwnd"])
                        except Exception:
                            pass
            finally:
                self._settings_launching = False
        threading.Thread(target=place, daemon=True).start()

    # ---------------- 生命周期

    def start(self):
        self.engine.start_worker()
        errs = []
        if not self.hook.install():
            log("窗口事件钩子安装失败，自动定位可能不生效")
            errs.append("窗口事件监听失败")
        if not self.move_hook.install():
            log("用户拖动钩子安装失败，手动拖走的窗口可能被拉回")
            errs.append("拖动监听失败")
        self._tray_error = "、".join(errs)
        if self.engine.cfg.get("autostart", False):
            # 幂等刷新，保证自启命令跟当前启动方式一致；后台做，不拖慢启动
            threading.Thread(target=set_autostart, args=(True,), daemon=True,
                             name="autoplace-autostart-sync").start()
        else:
            _refresh_task_cache_async()   # 预热计划任务状态，右键菜单不再同步查
        if "--debug" not in sys.argv and "--no-watchdog" not in sys.argv:
            self.start_keepalive()
        self.refresh_tip()
        self.maybe_admin_tip()
        self.maybe_first_run_guide()
        self.start_update_check()
        log("AutoPlace 已启动")
        self.tray.run()

    # ---------------- 更新检查

    def _update_available(self, info):
        return bool(info and info.get("latest") and is_newer_version(info["latest"], APP_VERSION))

    def _notify(self, title, text):
        try:
            self.tray.notify(i18n.t(title), i18n.t(text))
        except Exception:
            pass

    def start_update_check(self, delay=6):
        """启动后后台查一次 GitHub 最新 Release，有新版本只提示一次。"""
        def _run():
            time.sleep(delay)
            info = check_update() or {}
            latest = str(info.get("latest") or "")
            if not latest or not is_newer_version(latest, APP_VERSION) or info.get("notified") == latest:
                return
            event("发现新版本 v%s（当前 v%s）" % (latest, APP_VERSION))
            mark_update_notified(latest)
            self._notify("AutoPlace 有新版本 v%s" % latest,
                         "当前 v%s。右键托盘图标 →「检查更新」打开下载页。" % APP_VERSION)
        threading.Thread(target=_run, name="autoplace-update", daemon=True).start()

    def _check_update_manual(self):
        """托盘「检查更新」：绕过缓存立即查询；有新版本直接打开下载页。"""
        def _run():
            info = check_update(force=True)
            if info is None:
                self._notify("检查更新失败", "网络不可用或 GitHub 无法访问，请稍后再试。")
                return
            if self._update_available(info):
                mark_update_notified(info["latest"])
                self._notify("发现新版本 v%s" % info["latest"],
                             "当前 v%s，正在打开下载页。" % APP_VERSION)
                try:
                    webbrowser.open(info.get("url") or RELEASE_LATEST_URL)
                except Exception:
                    pass
            else:
                self._notify("已是最新版本", "当前 v%s（最新 v%s）。" % (APP_VERSION, info.get("latest") or "?"))
        threading.Thread(target=_run, name="autoplace-update-manual", daemon=True).start()

    def _close_embedded_settings(self):
        wv = self._settings_wv
        if wv is not None:
            try:
                wv.close()
            except Exception:
                pass
            self._settings_wv = None

    def shutdown(self):
        self.stop_keepalive(disabled=True)
        self.engine.running = False
        for h in (self.hook, self.move_hook):
            try:
                h.uninstall()
            except Exception:
                pass
        try:
            self.tray.unregister_hotkeys(self.hotkeys)
        except Exception:
            pass
        self._close_embedded_settings()
        try:
            self.server.stop()
        except Exception:
            pass
        self.tray.quit()

    def quit_silently(self):
        # 注意：这里不写 disabled.flag —— 崩溃或异常退出时看护应当把它拉回来
        self._hb_stop.set()
        self.engine.running = False
        try:
            self.tray.unregister_hotkeys(self.hotkeys)
        except Exception:
            pass
        for h in (self.hook, self.move_hook):
            try:
                h.uninstall()
            except Exception:
                pass
        self._close_embedded_settings()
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

    def thread_hook(args):
        try:
            name = getattr(getattr(args, "thread", None), "name", "?")
            event(f"线程崩溃 {name}：{args.exc_value!r}")
        except Exception:
            pass
    threading.excepthook = thread_hook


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


def release_standby():
    """接管成活跃进程后释放值守锁，否则之后拉起的值守进程都拿不到锁。"""
    global _standby_mutex
    if _standby_mutex:
        try:
            k32 = ctypes.WinDLL("kernel32")
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle(ctypes.c_void_p(_standby_mutex))
        except Exception:
            pass
        _standby_mutex = None


def run_standby():
    """值守：只盯活跃进程，发现它没了就原位接管 —— 自己变成活跃进程。

    不靠"再开一个进程"，所以在禁止创建子进程的环境里也能复活。
    """
    if not acquire_standby():
        return 0
    try:
        data = _read_config_file(CONFIG_FILE)
        if isinstance(data, dict):
            i18n.set_language(data.get("language"))
    except Exception:
        pass
    event("值守进程启动 pid=%d" % os.getpid())
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(DOG_PID, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    _touch(ALIVE_DOG)
    last_hb = None
    stale_since = None
    last_loop = time.monotonic()

    while True:
        if os.path.exists(DISABLED_FLAG):
            event("值守看到退出标志，结束")
            return 0
        _touch(ALIVE_DOG)

        now_m = time.monotonic()
        pid = _read_pid(MAIN_PID)
        alive = pid_alive(pid)
        raw_hb = _read_tick(ALIVE_MAIN)
        hb = max(0.0, (winapi.ticks_ms() - raw_hb) / 1000.0) if raw_hb else 1e9
        if now_m - last_loop > GUARD_SEC * 2 + 5:
            # 刚从休眠/挂起恢复：本轮只重置基线，不把正常主进程当卡死
            stale_since = None
            last_hb = raw_hb
            last_loop = now_m
            time.sleep(GUARD_SEC)
            continue
        last_loop = now_m
        if raw_hb != last_hb:
            last_hb = raw_hb
            stale_since = None
        elif stale_since is None:
            stale_since = now_m
        hb_stale = stale_since is not None and (now_m - stale_since) > HEARTBEAT_SEC * 4
        if not alive or hb_stale:
            why = "已退出" if not alive else f"心跳停止 {int(hb)}s"
            event(f"活跃进程 {pid} {why}，准备接管")
            if alive:
                # 主进程还活着但心跳停了：多半卡死，单实例锁被它占着，
                # 不先结束它，acquire_single_instance 永远失败。
                event(f"活跃进程 {pid} 仍存活但心跳停止，结束它并接管")
                _kill_stale(pid)
                time.sleep(0.5)
            got = acquire_single_instance()
            if not got and alive:
                for _ in range(10):
                    time.sleep(0.3)
                    if acquire_single_instance():
                        got = True
                        break
            if got:
                release_standby()   # 交出值守锁，新活跃进程才能再拉起值守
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
    if "--version" in sys.argv:
        try:
            print("AutoPlace " + APP_VERSION)
        except Exception:
            pass
        return 0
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
    if "--install-autostart" in sys.argv or "--install" in sys.argv:
        sys.exit(_autostart_cli(True))
    if "--uninstall-autostart" in sys.argv or "--uninstall" in sys.argv:
        sys.exit(_autostart_cli(False))

    winapi.enable_dpi_awareness()
    _install_crash_hook()

    if "--standby" in sys.argv:
        return run_standby()
    return run_active(revived="--revived" in sys.argv)


if __name__ == "__main__":
    main()
