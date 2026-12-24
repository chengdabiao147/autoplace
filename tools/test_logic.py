"""AutoPlace 纯逻辑单测：不启动真实应用、不读写配置、不依赖托盘/钩子。

覆盖：目标屏解析、屏幕默认命名、规则归一化与匹配、配置字段校验、recheck 校验。

用法：
    python tools/test_logic.py
    python -m unittest discover -s tools -p "test_logic.py"
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import autoplace  # noqa: E402


def mon(index, device, primary, rect):
    x1, y1, x2, y2 = rect
    return {
        "index": index, "device": device, "primary": primary,
        "rect": list(rect), "work": [x1, y1, x2, y2 - 48],
        "w": x2 - x1, "h": y2 - y1, "label": device,
    }


# 主屏在上、副屏在下且右缩进 401px（与实机布局一致）
MONS = [
    mon(0, r"\\.\DISPLAY1", True, (0, 0, 2560, 1440)),
    mon(1, r"\\.\DISPLAY2", False, (401, 1440, 2081, 2490)),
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
