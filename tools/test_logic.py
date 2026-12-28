"""AutoPlace 纯逻辑单测：不启动真实应用、不读写配置、不依赖托盘/钩子。

覆盖：目标屏解析、屏幕默认命名、规则归一化与匹配、配置字段校验、recheck 校验。

用法：
    python tools/test_logic.py
    python -m unittest discover -s tools -p "test_logic.py"
"""
import os
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import autoplace  # noqa: E402
import i18n  # noqa: E402


def mon(index, device, primary, rect):
    x1, y1, x2, y2 = rect
    return {
        "index": index, "device": device, "primary": primary,
        "rect": list(rect), "work": [x1, y1, x2, y2 - 48],
        "w": x2 - x1, "h": y2 - y1, "label": device,
    }


# 通用双屏布局：主屏在上、副屏在下且向右缩进 160px（非任何实机参数）
MONS = [
    mon(0, r"\\.\DISPLAY1", True, (0, 0, 1920, 1080)),
    mon(1, r"\\.\DISPLAY2", False, (160, 1080, 1526, 1848)),
]


class TargetTest(unittest.TestCase):
    def test_valid_targets(self):
        for t in ("primary", "secondary", "none", "left", "right", "top", "bottom",
                  "monitor:2", "device:\\\\.\\DISPLAY2"):
            self.assertTrue(autoplace._valid_target(t), t)
        for t in ("", None, 123, "monitor:", "monitor:x", "device:", "middle", "left "):
            self.assertFalse(autoplace._valid_target(t), repr(t))

    def test_pick_primary_and_secondary(self):
        self.assertEqual(autoplace.pick_monitor_from(MONS, "primary")["index"], 0)
        self.assertEqual(autoplace.pick_monitor_from(MONS, "secondary")["index"], 1)

    def test_pick_secondary_none_when_single_screen(self):
        self.assertIsNone(autoplace.pick_monitor_from(MONS[:1], "secondary"))
        self.assertEqual(autoplace.pick_monitor_from(MONS[:1], "primary")["index"], 0)

    def test_pick_by_index_and_device(self):
        self.assertEqual(autoplace.pick_monitor_from(MONS, "monitor:1")["index"], 1)
        self.assertIsNone(autoplace.pick_monitor_from(MONS, "monitor:9"))
        self.assertEqual(
            autoplace.pick_monitor_from(MONS, "device:\\\\.\\display2")["index"], 1)
        self.assertIsNone(autoplace.pick_monitor_from(MONS, "device:\\\\.\\DISPLAY9"))

    def test_pick_by_direction(self):
        self.assertEqual(autoplace.pick_monitor_from(MONS, "bottom")["index"], 1)
        self.assertIsNone(autoplace.pick_monitor_from(MONS, "top"))
        self.assertIsNone(autoplace.pick_monitor_from(MONS, "left"))
        self.assertIsNone(autoplace.pick_monitor_from(MONS, "right"))
        # 三屏：左、右各一块，取离主屏最近的那块
        mons = [
            mon(0, "P", True, (1920, 0, 3840, 1080)),
            mon(1, "L2", False, (0, 0, 1280, 1024)),
            mon(2, "L1", False, (1280, 0, 1920, 1024)),
            mon(3, "R", False, (3840, 0, 5760, 1080)),
        ]
        self.assertEqual(autoplace.pick_monitor_from(mons, "left")["index"], 2)
        self.assertEqual(autoplace.pick_monitor_from(mons, "right")["index"], 3)

    def test_pick_empty_or_garbage(self):
        self.assertIsNone(autoplace.pick_monitor_from([], "primary"))
        self.assertIsNone(autoplace.pick_monitor_from(MONS, None))
        self.assertIsNone(autoplace.pick_monitor_from(MONS, "diagonal"))


class MonitorNameTest(unittest.TestCase):
    def test_names_by_relative_position(self):
        names = autoplace.auto_monitor_names_from(MONS)
        self.assertEqual(names[r"\\.\DISPLAY1"], "主屏")
        self.assertEqual(names[r"\\.\DISPLAY2"], "下屏")

    def test_side_names_and_duplicates(self):
        mons = [
            mon(0, "P", True, (0, 0, 1920, 1080)),
            mon(1, "R1", False, (1920, 0, 3840, 1080)),
            mon(2, "R2", False, (3840, 0, 5760, 1080)),
            mon(3, "T", False, (0, -1080, 1920, 0)),
            mon(4, "L", False, (-1920, 0, 0, 1080)),
        ]
        names = autoplace.auto_monitor_names_from(mons)
        self.assertEqual(names, {"P": "主屏", "R1": "右屏", "R2": "右屏2",
                                 "T": "上屏", "L": "左屏"})

    def test_empty(self):
        self.assertEqual(autoplace.auto_monitor_names_from([]), {})


class RuleNormalizeTest(unittest.TestCase):
    def test_rule_keys_and_fields_lowercased(self):
        out = autoplace._normalize_rules({
            "Chrome.exe": {"Target": " PRIMARY ", "Title": "Work"},
            "  WeChat.EXE ": {"target": "secondary"},
            "empty": {},
            "bad": "not-a-rule",
            "": {"target": "primary"},
        })
        self.assertEqual(out["chrome.exe"], {"target": "primary", "title": "Work"})
        self.assertEqual(out["wechat.exe"], {"target": "secondary"})
        self.assertNotIn("bad", out)
        self.assertNotIn("", out)

    def test_rule_list_form(self):
        out = autoplace._normalize_rules({
            "msedge.exe": [
                {"title": "工作", "target": "primary"},
                "junk",
                {"title": "娱乐", "target": "secondary"},
            ],
            "none.exe": ["junk"],
        })
        self.assertEqual(len(out["msedge.exe"]), 2)
        self.assertEqual(out["msedge.exe"][1]["target"], "secondary")
        self.assertNotIn("none.exe", out)

    def test_non_dict(self):
        self.assertEqual(autoplace._normalize_rules(None), {})
        self.assertEqual(autoplace._normalize_rules([1, 2]), {})

    def test_default_target_dropped_not_kept_invalid(self):
        # 界面「默认」= 跟随全局默认，不能把无效字符串 default 写进规则
        out = autoplace._normalize_rules({
            "a.exe": {"target": "default"},
            "b.exe": {"target": " Default ", "maximize": True},
            "c.exe": {"target": "device:\\\\.\\DISPLAY2"},
        })
        self.assertEqual(out["a.exe"], {})
        self.assertEqual(out["b.exe"], {"maximize": True})
        self.assertEqual(out["c.exe"], {"target": "device:\\\\.\\display2"})

    def test_rules_for(self):
        rules = {"a.exe": {"target": "primary"},
                 "b.exe": [{"target": "primary"}, {"title": "x", "target": "secondary"}],
                 "c.exe": "bad"}
        self.assertEqual(autoplace._rules_for(rules, "a.exe"), [{"target": "primary"}])
        self.assertEqual(len(autoplace._rules_for(rules, "b.exe")), 2)
        self.assertEqual(autoplace._rules_for(rules, "c.exe"), [])
        self.assertEqual(autoplace._rules_for(rules, "missing.exe"), [])


class RuleMatchTest(unittest.TestCase):
    def test_wildcard_first_match(self):
        rule = autoplace.match_rule(
            [{"target": "primary"}, {"title": "x", "target": "secondary"}], "anything")
        self.assertEqual(rule["target"], "primary")

    def test_title_contains_case_insensitive(self):
        cands = [
            {"title": "工作", "target": "primary"},
            {"title": "娱乐", "target": "secondary"},
        ]
        self.assertEqual(autoplace.match_rule(cands, "工作 - edge")["target"], "primary")
        self.assertEqual(autoplace.match_rule(cands, "娱乐 - edge")["target"], "secondary")
        self.assertEqual(autoplace.match_rule(cands, "其它"), {})

    def test_cmdline_lazy_and_cached(self):
        calls = {"n": 0}

        def getter():
            calls["n"] += 1
            return "msedge.exe --user-data-dir=C:\\Work --profile-directory=Default"

        # 没有 cmdline 条件时一次都不读
        autoplace.match_rule([{"title": "x", "target": "primary"}], "x", cmdline_getter=getter)
        self.assertEqual(calls["n"], 0)

        cands = [
            {"cmdline": "--user-data-dir=c:\\work", "target": "primary"},
            {"cmdline": "--user-data-dir=c:\\play", "target": "secondary"},
        ]
        rule = autoplace.match_rule(cands, "any", cmdline_getter=getter)
        self.assertEqual(rule["target"], "primary")
        self.assertEqual(calls["n"], 1)   # 两条规则共用一次读取

    def test_path_condition(self):
        cands = [{"path": "D:\\Games\\", "target": "secondary"},
                 {"target": "primary"}]
        self.assertEqual(
            autoplace.match_rule(cands, "t", path="d:\\games\\app.exe")["target"], "secondary")
        self.assertEqual(
            autoplace.match_rule(cands, "t", path="C:\\Tools\\app.exe")["target"], "primary")

    def test_output_keys_lowercased_and_input_untouched(self):
        src = {"Title": "x", "Target": "primary", "Maximize": True}
        out = autoplace.match_rule([src], "x")
        self.assertEqual(out, {"title": "x", "target": "primary", "maximize": True})
        self.assertIn("Target", src)   # 不改原字典

    def test_skips_non_dict(self):
        self.assertEqual(autoplace.match_rule(["bad", {"target": "primary"}], "x")["target"],
                         "primary")


class AncestorMatchTest(unittest.TestCase):
    def test_launcher_ancestor_matched(self):
        rules = {"wegame.exe": {"target": "secondary"}}
        exe, cands = autoplace.match_ancestor_rule(
            rules, "browser.exe", ["wegame.exe", "explorer.exe"])
        self.assertEqual(exe, "wegame.exe")
        self.assertEqual(cands, [{"target": "secondary"}])

    def test_shell_host_stops_chain(self):
        rules = {"cmd.exe": {"target": "secondary"},
                 "powershell.exe": {"target": "primary"}}
        for chain in (["cmd.exe", "explorer.exe"],
                      ["powershell.exe", "windowsterminal.exe"]):
            self.assertEqual(
                autoplace.match_ancestor_rule(rules, "notepad.exe", chain), (None, []))

    def test_stops_at_host_even_if_rule_above(self):
        # 子进程 → cmd → 某个配了规则的启动器：不该继续往上命中
        rules = {"someapp.exe": {"target": "secondary"}}
        self.assertEqual(
            autoplace.match_ancestor_rule(rules, "tool.exe", ["cmd.exe", "someapp.exe"]),
            (None, []))

    def test_skips_self_and_system_shells(self):
        rules = {"svchost.exe": {"target": "primary"},
                 "app.exe": {"target": "secondary"}}
        exe, _ = autoplace.match_ancestor_rule(
            rules, "app.exe", ["app.exe", "svchost.exe", "other.exe"])
        self.assertIsNone(exe)

    def test_no_rule_anywhere(self):
        self.assertEqual(
            autoplace.match_ancestor_rule({"a.exe": {"target": "primary"}}, "b.exe",
                                          ["c.exe", "d.exe"]), (None, []))


class ConfigMergeTest(unittest.TestCase):
    def base(self):
        return autoplace._default_config()

    def test_default_config_is_independent(self):
        a, b = autoplace._default_config(), autoplace._default_config()
        a["rules"]["x.exe"] = {"target": "primary"}
        a["ignore_exe"].append("x.exe")
        self.assertEqual(b["rules"], {})
        self.assertNotIn("x.exe", b["ignore_exe"])

    def test_string_bools_are_not_truthy(self):
        cfg = autoplace._merge_config(self.base(), {
            "enabled": "false", "default_maximize": "0",
            "sweep_pullback": "true", "autostart": 1,
        })
        self.assertTrue(cfg["enabled"])          # 默认 True，非法值不覆盖
        self.assertFalse(cfg["default_maximize"])
        self.assertTrue(cfg["sweep_pullback"])
        self.assertFalse(cfg["autostart"])

    def test_default_target_validation(self):
        cfg = autoplace._merge_config(self.base(), {"default_target": " SECONDARY "})
        self.assertEqual(cfg["default_target"], "secondary")
        cfg = autoplace._merge_config(self.base(), {"default_target": "nowhere"})
        self.assertEqual(cfg["default_target"], "none")
        cfg = autoplace._merge_config(self.base(), {"default_target": 3})
        self.assertEqual(cfg["default_target"], "none")

    def test_rules_and_lists_normalized(self):
        cfg = autoplace._merge_config(self.base(), {
            "rules": {"Chrome.exe": {"Target": "Primary"}},
            "ignore_exe": ["foo.exe", "", None],
            "hidden_exe": ["A.EXE", "b.exe"],
            "ignore_titles": ["看板", ""],
            "ignore_cmdlines": ["--user-data-dir=x"],
            "monitor_names": {r"\\.\DISPLAY1": "  主屏 ", r"\\.\DISPLAY2": "  ", "": "x"},
        })
        self.assertEqual(cfg["rules"]["chrome.exe"]["target"], "primary")
        self.assertEqual(cfg["ignore_exe"], ["foo.exe"])
        self.assertEqual(cfg["hidden_exe"], ["a.exe", "b.exe"])
        self.assertEqual(cfg["ignore_titles"], ["看板"])
        self.assertEqual(cfg["ignore_cmdlines"], ["--user-data-dir=x"])
        self.assertEqual(cfg["monitor_names"], {r"\\.\DISPLAY1": "主屏"})

    def test_wrong_types_keep_defaults(self):
        cfg = autoplace._merge_config(self.base(), {
            "rules": "oops", "ignore_exe": "x", "hidden_exe": 5,
            "monitor_names": [], "ignore_titles": {},
            "small_window_ratio": "0.5", "small_window_size": [1],
        })
        self.assertEqual(cfg["rules"], {})
        self.assertEqual(cfg["ignore_exe"], autoplace.DEFAULT_IGNORE)
        self.assertEqual(cfg["hidden_exe"], [])
        self.assertEqual(cfg["monitor_names"], {})
        self.assertEqual(cfg["ignore_titles"], [])
        self.assertEqual(cfg["small_window_ratio"], 0.25)
        self.assertEqual(cfg["small_window_size"], [520, 400])

    def test_small_window_clamped(self):
        cfg = autoplace._merge_config(self.base(), {
            "small_window_ratio": 3, "small_window_size": [10, "abc"],
        })
        self.assertEqual(cfg["small_window_ratio"], 1.0)
        self.assertEqual(cfg["small_window_size"], [520, 400])   # 有一项非法 → 整对保留原值
        cfg = autoplace._merge_config(self.base(), {"small_window_size": [10, 50]})
        self.assertEqual(cfg["small_window_size"], [100, 100])   # 低于下限夹到 100
        cfg = autoplace._merge_config(self.base(), {"small_window_ratio": -1})
        self.assertEqual(cfg["small_window_ratio"], 0.0)
        # bool 不算数字
        cfg = autoplace._merge_config(self.base(), {"small_window_ratio": True})
        self.assertEqual(cfg["small_window_ratio"], 0.25)

    def test_recheck_ms(self):
        base = autoplace._default_config()
        self.assertEqual(autoplace._normalize_recheck([50, 300]), [50, 300])
        self.assertEqual(autoplace._normalize_recheck([300, 50]), [120, 900])
        self.assertEqual(autoplace._normalize_recheck([5, 900]), [120, 900])
        self.assertEqual(autoplace._normalize_recheck([120, 20000]), [120, 900])
        self.assertEqual(autoplace._normalize_recheck([120]), [120, 900])
        self.assertEqual(autoplace._normalize_recheck("120,900"), [120, 900])
        self.assertEqual(autoplace._normalize_recheck([None, 900]), [120, 900])
        self.assertEqual(autoplace._normalize_recheck(None), [120, 900])
        cfg = autoplace._merge_config(base, {"recheck_ms": [10, 20]})
        self.assertEqual(cfg["recheck_ms"], [120, 900])


class OrphanAliveTest(unittest.TestCase):
    def _engine(self):
        e = autoplace.Engine.__new__(autoplace.Engine)
        e.orphans = {}
        e.orphans_lock = threading.Lock()
        return e

    def test_sweep_keeps_orphan_alive_without_counting(self):
        e = self._engine()
        e._note_orphan("a.exe", "a.exe", "", "A", count=True)
        old = time.time() - 7200
        e.orphans["a.exe"]["ts"] = old
        e.orphans["a.exe"]["alive"] = old
        # 巡检：只保活，不加次数
        e._note_orphan("a.exe", "a.exe", "", "A", count=False)
        out = e.orphan_list(ttl=3600)
        self.assertEqual([o["key"] for o in out], ["a.exe"])
        self.assertEqual(out[0]["count"], 1)
        # 窗口关掉、巡检也停了超过 TTL 才过期
        e.orphans["a.exe"]["alive"] = old
        self.assertEqual(e.orphan_list(ttl=3600), [])


class ScannerSourcesTest(unittest.TestCase):
    def test_pick_main_exes(self):
        import scanner
        for folder, exes in [
            ("MediaPlayer", ["MediaPlayer64.exe", "TrayHelper.exe", "KillPlayer64.exe"]),
            ("ToolsBox2025", ["ToolsBox2025.exe", "helper.exe"]),
            ("DemoSafe", ["DemoSafe.exe", "GuardTray.exe"]),
        ]:
            picked = scanner.pick_main_exes(folder, exes)
            self.assertIn(exes[0], picked)
            self.assertNotIn(exes[-1], picked)
        # 目录名与 exe 对不上时不要乱捡
        self.assertEqual(scanner.pick_main_exes("OtherCo", ["MediaPlayer64.exe"]), [])
        self.assertEqual(scanner.pick_main_exes("", ["a.exe"]), [])

    def test_pick_best_main_exe(self):
        import scanner
        self.assertEqual(scanner.pick_best_main_exe(
            "ZipTool", ["ZipTool.exe", "ZipToolMgrTray.exe", "ZipToolInst.exe"]), "ZipTool.exe")
        self.assertEqual(scanner.pick_best_main_exe(
            "MySuite", ["suite.exe", "MySuiteWebbrowser.exe"]), "suite.exe")
        self.assertEqual(scanner.pick_best_main_exe(
            "video", ["VideoTool.exe"]), "VideoTool.exe")
        self.assertEqual(scanner.pick_best_main_exe(
            "MediaPlayer", ["MediaPlayer64.exe", "TrayHelper.exe"]), "MediaPlayer64.exe")
        self.assertIsNone(scanner.pick_best_main_exe("OtherCo", ["MediaPlayer64.exe"]))
        self.assertIsNone(scanner.pick_best_main_exe("", ["a.exe"]))

    def test_other_drives_scan(self):
        import tempfile

        import scanner
        tmp = tempfile.mkdtemp(prefix="ap_drv_", dir=str(ROOT))
        try:
            def mk(rel, name):
                d = Path(tmp) / rel
                d.mkdir(parents=True, exist_ok=True)
                (d / name).write_bytes(b"MZ")
            mk("DemoApp", "demoapp.exe")
            mk("MySuite/MySuite", "suite.exe")
            mk("MySuite/MySuite", "MySuiteWebbrowser.exe")
            mk("GameHub/bin", "gamehubhelper.exe")
            (Path(tmp) / "GameHub").mkdir(exist_ok=True)
            (Path(tmp) / "GameHub" / "gamehub.exe").write_bytes(b"MZ")
            mk("$RECYCLE.BIN", "recycled.exe")
            items = scanner._scan_app_dirs(tmp, 2, scanner.OTHER_DRIVE_SKIP)
            exes = {x["exe"] for x in items}
            self.assertIn("demoapp.exe", exes)
            self.assertIn("suite.exe", exes)
            self.assertNotIn("mysuitewebbrowser.exe", exes)   # 同前缀子模块不要
            self.assertIn("gamehub.exe", exes)
            self.assertNotIn("recycled.exe", exes)             # 回收站跳过
            self.assertTrue(all(x["source"] == "otherdrives" for x in items))
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)

    def test_program_files_scan(self):
        import os
        import tempfile

        import scanner
        tmp = tempfile.mkdtemp(prefix="ap_pf_", dir=str(ROOT))
        try:
            good = Path(tmp) / "MediaPlayer"
            good.mkdir()
            (good / "MediaPlayer64.exe").write_bytes(b"MZ")
            (good / "TrayHelper.exe").write_bytes(b"MZ")
            junk = Path(tmp) / "Windows Mail"
            junk.mkdir()
            (junk / "WindowsMail.exe").write_bytes(b"MZ")
            old = (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"))
            os.environ["ProgramFiles"] = tmp
            os.environ["ProgramFiles(x86)"] = os.path.join(tmp, "none")
            try:
                items = scanner.from_program_files()
            finally:
                if old[0] is None:
                    os.environ.pop("ProgramFiles", None)
                else:
                    os.environ["ProgramFiles"] = old[0]
                os.environ["ProgramFiles(x86)"] = old[1] or ""
            exes = {x["exe"] for x in items}
            self.assertIn("mediaplayer64.exe", exes)
            self.assertNotIn("desktophook.exe", exes)
            self.assertNotIn("windowsmail.exe", exes)   # 系统目录跳过
            self.assertTrue(all(x["source"] == "programfiles" for x in items))
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)

    def test_desktop_scan(self):
        import tempfile

        import scanner
        tmp = tempfile.mkdtemp(prefix="ap_desk_", dir=str(ROOT))
        try:
            (Path(tmp) / "GreenTool.exe").write_bytes(b"MZ")
            (Path(tmp) / "uninstall.exe").write_bytes(b"MZ")
            (Path(tmp) / "note.txt").write_text("x", encoding="utf-8")
            old = scanner.DESKTOP_DIRS
            scanner.DESKTOP_DIRS = [Path(tmp)]
            try:
                items = scanner.from_desktop()
            finally:
                scanner.DESKTOP_DIRS = old
            exes = {x["exe"] for x in items}
            self.assertEqual(exes, {"greentool.exe"})
            self.assertEqual(items[0]["source"], "desktop")
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


class CustomScanTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="ap_custom_", dir=str(ROOT))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_custom_dirs_sources(self):
        from pathlib import Path

        import scanner
        root = Path(self.tmp)
        # 直接指定的 exe：原样收录
        direct = root / "direct.exe"
        direct.write_bytes(b"MZ")
        # 单程序目录：根下 exe 只认一个主程序（体积大的/名字对得上的）
        app = root / "HappyGame" / "GameNew"
        app.mkdir(parents=True)
        (app / "GameMain.exe").write_bytes(b"MZ" * 10)
        (app / "helper.exe").write_bytes(b"MZ")
        # 目录名对不上：只有一个像样的 exe 时取体积最大
        weird = root / "1"
        weird.mkdir()
        (weird / "NoteApp.exe").write_bytes(b"MZ" * 5)
        (weird / "updater.exe").write_bytes(b"MZ")
        # 应用集合目录：子目录各自挑主程序
        coll = root / "Games"
        (coll / "VideoTool").mkdir(parents=True)
        (coll / "VideoTool" / "VideoTool.exe").write_bytes(b"MZ")
        (coll / "VideoTool" / "ffmpeg.exe").write_bytes(b"MZ" * 99)
        # 不存在的路径直接忽略
        items = scanner.from_custom_dirs([
            str(direct), str(app), str(weird), str(coll),
            str(root / "missing"), str(root / "note.txt"), "", 123,
        ])
        exes = {x["exe"] for x in items}
        self.assertIn("direct.exe", exes)
        self.assertIn("gamemain.exe", exes)
        self.assertNotIn("helper.exe", exes)
        self.assertIn("noteapp.exe", exes)
        self.assertIn("videotool.exe", exes)
        self.assertNotIn("ffmpeg.exe", exes)
        self.assertTrue(all(x["source"] == "custom" for x in items))
        # 去重：同一 exe 多个来源只留一条
        dup = scanner.from_custom_dirs([str(direct), str(root)])
        self.assertEqual(len([x for x in dup if x["exe"] == "direct.exe"]), 1)


class RecentEventsTest(unittest.TestCase):
    def test_tail_lines_and_truncation(self):
        import tempfile
        from pathlib import Path
        tmp = tempfile.mkdtemp(prefix="ap_evt_", dir=str(ROOT))
        try:
            p = Path(tmp) / "events.log"
            self.assertEqual(autoplace.read_recent_events(path=str(p)), [])
            lines = [f"line {i} 中文" for i in range(40)]
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            tail = autoplace.read_recent_events(limit=5, path=str(p))
            self.assertEqual(tail, lines[-5:])
            # 读取窗口很小：不要因为截断把半截行当成正常记录
            small = autoplace.read_recent_events(limit=50, path=str(p), max_bytes=40)
            self.assertTrue(small)
            self.assertTrue(all("line " in x for x in small))
            self.assertNotIn(small[0], [])   # 有内容
            self.assertTrue(str(p) and small[-1].startswith("line 3"))
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


class UserMovedPersistTest(unittest.TestCase):
    def _engine(self):
        e = autoplace.Engine.__new__(autoplace.Engine)
        e.user_moved_keys = {}
        e._moved_save_ts = 0.0
        return e

    def test_old_entries_kept_and_capped(self):
        import tempfile
        from pathlib import Path
        tmp = tempfile.mkdtemp(prefix="ap_moved_", dir=str(ROOT))
        old_file = autoplace.USER_MOVED_FILE
        try:
            autoplace.USER_MOVED_FILE = str(Path(tmp) / "user_moved.json")
            e = self._engine()
            very_old = time.time() - 400 * 86400   # 远超原来的 30 天 TTL
            e.user_moved_keys = {f"app{i}.exe|t": very_old + i for i in range(205)}
            e._save_user_moved()
            self.assertEqual(len(e.user_moved_keys), 200)   # 只留最新 200 条
            self.assertIn("app204.exe|t", e.user_moved_keys)
            self.assertNotIn("app0.exe|t", e.user_moved_keys)
            # 重新载入：很旧的记录也必须还在（永久有效，直到托盘清除）
            e2 = self._engine()
            e2._load_user_moved()
            self.assertEqual(len(e2.user_moved_keys), 200)
            self.assertAlmostEqual(e2.user_moved_keys["app204.exe|t"], very_old + 204)
            # 文件损坏不崩
            Path(autoplace.USER_MOVED_FILE).write_text("{bad", encoding="utf-8")
            e3 = self._engine()
            e3._load_user_moved()
            self.assertEqual(e3.user_moved_keys, {})
        finally:
            autoplace.USER_MOVED_FILE = old_file
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


class ScanDirsConfigTest(unittest.TestCase):
    def test_scan_dirs_merge_and_normalize(self):
        cfg = autoplace._merge_config(autoplace._default_config(), {
            "scan_dirs": [" D:\\Games ", "d:/games/", "", None, 5, r"C:\Tools\Foo.exe"],
        })
        self.assertEqual(cfg["scan_dirs"], ["D:\\Games", r"C:\Tools\Foo.exe"])
        cfg = autoplace._merge_config(autoplace._default_config(), {"scan_dirs": "oops"})
        self.assertEqual(cfg["scan_dirs"], [])
        self.assertEqual(autoplace._normalize_scan_dirs([" ", '"D:\\A\\"']), ["D:\\A\\"])
        self.assertEqual(autoplace._normalize_scan_dirs(["C:\\", "c:/", "D:\\x", "d:\\X\\"]),
                         ["C:\\", "D:\\x"])
        self.assertEqual(autoplace._normalize_scan_dirs(None), [])
        # 默认配置里各实例不共享列表
        a, b = autoplace._default_config(), autoplace._default_config()
        a["scan_dirs"].append("x")
        self.assertEqual(b["scan_dirs"], [])
        self.assertIn("scan_dirs", autoplace.CONFIG_KEYS)


class BatchExpectTest(unittest.TestCase):
    """test_batch 的 expect=keep 判定（纯函数，不启动真实应用）。"""

    @classmethod
    def setUpClass(cls):
        p = str(ROOT / "tools")
        if p not in sys.path:
            sys.path.insert(0, p)
        import test_batch
        cls.tb = test_batch

    def test_monitor_at_point(self):
        tb = self.tb
        self.assertEqual(tb.monitor_at_point(MONS, 100, 100), 0)
        self.assertEqual(tb.monitor_at_point(MONS, 500, 1200), 1)
        # 副屏从 x=160 右缩进起，左下角空隙不属于任何屏
        self.assertEqual(tb.monitor_at_point(MONS, 100, 1200), -1)

    def test_beside_index(self):
        self.assertEqual(self.tb.beside_index(MONS, "keep"), -1)
        self.assertEqual(self.tb.beside_index(MONS, "none"), -1)
        self.assertEqual(self.tb.beside_index(MONS, "primary"), 0)
        self.assertEqual(self.tb.beside_index(MONS, "secondary"), 1)

    def test_keep_ok_within_tolerance(self):
        ok, v = self.tb.keep_verdict((100, 100, 900, 700), (103, 98, 902, 703), 0, MONS)
        self.assertTrue(ok, v)
        self.assertEqual(v, "保持原位")

    def test_keep_fail_when_moved_to_other_screen(self):
        ok, v = self.tb.keep_verdict((100, 100, 900, 700), (500, 1500, 1300, 2100), 1, MONS)
        self.assertFalse(ok)
        self.assertIn("被移到副屏", v)

    def test_keep_fail_when_resized(self):
        ok, v = self.tb.keep_verdict((100, 100, 900, 700), (100, 100, 1200, 700), 0, MONS)
        self.assertFalse(ok)
        self.assertIn("原位被改动", v)

    def test_keep_fail_invalid_initial_rect(self):
        ok, v = self.tb.keep_verdict((0, 0, 0, 0), (100, 100, 900, 700), 0, MONS)
        self.assertFalse(ok)
        self.assertIn("无法判定原位", v)


class FullscreenGuardTest(unittest.TestCase):
    """全屏窗口保护：默认跳过（规则 fullscreen:"move" 才移动）。"""

    def test_clean_rule_fullscreen_values(self):
        r = autoplace._clean_rule({"Target": "secondary", "FullScreen": " MOVE "})
        self.assertEqual(r["fullscreen"], "move")
        self.assertEqual(r["target"], "secondary")
        self.assertEqual(autoplace._clean_rule({"fullscreen": "skip"})["fullscreen"], "skip")
        self.assertNotIn("fullscreen", autoplace._clean_rule({"fullscreen": "bogus"}))
        self.assertNotIn("fullscreen", autoplace._clean_rule({"fullscreen": 1}))

    def test_fullscreen_rect(self):
        w = autoplace.winapi
        mon = (160, 1080, 1526, 1848)
        popup = 0x80000000
        # 无边框 popup 恰好铺满整屏 → 全屏
        self.assertTrue(w._is_fullscreen_rect(mon, mon, popup))
        # 带标题栏的最大化窗口（同尺寸）→ 不算全屏
        self.assertFalse(w._is_fullscreen_rect(mon, mon, popup | w.WS_CAPTION))
        # 普通窗口大小的 popup → 不算
        self.assertFalse(w._is_fullscreen_rect((160, 1080, 1526, 1800), mon, popup))
        # 容差 4px 内算全屏，超出不算
        self.assertTrue(w._is_fullscreen_rect((163, 1080, 1526, 1848), mon, popup))
        self.assertFalse(w._is_fullscreen_rect((172, 1080, 1526, 1848), mon, popup))
        # 跨屏错位（副屏窗口铺主屏尺寸）不算
        self.assertFalse(w._is_fullscreen_rect((0, 0, 1920, 1080), mon, popup))


class V14FeatureTest(unittest.TestCase):
    """v1.4 新能力与旧配置兼容：布局、新条件、全局规则、稳定屏 ID。"""

    def test_clean_rule_new_fields(self):
        r = autoplace._clean_rule({
            "Layout": " LEFT ", "rect": ["0", "0", "50%", "100%"],
            "window_class": "Chrome_WidgetWin_1", "enabled": False,
            "delay_ms": 500, "force_max": True, "fallback": "PRIMARY",
            "title": "Demo", "target": "secondary", "maximize": True,
        })
        self.assertEqual(r["layout"], "left")
        self.assertEqual(r["rect"], [0, 0, "50%", "100%"])
        self.assertEqual(r["class"], "Chrome_WidgetWin_1")
        self.assertIs(r["enabled"], False)
        self.assertEqual(r["delay_ms"], 500)
        self.assertIs(r["force_max"], True)
        self.assertEqual(r["fallback"], "primary")
        self.assertEqual(r["title"], "Demo")
        self.assertEqual(r["target"], "secondary")
        self.assertIs(r["maximize"], True)
        bad = autoplace._clean_rule({"layout": "bogus", "rect": [1, 2], "delay_ms": -5,
                                     "fallback": "nowhere", "enabled": True})
        for k in ("layout", "rect", "delay_ms", "fallback", "enabled"):
            self.assertNotIn(k, bad)

    def test_match_rule_wildcard_class_disabled(self):
        cands = [
            {"title": "*", "enabled": False, "target": "primary"},
            {"title": "工作*台", "class": "Chrome_*", "target": "secondary"},
            {"title": "工作台", "target": "primary"},
        ]
        r = autoplace.match_rule(cands, "我的工作台", "C:\\x.exe", None, "chrome_widgetwin_1")
        self.assertEqual(r["target"], "secondary")
        # 窗口类不匹配 → 落到第三条普通包含
        r2 = autoplace.match_rule(cands, "我的工作台", "C:\\x.exe", None, "notepad")
        self.assertEqual(r2["target"], "primary")
        # 禁用规则被跳过
        cands2 = [{"enabled": False, "target": "primary"}, {"target": "secondary"}]
        self.assertEqual(autoplace.match_rule(cands2, "t", "")["target"], "secondary")

    def test_layout_rects(self):
        work = (100, 50, 1300, 850)   # 1200×800
        self.assertEqual(autoplace.layout_rects(work, "left"), (100, 50, 700, 850))
        self.assertEqual(autoplace.layout_rects(work, "right"), (700, 50, 1300, 850))
        self.assertEqual(autoplace.layout_rects(work, "top"), (100, 50, 1300, 450))
        self.assertEqual(autoplace.layout_rects(work, "bottom"), (100, 450, 1300, 850))
        self.assertEqual(autoplace.layout_rects(work, "topleft"), (100, 50, 700, 450))
        self.assertEqual(autoplace.layout_rects(work, "bottomright"), (700, 450, 1300, 850))
        self.assertEqual(autoplace.layout_rects(work, "cover", (0, 0, 1400, 900)), (0, 0, 1400, 900))
        self.assertEqual(autoplace.layout_rects(work, "custom", None, ["10%", "10%", "50%", "50%"]),
                         (220, 130, 820, 530))
        self.assertIsNone(autoplace.layout_rects(work, "custom", None, [0, 0, 10, 10]))

    def test_stable_id_target(self):
        self.assertTrue(autoplace._valid_target("id:mid-0123456789"))
        mons = [
            {"index": 0, "device": "\\\\.\\DISPLAY1", "stable": "mid-aaaa", "primary": True,
             "rect": (0, 0, 1920, 1080), "work": (0, 0, 1920, 1040)},
            {"index": 1, "device": "\\\\.\\DISPLAY2", "stable": "mid-bbbb", "primary": False,
             "rect": (1920, 0, 3840, 1080), "work": (1920, 0, 3840, 1040)},
        ]
        m = autoplace.pick_monitor_from(mons, "id:mid-bbbb")
        self.assertEqual(m["index"], 1)
        self.assertIsNone(autoplace.pick_monitor_from(mons, "id:mid-cccc"))

    def test_old_config_compat(self):
        old = {
            "enabled": True, "default_target": "none", "default_maximize": False,
            "rules": {"demo.exe": {"target": "secondary", "maximize": True, "fullscreen": "skip"}},
            "ignore_exe": ["conhost.exe"], "small_window_ratio": 0.25,
            "small_window_size": [520, 400], "recheck_ms": [120, 900],
            "autostart": False,
        }
        cfg = autoplace._merge_config(autoplace._default_config(), old)
        rule = cfg["rules"]["demo.exe"]
        self.assertEqual(rule["target"], "secondary")
        self.assertIs(rule["maximize"], True)
        self.assertEqual(rule["fullscreen"], "skip")
        self.assertEqual(cfg["config_version"], autoplace.CONFIG_VERSION)
        self.assertNotIn("layout", rule)


class UpdateCheckTest(unittest.TestCase):
    def test_version_tuple(self):
        self.assertEqual(autoplace.version_tuple("v1.5.0"), (1, 5, 0))
        self.assertEqual(autoplace.version_tuple("2.0.1-beta"), (2, 0, 1))

    def test_is_newer_version(self):
        self.assertTrue(autoplace.is_newer_version("1.6.0", "1.5.0"))
        self.assertTrue(autoplace.is_newer_version("v1.5.1", "1.5.0"))
        self.assertTrue(autoplace.is_newer_version("1.5", "1.4.9"))
        self.assertFalse(autoplace.is_newer_version("1.5.0", "1.5.0"))
        self.assertFalse(autoplace.is_newer_version("1.2.9", "1.5.0"))
        self.assertFalse(autoplace.is_newer_version("", "1.5.0"))

    def test_cache_reused_and_force_refreshes(self):
        import json
        import tempfile
        from unittest import mock
        old_file = autoplace.UPDATE_CACHE_FILE
        with tempfile.TemporaryDirectory() as td:
            autoplace.UPDATE_CACHE_FILE = str(Path(td) / "update_check.json")
            try:
                calls = []

                def fake_fetch(timeout=6):
                    calls.append(1)
                    return {"latest": "9.9.9", "url": "https://example.invalid/r", "notes": ""}

                with mock.patch.object(autoplace, "fetch_latest_release", fake_fetch):
                    first = autoplace.check_update()
                    self.assertEqual(first["latest"], "9.9.9")
                    self.assertEqual(len(calls), 1)
                    autoplace.mark_update_notified("9.9.9")
                    cached = autoplace.check_update()          # 24h 内走缓存，不再请求
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(cached["notified"], "9.9.9")
                    autoplace.check_update(force=True)         # force 重新请求
                    self.assertEqual(len(calls), 2)
                    with open(autoplace.UPDATE_CACHE_FILE, encoding="utf-8") as f:
                        self.assertEqual(json.load(f)["latest"], "9.9.9")
            finally:
                autoplace.UPDATE_CACHE_FILE = old_file


class AutostartCacheTest(unittest.TestCase):
    def test_autostart_installed_does_not_block_menu(self):
        """菜单取开机自启状态不能同步跑 PowerShell（实测约 2 秒），必须只读缓存并后台刷新。"""
        started = threading.Event()
        release = threading.Event()
        orig_task = autoplace.task_installed
        orig_cache = autoplace._TASK_CACHE
        orig_refreshing = autoplace._TASK_REFRESHING

        def slow_task(force=False):
            started.set()
            release.wait(2.0)
            return False

        try:
            autoplace._TASK_CACHE = (0.0, False)
            autoplace._TASK_REFRESHING = False
            autoplace.task_installed = slow_task
            t0 = time.perf_counter()
            autoplace.autostart_installed()
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.2, "autostart_installed 阻塞了 %.2f 秒" % elapsed)
            self.assertTrue(started.wait(1.0), "缓存过期后应在后台触发刷新")
        finally:
            release.set()
            deadline = time.time() + 2
            while autoplace._TASK_REFRESHING and time.time() < deadline:
                time.sleep(0.01)
            autoplace.task_installed = orig_task
            autoplace._TASK_CACHE = orig_cache
            autoplace._TASK_REFRESHING = orig_refreshing


class I18nTest(unittest.TestCase):
    def test_translate_exact_and_template(self):
        old = i18n.get_language()
        try:
            i18n.set_language("zh")
            self.assertEqual(i18n.t("主进程启动 pid=123"), "主进程启动 pid=123")
            i18n.set_language("en")
            self.assertEqual(i18n.t("设置…"), "Settings…")
            self.assertEqual(i18n.t("主进程启动 pid=123"), "Main process started, pid=123")
            self.assertEqual(i18n.t("巡检移动 3 个窗口"), "Patrol moved 3 window(s)")
            self.assertEqual(
                i18n.t("无法移动 foo.exe 的窗口：系统拒绝写入（错误 5），窗口可能由受保护进程托管"),
                "Could not move window of foo.exe: Access denied (error 5); "
                "the window may be hosted by a protected process")
            self.assertEqual(i18n.t("删除计划任务 AutoPlace：成功"), "Scheduled task AutoPlace deleted")
            self.assertEqual(i18n.t("删除计划任务 AutoPlace：boom"),
                             "Failed to delete scheduled task AutoPlace: boom")
            self.assertEqual(i18n.t("活跃进程 42 心跳停止 15s，准备接管"),
                             "Active process 42 heartbeat stopped for 15s, taking over")
            self.assertEqual(i18n.t("计划任务：已创建，登录时以管理员权限启动"),
                             "Scheduled task: created; runs with administrator rights at logon")
            # 已翻译的英文再次调用不变（幂等）
            self.assertEqual(i18n.t("Main process started, pid=123"), "Main process started, pid=123")
        finally:
            i18n.set_language(old)

    def test_merge_config_language(self):
        old = i18n.get_language()
        try:
            cfg = autoplace._merge_config(autoplace._default_config(), {"language": "en"})
            self.assertEqual(cfg["language"], "en")
            self.assertEqual(i18n.get_language(), "en")
            cfg = autoplace._merge_config(autoplace._default_config(), {"language": "xx"})
            self.assertEqual(cfg["language"], "zh")
            cfg = autoplace._merge_config(autoplace._default_config(), {})
            self.assertEqual(cfg["language"], "zh")
        finally:
            i18n.set_language(old)

    def test_switch_language_rotates_events(self):
        import tempfile
        old = i18n.get_language()
        old_log = autoplace.EVENTS_LOG
        with tempfile.TemporaryDirectory() as td:
            autoplace.EVENTS_LOG = os.path.join(td, "events.log")
            try:
                i18n.set_language("zh")
                autoplace.event("旧语言事件")
                autoplace.switch_language("zh", "en")
                self.assertEqual(i18n.get_language(), "en")
                self.assertTrue(os.path.exists(autoplace.EVENTS_LOG + ".old"))
                with open(autoplace.EVENTS_LOG, encoding="utf-8") as f:
                    lines = [x for x in f.read().splitlines() if x.strip()]
                self.assertEqual(len(lines), 1)
                self.assertIn("Interface language switched to English", lines[0])
                # 相同语言不算切换
                autoplace.switch_language("en", "en")
                with open(autoplace.EVENTS_LOG, encoding="utf-8") as f:
                    self.assertEqual(len([x for x in f.read().splitlines() if x.strip()]), 1)
            finally:
                autoplace.EVENTS_LOG = old_log
                i18n.set_language(old)


if __name__ == "__main__":
    unittest.main(verbosity=2)
