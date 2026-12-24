"""应用扫描：把本机能找到的软件列出来，供用户配置主屏/副屏。

四个来源（全部零依赖）：
1. 正在运行的窗口 —— 最准，能拿到真实 exe 路径
2. 开始菜单 .lnk —— COM IShellLink 解析；失败再用手写二进制解析兜底
3. 注册表 Uninstall —— 只保留像"能开窗口的应用"的项，安装包/运行库全部过滤
4. shell:AppsFolder —— Windows「所有应用」列表，覆盖最广（Win32 + 商店应用）

绿色免安装软件（既没快捷方式、当前也没运行）扫不到，这是 Windows 本身的限制。
"""

import ctypes
import os
import re
import winreg
from ctypes import byref, c_void_p, POINTER
from pathlib import Path

import winapi

ole32 = ctypes.WinDLL("ole32")
shlwapi = ctypes.WinDLL("shlwapi")
ole32.CoInitializeEx.argtypes = [c_void_p, ctypes.c_ulong]
ole32.CoCreateInstance.argtypes = [POINTER(winapi.GUID), c_void_p, ctypes.c_ulong,
                                   POINTER(winapi.GUID), POINTER(c_void_p)]
ole32.CoCreateInstance.restype = ctypes.c_long
ole32.CoUninitialize.argtypes = []
shell32 = ctypes.WinDLL("shell32")
shell32.SHParseDisplayName.argtypes = [ctypes.c_wchar_p, c_void_p, POINTER(c_void_p),
                                       ctypes.c_ulong, POINTER(ctypes.c_ulong)]
shell32.SHParseDisplayName.restype = ctypes.c_long
shell32.SHGetDesktopFolder.argtypes = [POINTER(c_void_p)]
shell32.SHGetDesktopFolder.restype = ctypes.c_long
shlwapi.StrRetToBufW.argtypes = [c_void_p, c_void_p, ctypes.c_wchar_p, ctypes.c_uint]
shlwapi.StrRetToBufW.restype = ctypes.c_long
ole32.CoTaskMemFree.argtypes = [c_void_p]

CLSCTX_INPROC_SERVER = 0x1
COINIT_APARTMENTTHREADED = 0x2
STGM_READ = 0x0
SLGP_RAWPATH = 0x4


def _guid(d1, d2, d3, b):
    g = winapi.GUID()
    g.Data1 = d1
    g.Data2 = d2
    g.Data3 = d3
    for i, x in enumerate(b):
        g.Data4[i] = x
    return g


CLSID_ShellLink = _guid(0x00021401, 0x0000, 0x0000,
                        (0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46))
IID_IShellLinkW = _guid(0x000214F9, 0x0000, 0x0000,
                        (0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46))
IID_IPersistFile = _guid(0x0000010b, 0x0000, 0x0000,
                         (0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46))
IID_IShellFolder = _guid(0x000214E6, 0x0000, 0x0000,
                         (0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46))

SHCONTF_FOLDERS = 0x20
SHCONTF_NONFOLDERS = 0x40

# UWP/商店应用的规则键前缀（与 autoplace.py 保持一致）
UWP_PREFIX = "uwp:"
SHGDN_NORMAL = 0x0000
SHGDN_FORPARSING = 0x8000
# IShellFolder vtable 下标（含 IUnknown 三个）
ISF_BINDTOOBJECT = 5
ISF_ENUMOBJECTS = 4
ISF_GETDISPLAYNAMEOF = 11
# IEnumIDList vtable 下标
IENUM_NEXT = 3


class _StrretUnion(ctypes.Union):
    _fields_ = [
        ("pOleStr", POINTER(ctypes.c_wchar)),
        ("uOffset", ctypes.c_uint),
        ("cStr", ctypes.c_char * 260),
    ]


class STRRET(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("uType", ctypes.c_uint), ("u", _StrretUnion)]


def _vt(p, index, restype, *argtypes):
    """取 COM 接口第 index 个 vtable 函数。"""
    vtbl = ctypes.cast(p, POINTER(POINTER(c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return proto(vtbl[index])

START_MENU_DIRS = [
    Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
    Path(os.environ.get("ProgramData", "")) / "Microsoft/Windows/Start Menu/Programs",
]

UNINSTALL_KEYS = [
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
]

# 明显不是「用户想定位窗口」的项
SKIP_WORDS = (
    "uninstall", "卸载", "readme", "read me", "help", "帮助", "文档",
    "documentation", "release notes", "更新日志", "license", "许可",
    "changelog", "修复", "repair", "website", "官网",
    "command prompt", "命令提示符", "powershell", "system information", "系统信息",
    "administrative tools", "管理工具", "control panel", "控制面板",
    "runtime", "运行库", "redistributable", "prerequisites", "prerequisite",
    "installer", "安装程序", "sdk", ".net", "visual c++", "chipset",
    "驱动", "driver", "update", "更新程序",
    # 后台服务 / 辅助组件 / 系统壳：几乎不会有用户想摆位置的窗口
    "service", "后台服务", "daemon", "crash handler", "crashhandler",
    "telemetry", "诊断", "diagnostic", "组件", "component", "broker",
    "sandbox", "webview", "codec", "编码器", "字体", "font",
    "补丁", "patch", "hotfix", "toolbar", "插件", "add-on", "addon",
    "antimalware", "defender", "资源包", "resource pack",
)

# 安装包 / 运行库 / 卸载器 / 后台进程的可执行文件名特征
SKIP_EXE_WORDS = (
    "setup", "install", "inststub", "redist", "prereq", "uninst",
    "updater", "update", "vcredist", "vc_redist", "wusa", "msiexec",
    "svc", "service", "daemon", "crash", "telemetry", "broker",
    "sandbox", "helper", "patch", "hotfix", "regsvr", "unpack",
    "diagnostic",
)

# 注册表里标志为「系统组件 / 补丁 / 子安装项」的键，没有独立可启动窗口
UNINSTALL_SKIP_FLAGS = ("SystemComponent", "NoDisplay")


_re_exe_u16 = re.compile(rb"(?:[A-Za-z]:\\|\\\\[^\x00]{1,40}\\)(?:[^\x00]{1,240}?)\.(?:exe|EXE)")
_re_exe_ansi = re.compile(rb"(?:[A-Za-z]:\\)(?:[\x20-\x7e]{1,240}?)\.(?:exe|EXE)")


# ---------------------------------------------------------------- .lnk 解析

def _resolve_via_com(lnk_path):
    """用 COM IShellLink + IPersistFile 读目标路径。

    兼容 IDList 型快捷方式（开始菜单里绝大多数是这种），二进制解析读不到。
    """
    punk = c_void_p()
    hr = ole32.CoCreateInstance(byref(CLSID_ShellLink), None, CLSCTX_INPROC_SERVER,
                                byref(IID_IShellLinkW), byref(punk))
    if hr != 0 or not punk:
        return ""
    ppf = c_void_p()
    try:
        query = _vt(punk, 0, ctypes.c_long, POINTER(winapi.GUID), POINTER(c_void_p))
        if query(punk, byref(IID_IPersistFile), byref(ppf)) != 0 or not ppf:
            return ""

        load = _vt(ppf, 5, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_ulong)
        if load(ppf, str(lnk_path), STGM_READ) != 0:
            return ""

        buf = ctypes.create_unicode_buffer(winapi.MAX_PATH * 2)
        getpath = _vt(punk, 3, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_int,
                      c_void_p, ctypes.c_ulong)
        if getpath(punk, buf, len(buf), None, SLGP_RAWPATH) != 0:
            return ""
        return buf.value
    except Exception:
        return ""
    finally:
        try:
            release = _vt(ppf, 2, ctypes.c_ulong) if ppf else None
            if release:
                release(ppf)
        except Exception:
            pass
        try:
            release2 = _vt(punk, 2, ctypes.c_ulong)
            release2(punk)
        except Exception:
            pass


def _read_lnk_target(lnk_path):
    """优先 COM，失败退回手写二进制解析。"""
    p = _resolve_via_com(lnk_path)
    if p and os.path.isabs(p):
        return p
    return _read_lnk_binary(lnk_path)


def _read_lnk_binary(lnk_path):
    """手写解析 Shell Link，返回目标路径。

    先走标准 LinkInfo.LocalBasePath(Unicode)，失败再全文扫 exe 路径字面量。
    两种都失败返回空串——这类通常是指向 UWP 应用的快捷方式。
    """
    try:
        data = Path(lnk_path).read_bytes()
    except OSError:
        return ""
    if len(data) < 0x4C or data[:4] != b"L\x00\x00\x00":
        return ""

    try:
        header_flags = int.from_bytes(data[0x14:0x18], "little")
        has_link_info = bool(header_flags & 0x1)
        if has_link_info:
            base = 0x4C
            li_size = int.from_bytes(data[base:base + 4], "little")
            li_header = int.from_bytes(data[base + 4:base + 8], "little")
            li_flags = int.from_bytes(data[base + 8:base + 12], "little")
            if li_size and base + li_size <= len(data) + 8:
                local_off = int.from_bytes(data[base + 16:base + 20], "little")
                suffix_off = int.from_bytes(data[base + 24:base + 28], "little")
                uni_local = 0
                uni_suffix = 0
                if li_header >= 0x24:
                    uni_local = int.from_bytes(data[base + 28:base + 32], "little")
                    uni_suffix = int.from_bytes(data[base + 32:base + 36], "little")

                if li_flags & 0x1:
                    path = ""
                    if uni_local:
                        path = _cstr_utf16(data, base + uni_local)
                    if not path and local_off:
                        path = _cstr_ansi(data, base + local_off)
                    if path:
                        if uni_suffix:
                            path += _cstr_utf16(data, base + uni_suffix)
                        elif suffix_off:
                            path += _cstr_ansi(data, base + suffix_off)
                        if path.lower().endswith((".exe", ".com", ".bat")):
                            return path
    except Exception:
        pass

    # 兜底：全文扫
    for m in _re_exe_u16.finditer(data):
        try:
            cand = m.group(0).decode("utf-16-le", "ignore")
            if os.path.isabs(cand):
                return cand
        except Exception:
            continue
    for m in _re_exe_ansi.finditer(data):
        try:
            cand = m.group(0).decode("mbcs", "ignore")
            if os.path.isabs(cand):
                return cand
        except Exception:
            continue
    return ""


def _cstr_ansi(data, start):
    end = data.find(b"\x00", start)
    if end < 0:
        return ""
    try:
        return data[start:end].decode("mbcs", "ignore")
    except Exception:
        return ""


def _cstr_utf16(data, start):
    i = start
    out = []
    while i + 1 < len(data):
        ch = data[i:i + 2]
        if ch == b"\x00\x00":
            break
        out.append(ch)
        i += 2
    try:
        return b"".join(out).decode("utf-16-le", "ignore")
    except Exception:
        return ""


# ---------------------------------------------------------------- 各来源

def from_running_windows():
    out = []
    for w in winapi.list_windows(exclude_pids=[os.getpid()]):
        if not w["exe"] or not w["path"]:
            continue
        if _should_skip_path(w["path"]):
            continue
        out.append({
            "exe": w["exe"].lower(),
            "name": _pretty_from_exe(w["exe"]),
            "path": w["path"],
            "running": True,
            "source": "running",
        })
    return out


def from_start_menu():
    out = []
    seen_files = set()
    for d in START_MENU_DIRS:
        if not d.is_dir():
            continue
        for lnk in d.rglob("*.lnk"):
            key = str(lnk).lower()
            if key in seen_files:
                continue
            seen_files.add(key)
            if _should_skip(lnk.stem):
                continue
            target = _read_lnk_target(lnk)
            if not target:
                continue
            lp = target.lower()
            if not lp.endswith(".exe"):
                continue
            if _should_skip_path(target):
                continue
            if not os.path.exists(target):
                continue
            out.append({
                "exe": os.path.basename(target).lower(),
                "name": lnk.stem.strip(),
                "path": target,
                "running": False,
                "source": "startmenu",
            })
    return out


def from_uninstall_registry():
    out = []
    for hive, sub in UNINSTALL_KEYS:
        try:
            root = winreg.OpenKey(hive, sub)
        except OSError:
            continue
        with root:
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(root, name) as k:
                        # 系统组件 / 补丁 / 子安装项没有独立可启动窗口
                        skip_entry = False
                        for flag in UNINSTALL_SKIP_FLAGS:
                            try:
                                if winreg.QueryValueEx(k, flag)[0] == 1:
                                    skip_entry = True
                                    break
                            except OSError:
                                pass
                        if skip_entry:
                            continue
                        try:
                            display = winreg.QueryValueEx(k, "DisplayName")[0]
                        except OSError:
                            continue
                        try:
                            icon = winreg.QueryValueEx(k, "DisplayIcon")[0]
                        except OSError:
                            continue
                except OSError:
                    continue
                if not icon:
                    continue
                path = icon.split(",")[0].strip().strip('"')
                if not path.lower().endswith(".exe"):
                    continue
                if not os.path.exists(path):
                    continue
                if _should_skip(display) or _should_skip_path(path):
                    continue
                out.append({
                    "exe": os.path.basename(path).lower(),
                    "name": display.strip(),
                    "path": path,
                    "running": False,
                    "source": "registry",
                })
    return out


# ---------------------------------------------------------------- AppsFolder

def _display_name(getname, psf, item, flags):
    sr = STRRET()
    if getname(psf, item, flags, byref(sr)) != 0:
        return ""
    buf = ctypes.create_unicode_buffer(512)
    if shlwapi.StrRetToBufW(byref(sr), item, buf, 512) != 0:
        return ""
    return buf.value


def from_apps_folder():
    """枚举 shell:AppsFolder —— Windows「所有应用」列表，覆盖 Win32 + 商店应用。

    每一项的 parsing name：Win32 应用是 exe 完整路径；UWP/打包应用是不含包族名
    的 AppID（如 ai.elementlabs.lmstudio），拿不到真实 exe 路径，这里跳过 ——
    UWP 窗口的匹配由 autoplace 在运行时按 AUMID 处理。

    vtable 下标是这套接口最容易踩的坑：IShellFolder 的方法是
    BindToObject=5、EnumObjects=4、GetDisplayNameOf=11（不是 6/9）。
    """
    out = []
    pidl = c_void_p()
    if shell32.SHParseDisplayName("shell:AppsFolder", None, byref(pidl), 0, None) != 0 \
            or not pidl:
        return out

    desktop = c_void_p()
    psf = c_void_p()
    penum = c_void_p()
    try:
        if shell32.SHGetDesktopFolder(byref(desktop)) != 0 or not desktop:
            return out
        bind = _vt(desktop, ISF_BINDTOOBJECT, ctypes.c_long, c_void_p, c_void_p,
                   POINTER(winapi.GUID), POINTER(c_void_p))
        if bind(desktop, pidl, None, byref(IID_IShellFolder), byref(psf)) != 0 or not psf:
            return out
        enum = _vt(psf, ISF_ENUMOBJECTS, ctypes.c_long, c_void_p, ctypes.c_uint,
                   POINTER(c_void_p))
        if enum(psf, None, SHCONTF_FOLDERS | SHCONTF_NONFOLDERS, byref(penum)) != 0 \
                or not penum:
            return out

        nextp = _vt(penum, IENUM_NEXT, ctypes.c_long, ctypes.c_ulong,
                    POINTER(c_void_p), POINTER(ctypes.c_ulong))
        getname = _vt(psf, ISF_GETDISPLAYNAMEOF, ctypes.c_long, c_void_p, ctypes.c_uint,
                      POINTER(STRRET))
        while True:
            item = c_void_p()
            got = ctypes.c_ulong(0)
            if nextp(penum, 1, byref(item), byref(got)) != 0 or not got.value or not item:
                break
            try:
                parsing = _display_name(getname, psf, item, SHGDN_FORPARSING)
                display = _display_name(getname, psf, item, SHGDN_NORMAL)
            except Exception:
                parsing, display = "", ""
            finally:
                ole32.CoTaskMemFree(item)

            if not parsing:
                continue
            pl = parsing.lower()
            if pl.endswith(".exe"):
                key = os.path.basename(pl)
            else:
                # UWP/打包应用：parsing name 是 AUMID（形如
                # Microsoft.WindowsCalculator_8wekyb3d8bbwe!App，可能带
                # shell:AppsFolder\ 前缀）。用 uwp: 前缀作规则键，
                # 运行时按窗口的 PKEY_AppUserModel_ID 匹配。
                aumid = parsing.replace("/", "\\").rsplit("\\", 1)[-1].strip()
                if "!" not in aumid:
                    continue
                key = UWP_PREFIX + aumid.lower()
                parsing_for_path = ""
            if _should_skip(display):
                continue
            if pl.endswith(".exe"):
                if _should_skip_path(parsing):
                    continue
                path_val = parsing
            else:
                path_val = parsing
            out.append({
                "exe": key,
                "name": (display or key).strip(),
                "path": path_val,
                "running": False,
                "source": "apps",
            })
    except Exception:
        return out
    finally:
        for p in (penum, psf, desktop):
            if p:
                try:
                    _vt(p, 2, ctypes.c_ulong)(p)     # Release
                except Exception:
                    pass
        ole32.CoTaskMemFree(pidl)
    return out


# ---------------------------------------------------------------- 合并
def _pretty_from_exe(exe_name):
    stem = exe_name.rsplit(".", 1)[0]
    return stem.replace("_", " ").replace("-", " ").strip().title()


def _should_skip(name):
    low = (name or "").lower()
    return any(w in low for w in SKIP_WORDS)


def _should_skip_path(path):
    low = path.lower()
    if any(k in low for k in ("\\windows\\", "\\windowsapps\\", "\\$",
                              "\\installer\\", "\\temp\\", "uninst")):
        return True
    base = low.rsplit("\\", 1)[-1]
    if base.endswith(("rundll32.exe", "msiexec.exe", "cmd.exe", "powershell.exe",
                      "conhost.exe", "wscript.exe", "cscript.exe", "python.exe",
                      "pythonw.exe", "java.exe", "javaw.exe", "explorer.exe",
                      "git-bash.exe", "bash.exe", "wsl.exe", "pwsh.exe")):
        return True
    stem = base.rsplit(".", 1)[0]
    if any(w in stem for w in SKIP_EXE_WORDS):
        return True
    return False


def scan_all():
    """合并四个来源，按 exe 去重。

    去重优先级：running > startmenu > registry > apps（名字取更完整的那个）。
    返回按「运行中优先、名称排序」的列表。
    """
    priority = {"running": 0, "startmenu": 1, "registry": 2, "apps": 3}
    merged = {}

    try:
        ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    except Exception:
        pass

    try:
        sources = (from_running_windows() + from_start_menu()
                   + from_uninstall_registry() + from_apps_folder())
        for item in sources:
            key = item["exe"]
            old = merged.get(key)
            if old is None:
                merged[key] = item
                continue
            if priority[item["source"]] < priority[old["source"]]:
                item["name"] = old["name"] if len(old["name"]) > len(item["name"]) else item["name"]
                item["running"] = old["running"] or item["running"]
                merged[key] = item
            else:
                if len(item["name"]) > len(old["name"]):
                    old["name"] = item["name"]
                old["running"] = old["running"] or item["running"]
    finally:
        try:
            ole32.CoUninitialize()
        except Exception:
            pass

    items = list(merged.values())
    items.sort(key=lambda x: (not x["running"], x["name"].lower()))
    return items


def monitor_summary():
    """给界面用的显示器描述，全部取自实时 API。

    width/height 是屏幕真实分辨率（rcMonitor），不是扣掉任务栏的工作区。
    work_width/work_height 单独给出，设置页铺满用的是工作区。
    """
    out = []
    for m in winapi.list_monitors():
        out.append({
            "index": m["index"],
            "primary": m["primary"],
            "width": m["w"],
            "height": m["h"],
            "work_width": m["ww"],
            "work_height": m["wh"],
            "device": m["device"],
            "label": f"{'主屏' if m['primary'] else '副屏'} {m['w']}×{m['h']}",
        })
    return out


if __name__ == "__main__":
    print("=== 显示器 ===")
    for m in monitor_summary():
        print(" ", m["label"], m["device"], f"({m['width']}x{m['height']})")
    apps = scan_all()
    print(f"=== 应用 {len(apps)} 个 ===")
    for a in apps[:50]:
        flag = "[运行中]" if a["running"] else ""
        print(f"  {a['name'][:40]:42s} {a['exe'][:30]:32s} {a['source']:10s} {flag}")
