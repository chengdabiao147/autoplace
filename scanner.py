"""应用扫描：把本机能找到的软件列出来，供用户配置主屏/副屏。

七个来源（全部零依赖）：
1. 正在运行的窗口 —— 最准，能拿到真实 exe 路径
2. 开始菜单 .lnk —— COM IShellLink 解析；失败再用手写二进制解析兜底
3. 注册表 Uninstall —— 只保留像"能开窗口的应用"的项，安装包/运行库全部过滤
4. shell:AppsFolder —— Windows「所有应用」列表，覆盖最广（Win32 + 商店应用）
5. 桌面快捷方式（当前用户 + 公共桌面）—— 只把快捷方式放在桌面的绿色软件靠这个
6. Program Files / Program Files (x86) 浅层扫描 —— 只挑目录名与主程序同名的 exe，
   作为兜底，避免把安装目录里成百上千个辅助程序全倒出来
7. 非系统盘（D:、E: 等固定盘）浅层扫描 —— 绿色免安装软件常整个放在 D:\\xxx，
   盘根下 2 层按主程序启发式挑；盘上的 Program Files 目录也一并扫

绿色免安装软件若不在其他盘、不在桌面、既没快捷方式、当前也没运行，仍扫不到
（Windows 本身的限制）。设置页「添加程序 / 添加文件夹」会把路径记进配置
scan_dirs，由第八个来源 from_custom_dirs 手动兜底。
"""

import ctypes
import os
import re
import string
import winreg
from ctypes import POINTER, byref, c_void_p
from pathlib import Path

import i18n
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

# 桌面快捷方式：用户桌面 + 公共桌面
DESKTOP_DIRS = [
    Path(os.environ.get("USERPROFILE", "")) / "Desktop",
    Path(os.environ.get("PUBLIC", "")) / "Desktop",
]

# Program Files 扫描时直接跳过的系统/运行库目录（这些不是用户要摆窗口的应用）
PF_SKIP_DIR_WORDS = (
    "common files", "windows", "microsoft", "dotnet", "installshield",
    "uninstall", "reference assemblies", "msbuild", "internet explorer",
    "hyper-v", "wsl", "ruxim", "nortoninstaller", "modifiablewindowsapps",
    "windowsapps",
)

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
    "diagnostic", "wizard", "reporter", "report", "sysinfo",
    "sharetarget", "createdump", "renamer",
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


def from_desktop():
    """桌面快捷方式（用户桌面 + 公共桌面），以及直接放在桌面上的 exe。

    不少绿色软件只往桌面丢一个 .lnk，开始菜单和注册表里都没有，这里能补上。
    """
    out = []
    seen = set()
    for d in DESKTOP_DIRS:
        if not d.is_dir():
            continue
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for f in entries:
            key = str(f).lower()
            if key in seen or not f.is_file():
                continue
            seen.add(key)
            suffix = f.suffix.lower()
            if suffix == ".lnk":
                if _should_skip(f.stem):
                    continue
                target = _read_lnk_target(f)
                if not target or not target.lower().endswith(".exe"):
                    continue
                if _should_skip_path(target) or not os.path.exists(target):
                    continue
                out.append({
                    "exe": os.path.basename(target).lower(),
                    "name": f.stem.strip(),
                    "path": target,
                    "running": False,
                    "source": "desktop",
                })
            elif suffix == ".exe":
                target = str(f)
                if _should_skip(f.stem) or _should_skip_path(target):
                    continue
                out.append({
                    "exe": f.name.lower(),
                    "name": _pretty_from_exe(f.name),
                    "path": target,
                    "running": False,
                    "source": "desktop",
                })
    return out


def _norm_app_name(name):
    """归一化应用/目录名：去掉大小写、空格、符号，只留字母数字和汉字。"""
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (name or "").lower())


def pick_main_exes(folder_name, exe_names):
    """从某个目录的文件名里挑出「看起来是主程序」的那些 exe。

    判定（归一化后互相包含即可）：exe 去扩展名与目录名相同/以目录名开头
    （MediaPlayer\\MediaPlayer64.exe）、目录名以 exe 名开头（video\\VideoTool.exe）、
    或以 exe 名结尾（MySuite\\suite.exe）。安装目录里成堆的 helper / hook /
    updater 名字对不上目录名，自然被筛掉。
    """
    folder = _norm_app_name(folder_name)
    if not folder:
        return []
    out = []
    for n in exe_names:
        if not n.lower().endswith(".exe"):
            continue
        stem = _norm_app_name(n[:-4])
        if not stem:
            continue
        if (stem.startswith(folder) or folder.endswith(stem)
                or (len(stem) >= 4 and folder.startswith(stem))):
            out.append(n)
    return out


def pick_best_main_exe(folder_name, exe_names):
    """从一个目录的 exe 里挑出唯一的最佳主程序（没有像样的就返回 None）。

    优先级：与目录名完全相同 > 以目录名开头（越短越像主程序，如
    ZipTool.exe 优先于 ZipToolMgrTray.exe）> 目录名以 exe 开头/结尾
    （video\\VideoTool.exe、MySuite\\suite.exe）。
    """
    folder = _norm_app_name(folder_name)
    if not folder:
        return None
    best = None
    for n in exe_names:
        if not n.lower().endswith(".exe"):
            continue
        stem = _norm_app_name(n[:-4])
        if not stem:
            continue
        if stem == folder:
            rank = 0
        elif folder.endswith(stem) and len(stem) >= 4:
            rank = 1
        elif stem.startswith(folder):
            rank = 2
        elif len(stem) >= 4 and folder.startswith(stem):
            rank = 3
        else:
            continue
        key = (rank, len(stem), n.lower())
        if best is None or key < best[0]:
            best = (key, n)
    return best[1] if best else None


def _scan_roots(roots, max_depth, source, skip_dirs=()):
    """浅扫一组根目录，按主程序启发式挑 exe。

    向下走 max_depth 层（相对根目录），跳过系统/运行库目录；每个目录
    用 pick_main_exes 按所在目录名挑主程序。
    """
    seen = {}
    skip_low = tuple(w.lower() for w in skip_dirs)
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        base = Path(root)
        base_depth = len(base.parts)
        for dirpath, dirnames, filenames in os.walk(root):
            p = Path(dirpath)
            depth = len(p.parts) - base_depth
            if depth >= max_depth:
                dirnames[:] = []
            dirnames[:] = [
                d for d in dirnames
                if not _should_skip(d)
                and not any(w in d.lower() for w in PF_SKIP_DIR_WORDS)
                and not any(d.lower() == w or d.lower().startswith(w) for w in skip_low)
            ]
            if depth == 0:
                continue
            exes = [f for f in filenames if f.lower().endswith(".exe")]
            if not exes:
                continue
            exes = [f for f in exes if not _should_skip_path(str(p / f))]
            if not exes:
                continue
            best = pick_best_main_exe(p.name, exes)
            for fname in ([best] if best else []):
                full = str(p / fname)
                key = fname.lower()
                old = seen.get(key)
                if old is not None and len(old["path"]) <= len(full):
                    continue
                seen[key] = {
                    "exe": key,
                    "name": _pretty_from_exe(fname),
                    "path": full,
                    "running": False,
                    "source": source,
                }
    return list(seen.values())


def from_program_files(max_depth=3):
    """浅扫 Program Files / Program Files (x86)，兜底补上开始菜单和注册表都没登记的软件。

    只向下走 max_depth 层（相对 Program Files，如 OtherCo\\MediaPlayer 是 2 层），
    跳过系统/运行库目录，并且只保留 pick_main_exes 认作主程序的 exe。
    """
    roots = [os.environ.get("ProgramFiles", r"C:\Program Files"),
             os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
    return _scan_roots(roots, max_depth, "programfiles")


# 其他盘根目录下不用扫的系统/缓存目录（按前缀匹配，忽略大小写）
OTHER_DRIVE_SKIP = (
    "$recycle.bin", "system volume information", "windows", "programdata",
    "users", "perflogs", "recovery", "msocache", "config.msi",
    "documents and settings", "found.000", "$windows.~bt", "$winreagent",
    "program files", "program files (x86)",
)


def _fixed_drive_roots():
    """所有固定本地磁盘（盘符根，如 D:\\、E:\\）——排除系统盘、可移动盘和网络盘。"""
    sysdrive = os.environ.get("SystemDrive", "C:").rstrip("\\").lower()
    out = []
    try:
        k32 = ctypes.windll.kernel32
        k32.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
        k32.GetDriveTypeW.restype = ctypes.c_uint
    except Exception:
        k32 = None
    for letter in string.ascii_uppercase:
        root = f"{letter}:\\"
        if not os.path.exists(root) or f"{letter}:".lower() == sysdrive:
            continue
        if k32 is not None:
            try:
                if k32.GetDriveTypeW(root) != 3:    # DRIVE_FIXED
                    continue
            except Exception:
                continue
        out.append(root)
    return out


def _scan_app_dirs(app_root, max_depth, skip_dirs=()):
    """扫描一个「应用集合目录」（如 D:\\ 或 D:\\Program Files）。

    按第一层子目录分组：组名就是应用名，组内 ≤max_depth 层的 exe 里用
    pick_main_exes 按组名挑主程序。这样 D:\\video\\VideoTool.exe、
    D:\\MySuite\\MySuite\\suite.exe 能扫到，而辅助子目录里的 elevate、
    createdump 之类因为名字对不上组名被自然滤掉。
    """
    out = {}
    if not app_root or not os.path.isdir(app_root):
        return []
    skip_low = tuple(w.lower() for w in skip_dirs)
    try:
        entries = sorted(os.scandir(app_root), key=lambda e: e.name.lower())
    except OSError:
        return []
    for entry in entries:
        if not entry.is_dir():
            continue
        low = entry.name.lower()
        if _should_skip(entry.name):
            continue
        if any(w in low for w in PF_SKIP_DIR_WORDS):
            continue
        if any(low == w or low.startswith(w) for w in skip_low):
            continue
        exes = []
        base = Path(entry.path)
        base_depth = len(base.parts)
        for dirpath, dirnames, filenames in os.walk(entry.path):
            p = Path(dirpath)
            depth = len(p.parts) - base_depth
            if depth >= max_depth:
                dirnames[:] = []
            dirnames[:] = [
                d for d in dirnames
                if not _should_skip(d)
                and not any(w in d.lower() for w in PF_SKIP_DIR_WORDS)
            ]
            for f in filenames:
                if f.lower().endswith(".exe"):
                    full = str(p / f)
                    if not _should_skip_path(full):
                        exes.append(full)
        if not exes:
            continue
        by_name = {}
        for full in exes:
            nm = os.path.basename(full).lower()
            if nm not in by_name or len(full) < len(by_name[nm]):
                by_name[nm] = full
        for fname in ([pick_best_main_exe(entry.name, list(by_name.keys()))] if by_name else []):
            if not fname:
                continue
            full = by_name.get(fname.lower())
            if not full:
                continue
            key = os.path.basename(full).lower()
            if key not in out or len(full) < len(out[key]):
                out[key] = full
    items = []
    for key, full in out.items():
        items.append({
            "exe": key,
            "name": _pretty_from_exe(key),
            "path": full,
            "running": False,
            "source": "otherdrives",
        })
    return items


def from_other_drives():
    """非系统盘浅扫（D:、E: 等）：绿色免安装软件很多整个装在 D:\\xxx 这类目录。

    盘根下 2 层 + 盘上的 Program Files(x86) 3 层，按第一层目录名挑主程序。
    """
    out = []
    for drive in _fixed_drive_roots():
        out.extend(_scan_app_dirs(drive, 2, OTHER_DRIVE_SKIP))
        for sub in ("Program Files", "Program Files (x86)"):
            out.extend(_scan_app_dirs(os.path.join(drive, sub), 3))
    return out


def _pick_custom_main(folder_path, exe_fullpaths):
    """手动添加的目录里挑主程序：名字对得上目录名优先，否则取体积最大的。"""
    names = [os.path.basename(x) for x in exe_fullpaths]
    best = pick_best_main_exe(os.path.basename(folder_path), names)
    if best:
        for p in exe_fullpaths:
            if os.path.basename(p) == best:
                return p
    try:
        return max(exe_fullpaths, key=lambda p: os.path.getsize(p))
    except OSError:
        return exe_fullpaths[0]


def from_custom_dirs(dirs):
    """手动添加的来源（设置页「添加程序 / 添加文件夹」）：

    - 直接给 exe 路径：原样收下（用户自己指的，不按名称黑名单筛掉）
    - 给文件夹：根目录下有 exe 就只认这个程序；否则当作应用集合目录，
      逐个第一层子目录挑一个主程序（名称对不上时取体积最大的 exe）
    """
    seen = {}

    def add(full):
        key = os.path.basename(full).lower()
        if not key or key in seen:
            return
        seen[key] = {
            "exe": key,
            "name": _pretty_from_exe(key),
            "path": full,
            "running": False,
            "source": "custom",
        }

    for raw in dirs or []:
        if not isinstance(raw, str):
            continue
        path = os.path.expandvars(raw.strip().strip('"')).rstrip("\\/")
        if not path:
            continue
        if os.path.isfile(path):
            if path.lower().endswith(".exe"):
                add(path)
            continue
        if not os.path.isdir(path):
            continue
        try:
            root_exes = [
                os.path.join(path, f) for f in sorted(os.listdir(path))
                if f.lower().endswith(".exe")
                and os.path.isfile(os.path.join(path, f))
                and not _should_skip_path(os.path.join(path, f))
            ]
        except OSError:
            root_exes = []
        if root_exes:
            add(_pick_custom_main(path, root_exes))
            continue
        try:
            subs = sorted((e for e in os.scandir(path) if e.is_dir()),
                          key=lambda e: e.name.lower())
        except OSError:
            continue
        for entry in subs:
            if _should_skip(entry.name):
                continue
            exes = []
            base = Path(entry.path)
            base_depth = len(base.parts)
            for dirpath, dirnames, filenames in os.walk(entry.path):
                p = Path(dirpath)
                if len(p.parts) - base_depth >= 2:
                    dirnames[:] = []
                for f in filenames:
                    if f.lower().endswith(".exe"):
                        full = str(p / f)
                        if not _should_skip_path(full):
                            exes.append(full)
            if exes:
                add(_pick_custom_main(entry.path, exes))
    return list(seen.values())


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
    # 中文等名称特征（卸载 / 帮助 / 更新）同样按名字过滤
    if _should_skip(stem):
        return True
    return False


def scan_all(custom_dirs=None):
    """合并八个来源，按 exe 去重。

    custom_dirs 是配置里的 scan_dirs（用户手动添加的程序/文件夹）。
    去重优先级：running > custom > startmenu > desktop > registry > programfiles
    > otherdrives > apps（名字取更完整的那个）。返回按「运行中优先、名称排序」的列表。
    """
    priority = {"running": 0, "custom": 1, "startmenu": 2, "desktop": 3,
                "registry": 4, "programfiles": 5, "otherdrives": 6, "apps": 7}
    merged = {}

    try:
        ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    except Exception:
        pass

    try:
        sources = (from_running_windows() + from_start_menu() + from_desktop()
                   + from_uninstall_registry() + from_program_files()
                   + from_other_drives() + from_apps_folder()
                   + from_custom_dirs(custom_dirs))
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

    # 规则里写的 exe 名可能与来源大小写不同；旧版全部小写过，这里统一小写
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
            "stable": m.get("stable") or "",
            "label": f"{i18n.t('主屏' if m['primary'] else '副屏')} {m['w']}×{m['h']}",
        })
    return out


if __name__ == "__main__":
    print(i18n.t("=== 显示器 ==="))
    for m in monitor_summary():
        print(" ", m["label"], m["device"], f"({m['width']}x{m['height']})")
    apps = scan_all()
    print(i18n.t(f"=== 应用 {len(apps)} 个 ==="))
    for a in apps[:50]:
        flag = i18n.t("[运行中]") if a["running"] else ""
        print(f"  {a['name'][:40]:42s} {a['exe'][:30]:32s} {a['source']:10s} {flag}")
