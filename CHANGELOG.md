# 变更说明

## 2026-12-25 · 规则粒度、意图持久化与外部工具共存

本次更新聚焦 8 个问题，仓库内改动 6 个文件（+414 / -63），对应提交 `4c1be90`。

### 1. 提权窗口不再刷日志、不再反复尝试移动
- **问题**：`events.log` 中约 100 行是「管理员权限不够」，每 60 秒巡检还会对提权 exe 反复调用 `SetWindowPos`；去重只按 `hwnd`，游戏重开一次又记一遍。
- **解决**：首次失败写明原因，之后按 exe 名静默 30 分钟。
- **位置**：`autoplace.py` `_log_move_fail` / `_apply`

### 2. 手动拖动的窗口，重启后仍不被拉回
- **问题**：`user_moved` 仅存在内存里，重启即清空，与注释「重启后也不再回拉」不符。
- **解决**：意图持久化到 `%LOCALAPPDATA%\AutoPlace\user_moved.json`，按 `exe|标题` 记录；托盘新增「清除手动位置记忆」。
- **位置**：`autoplace.py` `_intent_key` / `_save_user_moved` / `clear_user_moved`

### 3. 与其他窗口工具共存，不再互抢
- **问题**：`EVENT_SYSTEM_MOVESIZEEND` 只认鼠标拖动，外部工具（如 `wb-panel`）或 Win+Shift+方向键挪的窗口会被 60 秒巡检拽回。
- **解决**：新增 `sweep_pullback`（关掉后巡检只管新窗口）、`ignore_titles`、`ignore_cmdlines` 三个配置项，可完全排除特定窗口或进程。
- **位置**：`autoplace.py` `sweep` / `_apply` / `apply`

### 4. 同一 exe 的不同实例可按 profile 分流
- **问题**：规则只匹配 exe 名 + 标题包含，独立 profile 的 Edge 看板与主浏览器同身份，只能靠不稳定标题区分。
- **解决**：规则新增 `cmdline`、`path` 条件；新增 `winapi.process_cmdline()` 读取进程命令行。
- **位置**：`winapi.py` `process_cmdline`、`autoplace.py` `_apply`

### 5. 三屏以上可精确指定目标屏
- **问题**：`pick_monitor` 只取非主屏第一块，无法指定具体显示器或按方位选屏。
- **解决**：`target` 支持 `monitor:N`、`device:\\.\DISPLAY2`，以及 `left` / `right` / `top` / `bottom`；设置页下拉同步。
- **位置**：`autoplace.py` `pick_monitor` / `valid_target`、`ui.html`

### 6. 「保存并应用」即时生效
- **问题**：`apply()` 只改配置，已有窗口要等最多 60 秒巡检才重排。
- **解决**：保存后立即入队一次全量重排。
- **位置**：`autoplace.py` `apply`

### 7. 小窗判定适配高分辨率屏
- **问题**：原按面积 <25% 判断，4K 屏上登录框可能超阈值被撑满，正常小窗也可能被误判。
- **解决**：改为面积比例 + 绝对宽高双阈值（`small_window_ratio` / `small_window_size`），规则可用 `small_window` 显式覆盖。
- **位置**：`autoplace.py` `_apply`

### 8. 本地设置页加访问控制
- **问题**：`127.0.0.1` 随机端口无鉴权，本机任意进程可 POST `/api/config` 改规则。
- **解决**：启动时生成随机访问令牌，`/api/*` 需带 `X-AutoPlace-Token` 头或 `?token=` 参数，无令牌/错令牌返回 403；设置页由托盘打开时自动带令牌。
- **位置**：`webui.py`、`ui.html`、`autoplace.py` `open_settings`

### 新增配置项（均为可选，旧 `config.json` 无需修改即可运行）

| 字段 | 默认值 | 说明 |
|---|---|---|
| `ignore_titles` | `[]` | 标题包含这些文字的窗口完全不接管 |
| `ignore_cmdlines` | `[]` | 命令行包含这些文字的进程完全不接管 |
| `sweep_pullback` | `true` | 巡检是否把被外部工具移走的窗口拉回；`false` = 只管新窗口 |
| `small_window_ratio` | `0.25` | 小窗面积比例阈值 |
| `small_window_size` | `[520, 400]` | 宽或高低于此值也按小窗处理（照顾 4K 屏） |

文档同步更新：`README.md`、`docs/使用手册.md`。
