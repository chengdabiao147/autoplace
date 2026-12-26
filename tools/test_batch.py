"""AutoPlace 批量实测：启动一批应用，量出窗口最终落在哪块屏。

用法：
    python tools/test_batch.py
    python tools/test_batch.py --only wegame wps
    python tools/test_batch.py --keep        # 测完不关窗口
    python tools/test_batch.py --wait 40     # 单例最长等待秒数

判定口径：
    每个用例声明 expect（primary / secondary）与期望来源（rule / default）。
    只按最终矩形中心点落在哪块显示器判定，能区分「规则没生效但恰好被兜底
    拽对」——只看位置会被兜底骗过去。

启动一律走 ShellExecuteW：
    直接 Popen 对 requireAdministrator 的程序会抛 740，对 shell:AppsFolder
    会抛 13（拒绝访问）；ShellExecute 才是系统的正常入口，UAC、AppX 别名、
    启动器链都由它自己处理。
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ctypes
from ctypes import wintypes

import winapi  # noqa: E402

shell32 = ctypes.WinDLL("shell32", use_last_error=True)
shell32.ShellExecuteW.restype = ctypes.c_void_p
shell32.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                  wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]

user32 = winapi.user32
SW_RESTORE = 9
SW_SHOWNORMAL = 1
WM_CLOSE = 0x0010

EVENT_LOG = Path.home() / "AppData/Local/AutoPlace/events.log"
OUT_DIR = Path(__file__).resolve().parent / "test-runs"
OUT_DIR.mkdir(exist_ok=True)

# 用例表放在 tools/cases.json，不入库：里面是本机程序的绝对路径。
# 首次使用把 cases.example.json 复制成 cases.json，把 launch 改成自己的路径。
CASES_FILE = Path(__file__).resolve().parent / "cases.json"
CASES_EXAMPLE = Path(__file__).resolve().parent / "cases.example.json"


def load_cases(path=None):
    """读用例文件，返回 (name, launch, expect, source, wait, note) 列表。

    只有 name / launch 是必填，其余按 (副屏, 走兜底, 60s, 空) 补齐 —— 最小用例
    写两行就能跑。字段含义见 cases.example.json。
    """
    p = Path(path) if path else CASES_FILE
    if not p.exists():
        raise FileNotFoundError(
            "%s 不存在。复制 %s 为 %s，把 launch 改成你自己的程序路径"
            % (p.name, CASES_EXAMPLE.name, p.name))
    raw = json.loads(p.read_text(encoding="utf-8"))
    rows = []
    for item in raw:
        launch = item["launch"]
        rows.append((
            item.get("name") or (launch if is_uwp(launch) else Path(launch).name),
            launch,
            item.get("expect", "secondary"),
            item.get("source", "default"),
            int(item.get("wait", 60)),
            item.get("note", ""),
        ))
    return rows

UWP_HOSTS = {"applicationframehost.exe"}


def log_size():
    try:
        return EVENT_LOG.stat().st_size
    except OSError:
        return 0


def log_since(offset):
    try:
        with EVENT_LOG.open("r", encoding="utf-8", errors="replace") as f:
            f.seek(offset)
            return f.read()
    except OSError:
        return ""


def log_tail(n=3000):
    """读日志末尾 n 字节。

    判定「这个 exe 有没有被引擎拒绝过」时不用 log_since(off)：off 是测前取的
    字节数，而失败日志可能正好卡在窗口稳定与读取之间落盘，容易漏。直接看最后
    几行更稳。
    """
    try:
        with EVENT_LOG.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - n))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def is_uwp(spec):
    return spec.lower().startswith("shell:")


def run_shell(target, workdir=None):
    """ShellExecuteW 启动；返回 (是否成功, 说明)。"""
    if is_uwp(target):
        uri = "shell:AppsFolder\\" + target.split(":", 1)[1]
        rc = shell32.ShellExecuteW(None, "open", uri, None, None, SW_SHOWNORMAL)
    else:
        rc = shell32.ShellExecuteW(None, "open", target, None,
                                   workdir or str(Path(target).parent), SW_SHOWNORMAL)
    code = rc if rc is not None else 0
    if code <= 32:
        return False, "ShellExecute 返回 %s（%s）" % (
            code, ctypes.get_last_error() or "未知")
    return True, "ok"


def usable(hwnd):
    """最小化的窗口也算数（后面会 restore 再量），只滤掉藏在虚拟桌面外的。"""
    if not winapi.window_alive(hwnd):
        return False
    if user32.IsIconic(hwnd):
        return True
    return not winapi.offscreen(hwnd)


def area(hwnd):
    r = winapi.window_rect(hwnd) or (0, 0, 0, 0)
    return max(0, r[2] - r[0]) * max(0, r[3] - r[1])


def pick(before, wanted_exe, uwp):
    """挑主窗口：exe 名精确命中优先，UWP 认 ApplicationFrameHost，最后按面积兜底。"""
    # 崩溃报告/辅助进程的窗口有标题、也算「新增」，但绝不是应用主窗口
    NOISE = ("crashpad", "crashreport", "werfault", "error report")
    fresh = [w for w in winapi.list_windows()
             if w["hwnd"] not in before and usable(w["hwnd"])
             and not any(n in (w["exe"] or "").lower() for n in NOISE)
             and "错误报告" not in w["title"]]

    def score(w):
        e = (w["exe"] or "").lower()
        if uwp:
            if e in UWP_HOSTS:
                return 3
        elif wanted_exe and e == wanted_exe.lower():
            return 3
        elif wanted_exe and w["class"].lower().startswith(wanted_exe.split(".")[0].lower()):
            return 2
        return 1

    if not fresh:
        return None
    fresh.sort(key=lambda w: (score(w), area(w["hwnd"])), reverse=True)
    return fresh[0]


EXPECT_LABEL = {"primary": "主屏", "secondary": "副屏", "keep": "原位"}


def _center(rect):
    return ((rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0)


def monitor_at_point(monitors, x, y):
    """点 (x, y) 落在哪块屏（按 rcMonitor 全屏矩形判定）。"""
    for m in monitors:
        r = m.get("rect") or (0, 0, 0, 0)
        if r[0] <= x < r[2] and r[1] <= y < r[3]:
            return m["index"]
    return -1


def keep_verdict(rect0, rect, mon, monitors):
    """expect=keep（不干预）判定：与刚出现时同屏、同位置同尺寸（容差 8px）。"""
    if not rect0 or rect0[2] <= rect0[0] or rect0[3] <= rect0[1]:
        return False, "初始窗口尺寸无效，无法判定原位"
    if not rect:
        return False, "窗口已消失"
    cx0, cy0 = _center(rect0)
    cx, cy = _center(rect)
    mon0 = monitor_at_point(monitors, cx0, cy0)
    dx = max(abs(cx - cx0), abs(cy - cy0))
    dw = max(abs((rect[2] - rect[0]) - (rect0[2] - rect0[0])),
             abs((rect[3] - rect[1]) - (rect0[3] - rect0[1])))
    if mon0 == mon and dx <= 8 and dw <= 8:
        return True, "保持原位"
    where0 = "主屏" if (0 <= mon0 < len(monitors) and monitors[mon0]["primary"]) else "副屏"
    where1 = "主屏" if monitors[mon]["primary"] else "副屏"
    if mon0 != mon:
        return False, "被移到%s（初在%s）" % (where1, where0)
    return False, "原位被改动（偏移 %dpx / 尺寸差 %dpx）" % (dx, dw)


def run_case(case, monitors, beside, default_target, wait_cap, keep):
    name, spec, expect, source, max_wait, note = case
    wanted_exe = "" if is_uwp(spec) else Path(spec).name
    uwp = is_uwp(spec)
    expect_keep = expect.lower() in ("keep", "none")

    # 已在运行的同名窗口先关掉，避免「启动只激活旧窗口」测不出新实例
    for w in winapi.list_windows():
        if wanted_exe and (w["exe"] or "").lower() == wanted_exe.lower() and usable(w["hwnd"]):
            user32.PostMessageW(w["hwnd"], WM_CLOSE, 0, 0)
    time.sleep(1.0)

    before = {w["hwnd"] for w in winapi.list_windows()}
    off = log_size()
    t0 = time.time()
    ok_launch, why = run_shell(spec)
    if not ok_launch:
        return dict(name=name, ok=False, verdict="启动失败", detail=why, note=note, wait=0)

    target = None
    limit = min(max_wait, wait_cap)
    while time.time() - t0 < limit:
        target = pick(before, wanted_exe, uwp)
        if target:
            break
        time.sleep(0.25)
    found_at = time.time() - t0

    if not target:
        return dict(name=name, ok=False, verdict="无窗口（可能驻留托盘/卡更新）",
                    wait=round(found_at, 1), note=note,
                    detail="%.0fs 内未出现可见顶层窗口" % limit,
                    log=log_since(off).strip())

    if expect_keep:
        # 原位用例：最小化的窗口「看不见原位置」，直接判无法判定
        if user32.IsIconic(target["hwnd"]):
            return dict(name=name, ok=False, verdict="启动即最小化，无法判定原位",
                        wait=round(time.time() - t0, 1), note=note,
                        exe=target["exe"], log=log_since(off).strip())
        rect0 = winapi.window_rect(target["hwnd"])
    else:
        rect0 = None
        if user32.IsIconic(target["hwnd"]):
            user32.ShowWindow(target["hwnd"], SW_RESTORE)
            time.sleep(1.0)

    # 留出 AutoPlace 两次 recheck（300ms / 900ms）与跨 DPI 二次设尺寸的时间
    time.sleep(4.0)
    rects = []
    for _ in range(3):
        r = winapi.window_rect(target["hwnd"])
        if r:
            rects.append(r)
        time.sleep(0.8)
    rect = rects[-1] if rects else None
    stable = len(set(rects)) == 1

    mon = winapi.window_monitor_index(target["hwnd"], monitors)
    if mon < 0 or rect is None:
        return dict(name=name, ok=False, verdict="窗口已消失",
                    wait=round(time.time() - t0, 1), note=note,
                    exe=target["exe"], log=log_since(off).strip())

    m = monitors[mon]
    if expect_keep:
        ok, verdict = keep_verdict(rect0, rect, mon, monitors)
    else:
        ok = (mon == beside)
        on_primary = "主屏" if m["primary"] else "副屏"
        verdict = "落在" + on_primary
    # 引擎的失败日志可能比窗口稳定晚几百毫秒才落盘，读早了会漏
    time.sleep(1.2)
    seg = log_tail(3000)
    warn = False
    if target["exe"] and ("无法移动 %s" % target["exe"].lower()) in seg.lower():
        warn = True
        verdict += "；但引擎报过移动失败（位置可能是它自带的）"
    elif ok and not expect_keep and source == "rule" and bool(m["primary"]) == (default_target == "primary"):
        verdict += "（规则与兜底同向，未证伪）"

    row = dict(
        name=name, ok=ok, verdict=verdict, warn=warn,
        wait=round(time.time() - t0, 1), found_at=round(found_at, 1),
        exe=target["exe"], title=target["title"][:40], pid=target["pid"],
        rect=rect, monitor=mon,
        expect=EXPECT_LABEL.get(expect.lower(), expect),
        stable=stable, note=note, log=seg.strip(),
    )

    if not keep:
        user32.PostMessageW(target["hwnd"], WM_CLOSE, 0, 0)
    return row


def beside_index(monitors, name):
    if name.lower() in ("keep", "none"):
        return -1
    for m in monitors:
        if (name == "primary") == bool(m["primary"]):
            return m["index"]
    return -1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--wait", type=int, default=60)
    ap.add_argument("--cases", default=None, help="用例文件，默认 tools/cases.json")
    args = ap.parse_args()

    winapi.enable_dpi_awareness()
    monitors = winapi.list_monitors()
    try:
        cases = load_cases(args.cases)
    except (OSError, KeyError, ValueError) as e:
        print("用例文件有问题：%r" % e)
        return 1
    # 判定要看「兜底目标」和「规则表」，都以运行时配置为准：%LOCALAPPDATA%\AutoPlace
    cfg = {}
    try:
        import autoplace
        cfg = json.loads(open(autoplace.CONFIG_FILE, encoding="utf-8").read())
        print("（配置取自运行时：%s）" % autoplace.CONFIG_FILE)
    except Exception as e:
        print("（读取运行时配置失败，按默认兜底判定：%r）" % e)
    default_target = cfg.get("default_target", "secondary")

    print("AutoPlace 以管理员运行：%s" % winapi.self_elevated())
    for m in monitors:
        print("  [%d] %s primary=%s work=%s %dx%d"
              % (m["index"], m["device"], m["primary"], m["work"], m["w"], m["h"]))
    print("兜底目标=%s  规则数=%d\n" % (default_target, len(cfg.get("rules", {}))))

    if args.only:
        keys = [k.lower() for k in args.only]
        cases = [c for c in cases if any(k in c[0].lower() or k in c[1].lower() for k in keys)]
    if not cases:
        print("没有匹配的用例")
        return 1

    rows = []
    for i, c in enumerate(cases, 1):
        print("[%d/%d] %-14s ..." % (i, len(cases), c[0]), end=" ", flush=True)
        try:
            row = run_case(c, monitors, beside_index(monitors, c[2]),
                           default_target, args.wait, args.keep)
        except Exception as e:
            row = dict(name=c[0], ok=False, verdict="脚本异常", detail=repr(e), note=c[5], wait=0)
        rows.append(row)
        tag = "OK  " if row.get("ok") else "FAIL"
        if row.get("ok") and row.get("warn"):
            tag = "WARN"
        print("%s %-22s %5.1fs  %s"
              % (tag, row.get("verdict", ""),
                 row.get("wait", 0), row.get("exe") or row.get("detail", "")))
        time.sleep(1.5)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = OUT_DIR / ("batch-%s.json" % stamp)
    out.write_text(json.dumps({"monitors": monitors, "rows": rows},
                              ensure_ascii=False, indent=2), encoding="utf-8")

    okn = sum(1 for r in rows if r.get("ok"))
    print("\n合计 %d/%d 通过  →  %s" % (okn, len(rows), out))
    for r in rows:
        if not r.get("ok"):
            print("  ✗ %s：%s（%s）" % (r["name"], r["verdict"], r.get("exe") or r.get("detail", "")))
            for line in (r.get("log") or "").strip().splitlines()[-3:]:
                print("      " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
