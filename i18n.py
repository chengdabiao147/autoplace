"""AutoPlace 中英双语：中文原文为键，在输出边界统一翻译。

设计：
- 源码里的文案保持中文原文不变（内部注释/日志模板仍为中文）；
- 用户可见的出口（log / event / 托盘菜单与提示 / 气泡 / 命令行输出 / 设置页错误）
  统一调用 t()；英文模式下把中文原文换成英文，中文模式原样返回；
- 精确查表 → 模板匹配（%s/%d/%r 占位，已格式化的文本也能匹配）→ 片段替换兜底；
- 设置页前端的 ui.html 有自己的一份字典（同一套思路），两边独立。
"""
import re

_LANG = "zh"
_CJK = re.compile(r"[\u4e00-\u9fff]")


def normalize_lang(value):
    """把配置里的语言值归一成 "zh" 或 "en"（缺省中文）。"""
    v = str(value or "").strip().lower()
    return "en" if v.startswith("en") else "zh"


def get_language():
    return _LANG


def set_language(value):
    global _LANG
    _LANG = normalize_lang(value)


# 精确匹配：中文原句（不含占位符）-> 英文
ZH2EN = {
    # 托盘菜单
    "设置…": "Settings…",
    "重新载入配置": "Reload config",
    "查看日志": "View log",
    "检查更新": "Check for updates",
    "启用自动定位": "Enable auto-placement",
    "开机自启": "Start with Windows",
    "以管理员身份重启": "Restart as administrator",
    "清除手动位置记忆": "Clear manual position memory",
    "当前窗口 → 主屏": "Move window to primary screen",
    "当前窗口 → 副屏": "Move window to secondary screen",
    "当前窗口最大化": "Maximize window",
    "暂停 1 小时": "Pause for 1 hour",
    "撤销上次配置修改": "Undo last config change",
    "退出": "Exit",
    "已启用": "enabled",
    "已暂停": "paused",
    # 托盘提示 / 气泡
    "AutoPlace 运行中": "AutoPlace running",
    "AutoPlace 已暂停": "AutoPlace paused",
    "AutoPlace 以普通权限运行": "AutoPlace is running without administrator rights",
    "以管理员身份运行的程序（如部分游戏加速器）窗口无法移动。右键托盘图标 →「以管理员身份重启」即可。":
        "Windows of programs running as administrator (e.g. some game boosters) cannot be moved. "
        "Right-click the tray icon → \"Restart as administrator\".",
    "窗口事件监听失败": "Window event listener failed",
    "拖动监听失败": "Drag listener failed",
    "开机自启设置失败": "Failed to change autostart setting",
    "AutoPlace 已启动：先配置一个程序吧": "AutoPlace started: configure a program to get started",
    "默认所有窗口都保持原位。已打开设置页：右栏选程序 → 选屏幕（可选全屏）→ 点「保存并应用」。":
        "All windows stay where they are by default. The settings page is open: pick a program on the "
        "right → choose a screen (optionally fullscreen) → click \"Save & Apply\".",
    "检查更新失败": "Update check failed",
    "网络不可用或 GitHub 无法访问，请稍后再试。":
        "Network unavailable or GitHub unreachable; please try again later.",
    "已是最新版本": "You are on the latest version",
    "管理员重启失败：UAC 被拒绝，或当前账户不在管理员组":
        "Administrator restart failed: UAC denied or this account is not an administrator",
    "已发起管理员重启，旧实例退出": "Administrator restart requested; old instance exiting",
    # 事件日志
    "AutoPlace 已启动": "AutoPlace started",
    "窗口事件钩子安装失败，自动定位可能不生效":
        "Window event hook failed to install; auto-placement may not work",
    "用户拖动钩子安装失败，手动拖走的窗口可能被拉回":
        "Drag hook failed to install; manually moved windows may be pulled back",
    "值守拉起 成功": "Watchdog spawned",
    "值守拉起 失败": "Failed to spawn watchdog",
    "已从 config.json.bak 恢复配置": "Config restored from config.json.bak",
    "备份也不可用，使用默认值": "Backup unavailable, using defaults",
    "配置顶层不是对象，使用默认值": "Config root is not an object, using defaults",
    "关闭自启失败：计划任务需要以管理员身份才能删除":
        "Failed to disable autostart: the scheduled task needs administrator rights to delete",
    "开机自启已关闭。": "Autostart disabled.",
    "开机自启已安装（Run 键）。": "Autostart installed (Run key).",
    "开机自启已移除。": "Autostart removed.",
    "未获得管理员权限，已用普通权限登记开机自启（Run 键）。注意：这样启动的 AutoPlace 无法移动以管理员运行的程序的窗口。":
        "Administrator rights not granted; autostart registered for the current user (Run key). Note: "
        "AutoPlace started this way cannot move windows of elevated programs.",
    "值守补不上（当前环境禁止创建子进程），仅剩单进程运行":
        "Watchdog unavailable (child processes forbidden in this environment); running as a single process",
    "用户主动退出，值守不再拉起": "User quit; watchdog will not restart it",
    "配置已重新载入": "Config reloaded",
    "已清除手动位置记忆，窗口将按规则重新归位":
        "Manual position memory cleared; windows will be re-placed by the rules",
    "值守看到退出标志，结束": "Watchdog saw the exit flag, exiting",
    "已退出": "exited",
    "心跳停止": "heartbeat stopped",
    "接管成功，本进程转为活跃": "Takeover succeeded; this process is now active",
    "接管失败：活跃锁已被别的实例拿走": "Takeover failed: another instance took the active lock",
    "AutoPlace 已在运行，本进程转值守": "AutoPlace is already running; this process becomes the watchdog",
    "调试模式：规则与显示器信息如下": "Debug mode: rules and monitors follow",
    "已创建，登录时以管理员权限启动": "created; runs with administrator rights at logon",
    "创建失败，请以管理员身份重新执行本命令":
        "creation failed; re-run this command as administrator",
    "删除失败": "deletion failed",
    "已删除": "deleted",
    "界面语言已切换：English": "Interface language switched to English",
    "=== 显示器 ===": "=== Monitors ===",
    "[运行中]": "[running]",
    "界面语言已切换：中文": "Interface language switched to Chinese",
    # 移动失败原因
    "未知程序": "unknown program",
    "该程序以管理员身份运行，AutoPlace 权限不够；请以管理员身份启动 AutoPlace":
        "This program runs as administrator and AutoPlace lacks rights; start AutoPlace as administrator",
    "系统拒绝写入（错误 5），窗口可能由受保护进程托管":
        "Access denied (error 5); the window may be hosted by a protected process",
    "系统拒绝写入（错误 5）：该程序可能以更高权限运行，试试以管理员身份启动 AutoPlace":
        "Access denied (error 5): the program may run with higher privileges; try starting AutoPlace "
        "as administrator",
    "参数无效（错误 87）": "Invalid parameter (error 87)",
    "窗口句柄已失效（错误 1400）": "Invalid window handle (error 1400)",
    "位置没有生效（可能被程序立即改回）":
        "Position did not take effect (the program may reset it immediately)",
    "无": "none",
    # 设置页接口错误
    "参数错误": "Invalid parameter",
    "路径为空": "Path is empty",
    "只支持 exe 文件或文件夹": "Only .exe files or folders are supported",
    "未知操作": "Unknown action",
    "这个路径已经在列表里": "This path is already in the list",
    "列表里没有这个路径": "This path is not in the list",
    "写入配置失败": "Failed to write config",
    "配置必须是 JSON 对象": "Config must be a JSON object",
    "不是有效的 AutoPlace 配置（缺少 rules / default_target 等字段）":
        "Not a valid AutoPlace config (missing rules / default_target etc.)",
    "写入配置失败，已保留原配置": "Failed to write config; previous config kept",
    "写入配置失败，原配置未动": "Failed to write config; previous config unchanged",
    "没有可撤销的配置": "Nothing to undo",
    "已撤销上次配置修改": "Last config change undone",
    "缺少程序标识": "Missing program identifier",
    "目标屏无效": "Invalid target monitor",
    "当前版本不支持导入": "Import is not supported in this build",
    "当前版本不支持该操作": "This operation is not supported in this build",
    "当前版本不支持自定义扫描目录": "Custom scan folders are not supported in this build",
    "当前版本不支持": "Not supported in this build",
    "ui.html 缺失": "ui.html is missing",
    # 规则诊断 result
    "设置页窗口，不参与定位": "Settings window; not managed",
    "在忽略名单 ignore_exe 中": "In the ignore_exe list",
    "命中规则，但处于全屏保护（不移动）": "Rule matched, but fullscreen protection is active (not moved)",
    "命中规则但目标为「不干预」": "Rule matched; target is \"Leave alone\"",
    "未命中规则，默认不干预": "No rule matched; default is leave alone",
    "未命中规则，全屏保护": "No rule matched; fullscreen protection",
    "（用户手动拖过，已豁免）": " (manually moved by user, exempt)",
    # 默认屏幕名
    "主屏": "Primary",
    "副屏": "Secondary",
    "下屏": "Lower",
    "上屏": "Upper",
    "右屏": "Right",
    "左屏": "Left",
    "屏幕": "Screen",
    # WebView2 窗口/错误
    "AutoPlace 设置": "AutoPlace Settings",
    "WebView2Loader.dll 缺失": "WebView2Loader.dll is missing",
    "设置窗口创建失败": "Failed to create the settings window",
    "WebView2 初始化超时": "WebView2 initialization timed out",
    "成功": "OK",
    "失败": "failed",
}

# 模板：中文模板（含 %s/%d/%r 占位）-> 英文（用 {0} {1} 引用捕获组，顺序可重排）
# 顺序有意义：更具体的写法放前面。
TEMPLATES = [
    # 配置读写
    ("配置已迁移到 %s", "Config migrated to {0}"),
    ("配置迁移失败：%r", "Config migration failed: {0}"),
    ("配置读取失败，尝试备份：%s", "Failed to read config, trying backup: {0}"),
    ("修复 config.json 失败：%s", "Failed to repair config.json: {0}"),
    ("配置写入失败：%s", "Failed to write config: {0}"),
    ("配置历史写入失败：%s", "Failed to write config history: {0}"),
    ("同步 autostart 配置失败：%r", "Failed to sync autostart config: {0}"),
    # 计划任务 / 自启
    ("创建计划任务失败（需以管理员身份运行一次）：%s",
     "Failed to create scheduled task (run once as administrator): {0}"),
    ("清理旧自启项失败：%s", "Failed to remove old autostart entry: {0}"),
    ("已创建计划任务 %s：登录时以管理员权限启动",
     "Scheduled task {0} created: runs at logon with administrator rights"),
    ("删除计划任务 %s：成功", "Scheduled task {0} deleted"),
    ("删除计划任务 %s：%s", "Failed to delete scheduled task {0}: {1}"),
    ("自启设置失败：%s", "Failed to change autostart: {0}"),
    ("开机自启已安装：登录时以管理员权限启动（计划任务 %s）。",
     "Autostart installed: runs at logon with administrator rights (scheduled task {0})."),
    ("已发起管理员提权（%s）：请在 UAC 弹窗点「是」，确认后自动完成。",
     "Administrator elevation requested ({0}): click \"Yes\" in the UAC prompt to continue."),
    ("开机自启安装失败：UAC 被拒绝，且写入 Run 键也失败，详见 %s",
     "Autostart install failed: UAC denied and Run key write failed, see {0}"),
    ("关闭开机自启失败：计划任务需要管理员权限才能删除，详见 %s",
     "Failed to disable autostart: deleting the scheduled task needs administrator rights, see {0}"),
    ("开机自启安装失败，详见 %s", "Autostart install failed, see {0}"),
    ("开机自启移除失败，详见 %s", "Autostart removal failed, see {0}"),
    ("计划任务：%s", "Scheduled task: {0}"),
    # 启动 / 值守 / 语言
    ("启动失败 %s：%s", "Failed to start {0}: {1}"),
    ("启动失败 %s", "Failed to start {0}"),
    ("值守拉起 %s", "Watchdog spawn: {0}"),
    ("跳过结束 pid=%s：已不是 python 进程",
     "Skipping kill: pid={0} is no longer a python process"),
    ("主进程启动 pid=%s", "Main process started, pid={0}"),
    ("值守进程启动 pid=%s", "Watchdog process started, pid={0}"),
    ("活跃进程 %s %s，准备接管", "Active process {0} {1}, taking over"),
    ("心跳停止 %ss", "heartbeat stopped for {0}s"),
    ("活跃进程 %s 仍存活但心跳停止，结束它并接管",
     "Process {0} is still alive but its heartbeat stopped; ending it and taking over"),
    ("界面语言已切换：%s", "Interface language switched: {0}"),
    # 巡检 / 移动
    ("巡检移动 %s 个窗口", "Patrol moved {0} window(s)"),
    ("开机补扫移动 %s 个窗口", "Startup sweep moved {0} window(s)"),
    ("快捷动作：当前窗口 → %s", "Quick action: current window → {0}"),
    ("已暂停自动定位 %s 分钟", "Auto-placement paused for {0} minute(s)"),
    ("无法移动 %s 的窗口：%s", "Could not move window of {0}: {1}"),
    ("定位失败：%s", "Placement failed: {0}"),
    ("目标屏幕不存在：%s（当前可用：%s）",
     "Target monitor not found: {0} (available: {1})"),
    ("枚举窗口失败：%s", "Failed to enumerate windows: {0}"),
    ("系统错误 %s", "System error {0}"),
    ("保存被拒绝：无效的默认目标屏 %s", "Save rejected: invalid default target {0}"),
    # 诊断
    ("命中规则 → %s", "Rule matched → {0}"),
    ("未命中规则，走默认 → %s", "No rule matched; using default → {0}"),
    ("诊断失败：%r", "Diagnosis failed: {0}"),
    # 设置页接口
    ("规则已更新：%s 项", "Rules updated: {0} item(s)"),
    ("自定义扫描目录已更新：%s 项", "Custom scan folders updated: {0} item(s)"),
    ("已导入配置：%s 条规则", "Config imported: {0} rule(s)"),
    ("=== 应用 %s 个 ===", "=== Apps: {0} ==="),
    ("路径不存在：%s", "Path does not exist: {0}"),
    ("撤销配置：成功", "Config undone"),
    ("撤销配置：%s", "Undo config: {0}"),
    # 设置窗口打开
    ("设置服务启动失败：%s", "Settings server failed to start: {0}"),
    ("内嵌设置窗口启动失败：%s", "Embedded settings window failed to start: {0}"),
    ("内嵌 WebView2 不可用，改用浏览器打开设置页：%s",
     "Embedded WebView2 unavailable, opening settings in the browser: {0}"),
    ("未找到 Edge/Chrome，请手动打开 %s", "Edge/Chrome not found; open this URL manually: {0}"),
    ("清理设置页会话状态失败：%s", "Failed to clean settings session state: {0}"),
    ("打开浏览器失败：%s", "Failed to open the browser: {0}"),
    # 更新
    ("检查更新失败：%r", "Update check failed: {0}"),
    ("发现新版本 v%s（当前 v%s）", "New version v{0} available (current v{1})"),
    ("AutoPlace 有新版本 v%s", "AutoPlace update available: v{0}"),
    ("当前 v%s。右键托盘图标 →「检查更新」打开下载页。",
     "Current version v{0}. Right-click the tray icon → \"Check for updates\" to open the download page."),
    ("发现新版本 v%s", "New version v{0} available"),
    ("当前 v%s，正在打开下载页。", "Current version v{0}; opening the download page."),
    ("当前 v%s（最新 v%s）。", "Current version v{0} (latest v{1})."),
    # 崩溃
    ("崩溃：%s", "Crash: {0}"),
    ("线程崩溃 %s：%s", "Thread crashed {0}: {1}"),
    # 托盘异常提示
    ("AutoPlace 异常：%s", "AutoPlace error: {0}"),
    ("托盘图标注册失败（err=%s），只能靠开机自启再加一次",
     "Tray icon registration failed (err={0}); only autostart can add it again"),
    # 调试输出
    ("  显示器 %s %s 工作区 %s", "  Monitor {0} {1} work area {2}"),
    # WebView2
    ("设置窗口异常：%r", "Settings window error: {0}"),
    ("WebView2Loader.dll 加载失败：%r", "Failed to load WebView2Loader.dll: {0}"),
    ("WebView2 环境创建调用失败：%r", "WebView2 environment creation call failed: {0}"),
    ("WebView2 环境创建失败 0x%08X", "WebView2 environment creation failed: 0x{0}"),
    ("WebView2 控制器创建失败 0x%08X", "WebView2 controller creation failed: 0x{0}"),
    ("WebView2 控制器创建异常：%r", "WebView2 controller creation error: {0}"),
    ("WebView2 取 CoreWebView2 失败 0x%08X", "WebView2 get_CoreWebView2 failed: 0x{0}"),
    ("WebView2 导航异常：%r", "WebView2 navigation error: {0}"),
]

# 兜底：拼接文本中残留的固定中文片段（按出现顺序替换；避免过短的词）
FRAGMENTS = [
    ("启动失败 ", "Failed to start "),
    ("值守拉起 ", "Watchdog spawn: "),
    ("保存被拒绝：无效的默认目标屏 ", "Save rejected: invalid default target "),
]

_PLACEHOLDER = re.compile(r"%[-#0 +]*\d*(?:\.\d+)?[sdifrxXeEgGc%]")


def _compile_template(zh):
    """把含占位符的中文模板编译成正则（占位符 -> 捕获组）。"""
    out = []
    pos = 0
    for m in _PLACEHOLDER.finditer(zh):
        out.append(re.escape(zh[pos:m.start()]))
        tok = m.group(0)
        pos = m.end()
        if tok == "%%":
            out.append("%")
        else:
            out.append("(.+?)")
    out.append(re.escape(zh[pos:]))
    return re.compile("^" + "".join(out) + "$", re.S)


# 模板按中文模板长度从大到小排：带具体后缀（如「删除计划任务 %s：成功」）先匹配
_TEMPLATE_RES = []
for _zh_tpl, _en_tpl in sorted(TEMPLATES, key=lambda p: -len(p[0])):
    _TEMPLATE_RES.append((_compile_template(_zh_tpl), _en_tpl))

_FORMAT_INDEX = re.compile(r"\{(\d+)\}")


def _fill(en_tpl, groups, depth):
    def repl(m):
        i = int(m.group(1))
        if 0 <= i < len(groups):
            return _translate(groups[i], depth + 1)
        return ""
    return _FORMAT_INDEX.sub(repl, en_tpl)


def _translate(text, depth):
    if not isinstance(text, str) or not text:
        return text
    if not _CJK.search(text):
        return text
    hit = ZH2EN.get(text)
    if hit is not None:
        return hit
    if depth < 3:
        for rx, en in _TEMPLATE_RES:
            m = rx.match(text)
            if m:
                return _fill(en, m.groups(), depth)
    for zh, en in FRAGMENTS:
        if zh in text:
            text = text.replace(zh, en)
    return text


def t(text):
    """按当前界面语言翻译文本（中文模式原样返回；已翻译的英文再次调用不变）。"""
    if _LANG != "en" or not isinstance(text, str) or not text:
        return text
    return _translate(text, 0)


def join_labels(items):
    """按语言用顿号或逗号连接若干标签（如托盘异常原因）。"""
    sep = "、" if _LANG != "en" else ", "
    return sep.join(t(str(x)) for x in items)
