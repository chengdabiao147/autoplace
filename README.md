# AutoPlace

按程序名把窗口固定在指定屏幕上打开。多显示器环境下，让某个软件永远在主屏、另一个永远在副屏，不用每次手动拖。

Windows 10/11 · 纯 Python 标准库 · 零第三方依赖 · MIT

**语言**：[中文](#autoplace) · [English](#english)

> **第一次用？先看 [使用手册](docs/使用手册.md)。**
> README 是给开发者和查细节的人看的；手册从"我想解决什么问题"讲到怎么配、出问题怎么查、怎么卸干净，还给了三套可以直接照抄的配置。

> **打包版是未签名的开源 exe**：SmartScreen 提示「Windows 已保护你的电脑」时点「更多信息 → 仍要运行」；杀软误报同理放行（原因见文末「已知限制」）。不放心可用源码直接运行，或下载 Release 里的 `AutoPlace-source-v<版本>.zip` 自行构建。

![AutoPlace 设置界面](docs/screenshot.png)

## 特性

- **启动即定位**：同时监听窗口显示与标题变化，程序窗口一出现就移到目标屏，通常 0.4 秒内完成
- **按程序名配置**：`weixin.exe → 主屏`、`msedge.exe → 副屏`
- **同程序多窗口分流**：可加「标题包含 / 命令行包含 / 路径包含」条件，按 Edge profile 或启动参数把同一个 exe 的不同实例分到不同屏幕；**设置页内置多规则编辑器**——任一行点「编辑」即可增删规则、改条件、用 ↑↓ 调整匹配顺序，单条/数组自动互转，不必手改 JSON
- **指定具体屏幕**：除主屏/副屏外，支持 `monitor:2`、`device:\\.\DISPLAY2`、方位（左/右/上/下），三屏以上也能精确分配
- **与别的窗口工具共存**：可按标题/命令行排除窗口，或关掉巡检纠偏，避免和其他置屏工具互相抢
- **登录后才出主界面的软件**：识别「用户亲手拖动」和「软件自己改位置」，登录框变主界面时会重新铺一次
- **支持 UWP / 商店应用**：按窗口 AUMID 匹配，计算器、系统设置这类也能指定屏幕
- **认得出壳进程**：WeGame 的窗口其实属于 `browser.exe`，百度网盘属于 `BaiduNetdiskUnite.exe`。按父进程链回溯，配启动器的名字也能命中
- **「没配规则的程序」一目了然**：设置页右栏「未配置程序」列出扫描结果和最近打开却没命中规则的真实窗口进程；选好目标屏，保存后自动进入左栏（不会先把未配置项混进配置列）
- **自动最大化**：可让目标窗口直接铺满目标屏；归位经 `SetWindowPlacement` 完成，不抢当前前台焦点
- **全屏窗口默认不打扰**：无边框 / 独占全屏窗口、全屏模拟器与全屏视频默认原样不动（避免退出全屏、黑闪）；规则里设 `fullscreen: "move"` 才移动
- **布局预设**：每条规则可选 `layout`——最大化、铺满工作区、保持尺寸居中、铺满整屏（盖任务栏）、左右/上下半屏、四象限、自定义 `rect`（像素或百分比，如 `[0,0,"50%","100%"]`）；`force_max: true` 可忽略小窗判定强制最大化
- **规则引擎增强**：`title` / `cmdline` / `path` 支持 `* ? []` 通配；新增窗口类条件 `class`、全局兜底规则 `"*"`、单条规则 `enabled: false` 与 `delay_ms` 延迟生效
- **更稳的身份识别**：任意 WindowsApps 进程/窗口都会读 AUMID（Win11 商店应用规则可命中）；每 2 秒记录进程表历史，启动器瞬退也能回溯父链
- **稳定显示器 ID 与回退**：每块屏带 `stable`（`mid:…`）标识，目标可写 `id:mid-…`，换接口重排 `\\.\DISPLAYn` 也不丢；主目标缺失时可用 `fallback` 回退到主屏/副屏
- **不抢焦点、边界更严**：最小化还原改走 `SetWindowPlacement(SW_SHOWNOACTIVATE)`（失败才退回并归还焦点），并监听最小化结束事件；每次移动后校验窗口四边是否完整落在目标区域，越界会重试并如实报告
- **规则诊断与诊断包**：设置页「规则诊断」逐个窗口说明命中/未命中原因；「导出诊断包」生成脱敏 JSON（不含路径、标题、程序名）
- **快捷动作**：`Ctrl+Alt+1/2/3` 把当前窗口送到主屏/副屏/最大化；托盘菜单含「暂停 1 小时」「撤销上次配置修改」，配置每次保存前保留快照可撤销；休眠恢复时不再误判主进程卡死
- **扫描本机应用**：八个来源合并（运行中 / 手动添加 / 开始菜单 / 桌面快捷方式 / 卸载注册表 / Program Files 浅层 / 其他磁盘浅层 / 系统「所有应用」列表），结果缓存 30 秒，界面里下拉选屏幕即可
- **手动补充扫描**：列表里找不到的程序，点「添加程序…」填 exe 路径或「添加文件夹…」把整个目录（含子目录里的绿色软件）加进扫描范围，路径记在 `scan_dirs` 里，设置页以标签展示、可随时移除
- **列表去噪**：来自系统「所有应用」的系统组件与商店应用（约六成扫描项）默认收起，只列桌面软件；需要时勾选「显示系统/商店应用」，状态记在浏览器本地
- **中英双语**：设置页顶部「界面语言」可选 中文 / English（或 `config.json` 里 `"language": "en"`），设置页、托盘菜单与气泡、事件日志一起切换；默认中文
- **双栏设置页**：左栏「已配置规则」、右栏「未配置程序」，右栏选屏保存即生效；界面跟随系统深浅色（浅色为 Win11 风格）；重复点击只出现一个设置窗口
- **设置页看排障**：页面底部「最近事件」直接显示最近 15 条 `events.log`（启动 / 接管 / 移动失败 / 错误），最新在最上面，随状态轮询自动刷新，不用再去翻日志文件
- **屏幕命名**：按 Windows 显示器设备名（`\\.\DISPLAY1/2…`）绑定别名，规则与分辨率、排列顺序解耦；顶部显示的是真实物理分辨率（如 1920×1080），设置窗口最大化铺满目标屏工作区
- **开机补扫**：启动后先处理所有已存在的窗口，比本工具启动更早的自启程序也能归位
- **定时巡检**：每 60 秒复查一遍，已经被你拖走的窗口不会被拽回来；手动位置记忆永久落盘（不再 30 天过期），重启后仍生效，只按条数上限淘汰，托盘「清除手动位置记忆」可清空。可关掉巡检纠偏，只管新出现的窗口
- **自动纠偏**：部分软件会抢回自己的记忆位置，真正移动窗口后在 120ms / 900ms 各校正一次（已就位的窗口不重复复查）
- **边界健壮**：规则键/条件字段大小写自动归一；配置校验类型、事务式保存（写盘失败不改内存），自动保留 `config.json.bak`；目标显示器不存在时写日志而不是静默失效；最小化窗口不触碰
- **权限引导**：首次以普通权限启动时用托盘气泡提示一次；引擎检测到管理员进程的窗口挪不动时，设置页顶部出现提示条，可一键「以管理员身份重启」
- **首次启动引导**：还没配置任何规则时启动，托盘气泡提示并自动打开设置页，页顶给出「三步开始用」（右栏选程序 → 选屏/全屏 → 保存并应用）；已配置过规则的老用户不打扰
- **开机自启一键装**：`AutoPlace.exe --install-autostart`（未提权时自动弹 UAC 提权重启自身，直接注册「登录时以最高权限运行」的计划任务）；`AutoPlace.exe --uninstall-autostart` 一键取消；源码版 `python autoplace.py --install-autostart` 同理
- **配置导入导出**：设置页右上角导出当前配置为 JSON；导入时整份校验、覆盖生效，旧配置自动留成 `config.json.bak`
- **设置页内置 WebView2 窗口**：用系统 WebView2 Runtime 在程序内直接显示设置页（Win11 自带；Win10 装过 Edge 就有），不依赖外部浏览器、不弹地址栏；缺少运行库或初始化失败时自动回退到 Edge/Chrome 应用窗口，再不行打印地址手动打开
- **检查更新**：启动约 6 秒后后台查 GitHub 最新 Release（结果缓存 24 小时，只取 tag 与链接），有新版本托盘气泡提示一次；托盘右键「检查更新」可立即查询并打开下载页
- **免 Python 打包版**：Releases 提供 `AutoPlace-v<版本>-win64.zip`（PyInstaller onedir），解压双击 `AutoPlace.exe` 即用
- **常驻托盘**：不占任务栏，右键图标开关、改设置、看日志、退出
- **双进程互监**：活跃进程旁边常驻一个值守进程，活跃进程崩溃或被任务管理器结束，值守在 15 秒内**原位接管**（自己变成活跃进程，不依赖再开新进程）
- **分辨率全动态读取**：不写死任何屏幕尺寸，换显示器不用改配置

## 快速开始

**方式一：下载打包版（无需 Python）**

到 [Releases](https://github.com/chengdabiao147/autoplace/releases/latest) 下载 `AutoPlace-v<版本>-win64.zip`，解压到任意目录（如 `D:\Tools\AutoPlace`），双击 `AutoPlace.exe` 即可。`AutoPlace.exe` 依赖旁边的 `_internal` 文件夹，整个 `AutoPlace` 目录要一起保留。

- 仅支持 Windows 10/11 x64，无需安装 Python。
- 首次运行 SmartScreen 可能提示「Windows 已保护你的电脑」→ 点「更多信息」→「仍要运行」；杀软误报同理放行（原因见下方说明）。
- **开机自启一键装**：在解压目录的终端执行 `AutoPlace.exe --install-autostart`（会弹一次 UAC，自动注册「登录时以最高权限运行」的计划任务）；取消用 `AutoPlace.exe --uninstall-autostart`。
- **首次启动引导**：还没配置任何规则时，启动会自动打开设置页并在顶部给出「三步开始用」提示；已经有规则的老配置不打扰。
- 打包版与源码版功能一致，配置同样在 `%LOCALAPPDATA%\AutoPlace`，两者可以混用。

**方式二：从源码运行（需要 Python 3.9+）**

**前置要求**

| 项 | 要求 |
|---|---|
| 系统 | Windows 10 或 Windows 11（x64） |
| Python | **3.9 及以上，且 `pythonw.exe` 在 PATH 里**。Windows 不预装 Python，需自己装 |
| 显示器 | **至少两块**。单屏用不上（程序不会崩，但也没有可切换的目标） |
| 设置页窗口 | 系统 WebView2 Runtime（Win11 自带，Win10 装过 Edge 即有）；不可用时回退到 Edge/Chrome，都没有则手动在任意浏览器打开 `http://127.0.0.1:<端口>/` |

装 Python 时务必勾选 **Add Python to PATH**，否则 `start.bat` 会提示找不到 `pythonw.exe`。

```bat
git clone https://github.com/chengdabiao147/autoplace.git
cd autoplace
pythonw autoplace.py
```

也可以直接双击 `start.bat`（它会同时拉起活跃进程和值守进程）。

**首次运行不会动你任何窗口**：`config.json` 生成时默认「不干预」，需要你自己在设置页选好每个程序的去处，再点「保存并应用」。这是刻意设计——装完就被自动接管所有窗口的体验很吓人。

> **程序目录可以放在任何位置**，包括 `C:\Program Files`。配置和运行数据都在 `%LOCALAPPDATA%\AutoPlace`，程序目录本身只读也能跑。旧版放在程序目录的 `config.json` 会在首次启动时自动迁移过去。

> **杀软可能报警**。它会全系统监听窗口显示事件、调整窗口位置、写开机自启注册表项，启发式引擎容易觉得可疑。放行即可，源码全部可读。

启动后托盘出现**双显示器图标**（紫青渐变底、两台显示器：左边空心、右边实心——被送到副屏）。右键 → **设置…** 打开配置页。

> Windows 11 默认把新图标折叠进 `^` 里，没看到就往任务栏右上的 `^` 展开找一下，或者把它拖到常显区域。

首次使用建议：

1. 打开设置页，确认顶部显示的主屏/副屏尺寸正确
2. 在列表里给常用软件选好目标屏
3. 点「保存并应用」，规则立即生效，不用重启

## 托盘菜单

| 项 | 作用 |
|---|---|
| 设置… | 打开配置页 |
| 重新载入配置 | 手改过 `config.json` 后用它刷新 |
| 清除手动位置记忆 | 忘掉此前手动拖过的窗口，按规则重新归位 |
| 查看日志 | 用记事本打开 `events.log`，启动/接管/退出/崩溃都记在这 |
| 启用自动定位 | 勾选框，临时全局关闭/开启 |
| 开机自启 | 勾选框，写入 `HKCU\...\Run`。**首次安装默认关闭**，需要就自己勾 |
| 退出 | 完全退出进程 |

## 图标

![图标各尺寸预览](tools/icon-preview.png)

托盘图标是仓库里的 `icon.ico`，含 16/20/24/32/40/48/64/128/256 九档，系统按当前 DPI 自动取合适的那一档。找不到这个文件时才回退成绘制的纯色方块。

想换风格就改 `tools/make_icon.py` 顶部两个开关，再重新生成：

| 开关 | 取值 |
|---|---|
| `STYLE` | `light` 亮底深图形（深色任务栏上最醒目，默认）/ `dark` 深底亮图形 |
| `BACKDROP` | `True` 带圆角底色 / `False` 透明底 |

```bash
py -3 -m pip install pillow     # 只有生成图标时需要
py -3 tools/make_icon.py        # 覆盖 icon.ico，并输出 tools/icon-preview.png 供预览
```

**运行时不依赖 Pillow**，装完图标把 `tools/` 删掉照样能跑。

## 本地实测脚本（可选）

`tools/test_batch.py` 用来验证「规则到底有没有生效」：逐条启动程序，量窗口最终落在哪块屏，三态输出 `OK / WARN / FAIL`。

它需要一份用例表 `tools/cases.json`（**不入库**，因为里面是你本机程序的绝对路径）：

```bash
cp tools/cases.example.json tools/cases.json   # 然后按需改成自己的程序
py -3 tools/test_batch.py                      # 跑全部
py -3 tools/test_batch.py --only 记事本 Edge    # 名字或路径里含关键字即可
```

用例字段：

| 字段 | 必填 | 说明 |
|---|---|---|
| `name` | 否 | 显示名，省略则取 exe 文件名 |
| `launch` | 是 | 普通程序写绝对路径；UWP / 商店应用写 `shell:<AUMID>` |
| `expect` | 否 | `primary` 主屏 / `secondary` 副屏 / `keep` 保持原位（不移动、不改尺寸），默认 `secondary` |
| `source` | 否 | 期望由 `rule`（命中规则）、`default`（走兜底）还是 `none`（不干预）达成，默认 `default` |
| `wait` | 否 | 等窗口出现的最长秒数，默认 60 |
| `note` | 否 | 备注，只显示在结果里 |

`expect: keep` 对应当前默认的 `default_target: none`（未配置应用保持原位）：对比窗口刚出现时与稳定后的矩形，同屏且中心偏移 / 尺寸差都不超过 8px 才算通过；启动即最小化的窗口直接判无法判定。

判定不只看位置：位置对、但 `events.log` 点名这个 exe 移动失败（提权进程挪不动）时打 `WARN`，避免把「程序自己记住了上次位置」误判成通过。

## 纯逻辑测试（无需启动应用）

`tools/test_logic.py` 只测纯逻辑（48 个用例）：目标屏解析、屏幕默认命名、规则归一化与匹配、配置字段校验、`recheck_ms` 校验、孤儿保活、扫描来源与 `pick_best_main_exe`、手动扫描目录 `from_custom_dirs`、`scan_dirs` 合并去重、手动位置记忆永不过期与 200 条上限、事件日志尾行读取、`test_batch` 的 `keep` 判定。不启动任何程序、不读写你的配置，秒级跑完，已接入 GitHub Actions（`.github/workflows/tests.yml`）。

```bash
python tools/test_logic.py
```

## 打包免 Python 版（开发者）

```bash
pip install pyinstaller
python tools/build_exe.py --zip     # 产物：dist/AutoPlace/AutoPlace.exe 与 dist/AutoPlace-v<版本>-win64.zip
```

打包用 PyInstaller onedir 模式（`--windowed`），`ui.html` 与 `icon.ico` 一并打进 `_internal`；程序检测到 `sys.frozen` 后，值守进程、开机自启计划任务、管理员重启都改为直接启动 `AutoPlace.exe`。版本号只在 `autoplace.py` 的 `APP_VERSION` 与 `tools/version_info.txt` 两处维护。

## 配置

`config.json` 在 `%LOCALAPPDATA%\AutoPlace\config.json`，由程序自动生成，也可以手改后用托盘「重新载入配置」刷新。首次生成时 `default_target` 是 `none`（不干预），在设置页改完保存后会写回具体值。

```json
{
  "enabled": true,
  "default_target": "secondary",
  "default_maximize": true,
  "rules": {
    "weixin.exe": { "target": "primary", "maximize": false },
    "msedge.exe": [
      { "cmdline": "--user-data-dir=.*other-tool", "target": "secondary", "maximize": false },
      { "title": "工作", "target": "primary", "maximize": true },
      { "target": "secondary" }
    ],
    "uwp:Microsoft.WindowsCalculator_8wekyb3d8bbwe!App": { "target": "secondary" }
  },
  "ignore_exe": ["applicationframehost.exe", "textinputhost.exe"],
  "ignore_titles": [],
  "ignore_cmdlines": [],
  "hidden_exe": [],
  "scan_dirs": ["D:\\Games\\MyPortableApp", "D:\\Games\\App\\app.exe"],
  "monitor_names": { "\\\\.\\DISPLAY1": "主屏", "\\\\.\\DISPLAY2": "下屏" },
  "sweep_pullback": true,
  "small_window_ratio": 0.25,
  "small_window_size": [520, 400],
  "recheck_ms": [120, 900],
  "autostart": true
}
```

| 字段 | 说明 |
|---|---|
| `default_target` | 名单外程序的去处：`primary` / `secondary` / `none` / `left` / `right` / `top` / `bottom` / `monitor:N` / `device:\\.\DISPLAY2` / `id:mid-…`（稳定 ID） |
| `default_maximize` | 默认是否最大化 |
| `config_version` | 配置版本（当前 `2`）；旧配置读入时自动补齐，不影响已有规则 |
| `rules` | 按 exe 文件名匹配（不区分大小写，载入时统一成小写）。`target` 同上；`maximize` 可单独覆盖；键 `"*"` 为全局兜底规则（排在具体规则之后） |
| `rules[].layout` | 可选布局：`max` / `fill` / `keep`（保持尺寸居中）/ `cover`（铺满整屏含任务栏）/ `left` / `right` / `top` / `bottom` / `topleft` / `topright` / `bottomleft` / `bottomright` / `custom`（配合 `rect: [x,y,w,h]`，像素或 `"50%"`） |
| `rules[].force_max` | 可选，`true` 时忽略小窗判定，按全屏/布局强制处理 |
| `rules[].class` | 可选，窗口类名条件（包含或通配，如 `Chrome_WidgetWin_*`） |
| `rules[].enabled` / `rules[].delay_ms` / `rules[].fallback` | 可选：`enabled: false` 临时停用；`delay_ms` 延迟 1–10000ms 生效；`fallback` 目标屏缺失时回退到 `primary` / `secondary` 等 |
| `rules[].title` | 可选，窗口标题包含这段文字才应用该条规则（不区分大小写，支持 `* ? []` 通配） |
| `rules[].cmdline` | 可选，进程命令行包含这段文字才命中（用于区分同一 exe 的不同 profile / 启动参数） |
| `rules[].path` | 可选，exe 完整路径包含这段文字才命中 |
| `rules[].small_window` | 可选，`true`/`false` 显式覆盖小窗自动判定 |
| `rules[].fullscreen` | 可选，`skip`（默认）/ `move`：窗口为无边框全屏（无标题栏且外框贴合所在显示器 `rcMonitor`，容差 4px）时是否跳过。默认跳过，不移动也不记失败 |
| `rules` 写成数组 | 同一 exe 多条规则，**按顺序**取第一条条件命中的；不写条件的当通配，一般放最后兜底。设置页「编辑」可直接增删、改条件、调顺序 |
| `uwp:<AUMID>` | UWP / 商店应用的规则键。**不用手抄**：设置页里这些应用会以 `UWP ·` 标记直接列出，下拉选屏幕即可 |
| `ignore_exe` | 永不处理这些进程的窗口 |
| `ignore_titles` / `ignore_cmdlines` | 标题或命令行命中即完全不接管（适合避开别的窗口工具管理的窗口） |
| `hidden_exe` | 设置页里隐藏的扫描项（仅影响列表显示，不在 `apps` 外过滤；可在高级里恢复） |
| `scan_dirs` | 设置页「添加程序… / 添加文件夹…」写入的自定义扫描来源：exe 文件直接收下；文件夹根目录有 exe 时只认该程序，否则按应用集合目录逐个第一层子目录挑主程序（目录名对不上时取体积最大的 exe）。去重忽略大小写，失效路径自动忽略 |
| `monitor_names` | 显示器设备名 → 自定义别名（设置页「命名屏幕」写入） |
| `language` | 界面语言：`zh`（默认，中文）或 `en`（English）；也可在设置页顶部下拉切换，托盘菜单/气泡/事件日志一并切换 |
| `sweep_pullback` | 巡检是否把被外部工具移走的窗口拉回；`false` = 只管新窗口 |
| `small_window_ratio` / `small_window_size` | 小窗判定阈值：面积占比低于 `small_window_ratio`，或宽、高均低于 `small_window_size` 时按小窗处理（只挪位置不撑满）；规则可用 `small_window` 显式覆盖 |
| `recheck_ms` | 移动后补校正的两个时间点（默认 `[120, 900]` 毫秒，必须升序）；已就位的窗口不再复查 |

配置写入是事务式的：`apply()` 校验类型并写临时文件，成功才原子替换并更新运行配置，失败保持内存/磁盘旧值；覆盖前自动保留 `config.json.bak`，`config.json` 损坏或类型不合法时启动会自动尝试 `.bak` 并逐字段回落默认值。

主屏/副屏按**系统设置里的主显示器**自动判定，不需要填坐标；设置页顶部显示的真实分辨率取自 `rcMonitor`（物理像素），最大化使用工作区。

### 登录后才出主界面的软件

很多软件（Electron / WPF / Tauri）登录页和主界面是**同一个窗口**，登录成功只是换了内容、尺寸变大，然后自己把位置恢复到上次关闭的地方。这种情况：

1. 用户亲手拖动/缩放窗口 → 按 `exe|标题` 记入 `user_moved.json`，永不回拉且跨重启生效（靠 `EVENT_SYSTEM_MOVESIZEEND` 事件识别，只有人手操作会触发）
2. 窗口**非用户操作**地突然变大 25% 以上 → 判定为「登录框变成了主界面」，重新铺满目标屏
3. 小窗口（面积占比低于 `small_window_ratio`，或宽、高均低于 `small_window_size`，如登录框、确认框）只挪位置不撑满，避免把对话框拉成全屏

## 保活

启动后同时存在两个进程，互相盯着：

| 角色 | 文件 | 行为 |
|---|---|---|
| 活跃 | `main.pid` + `autoplace.alive`（每 10 秒刷新） | 跑托盘、窗口钩子、定位引擎 |
| 值守 | `watchdog.pid` + `watchdog.alive`（每 15 秒刷新） | 只看活跃进程是否还在、心跳是否停 |

- 活跃进程没了或心跳停 90 秒以上 → 值守**原地接管**：自己拿活跃锁、建托盘、装钩子，不新开进程，所以即使环境禁止创建子进程也能复活
- 值守掉了 → 活跃进程 15 秒内补一个，补不上会记一条事件日志（某些受限环境不允许再往下创建进程）
- 托盘「退出」会写 `disabled.flag`，值守看到就收工，不会再拉起
- 开机自启有两条路，二选一，不会同时挂两个实例：
  - 默认写注册表 `HKCU\...\Run`，指向 `pythonw autoplace.py`，**普通权限**
  - 或者托盘右键「以管理员身份重启」——重启后它自己注册计划任务（登录时以最高权限运行），以后开机就是管理员。计划任务和 Run 键互斥，建任务时会自动删掉 Run 键
- 进程一启动就自动拉值守

状态文件都在 `%LOCALAPPDATA%\AutoPlace\`：

```
config.json       你的规则（删了等于恢复出厂）
user_moved.json   手动拖过的窗口记忆（重启后仍不回拉；托盘菜单可清除）
autoplace.alive   活跃进程心跳（10 秒）
watchdog.alive    值守进程心跳（15 秒）
main.pid          活跃进程 pid
watchdog.pid      值守进程 pid
disabled.flag     存在 = 用户主动退出过，别拉起
events.log        启动 / 接管 / 补值守 / 退出 / 崩溃 / 移动失败原因，200KB 滚动
```

想让它彻底停下来：托盘右键 →「退出」，或先建一个 `disabled.flag` 再结束进程。

## 工作原理

```
SetWinEventHook(EVENT_OBJECT_SHOW)        监听顶层窗口显示
SetWinEventHook(EVENT_OBJECT_NAMECHANGE)  监听标题变化（兜住先显示空白、后设标题的窗口）
        ↓
回调只做两件事：过滤子控件、把窗口句柄塞进队列（不阻塞消息循环）
        ↓
工作线程取句柄 → 查 exe 名 → 匹配规则 → 算目标屏
        ↓
SetWindowPos 到目标屏工作区 + 按需最大化
        ↓
120ms / 900ms 后各复查一次（仅在实际移动过窗口后），位置不对就再校正
```

在此之上还有两道兜底：

```
启动后 1 秒     补扫所有已存在的顶层窗口（钩子装之前就开着的程序靠这一步）
之后每 60 秒    巡检一次，复查全部现存窗口（已就位的放过，漂移出去的拉回）
```

巡检默认会拉回被外部工具或系统快捷键（Win+Shift+方向键）移走的窗口；你亲手拖过的窗口按 `exe|标题` 记在 `user_moved.json` 里，巡检不会碰它。不想和外部窗口工具互抢时，把 `sweep_pullback` 设为 `false`（或设置页取消勾选「巡检纠偏」），巡检就只处理从没见过的新窗口。窗口关闭后，其记录会在下一轮巡检时清空。

副屏在开机早期可能还没被系统枚举到，这时不会直接丢弃窗口，而是 1.5 秒后重试，最多 3 次。

设置页是本地 `http.server` + 单页 HTML，只监听 `127.0.0.1` 的随机端口，默认由程序内嵌 WebView2 窗口（`webview2.py`，纯 ctypes 调用系统 WebView2 Runtime，用户数据放在 `%LOCALAPPDATA%\AutoPlace\webview2`）显示并铺满副屏工作区；检测不到 WebView2 Runtime 或初始化失败时，本次运行自动回退到 Edge/Chrome 的无地址栏应用窗口（独立 profile 放在 `%LOCALAPPDATA%\AutoPlace\browser`），再不行打印地址手动打开。每次打开都会生成随机访问令牌，只放行带令牌的请求。除启动后查一次 GitHub 最新版本号（约 6 秒后，结果缓存 24 小时；托盘「检查更新」可手动触发）外，不发起其他外部请求，更新检查也不上传本机信息。设置页同时只保留一个窗口：再次点击托盘「设置…」会复用并置前已有窗口；启动中的连点被忽略，慢机也不会双开。设置页刷新程序列表走 30 秒缓存，只有 `/api/rescan` 才重新全量扫描；目标显示器找不到时 `events.log` 会记 `目标屏幕不存在：…`，不再静默失效。

## 已知限制

这几条是 Windows 本身的限制，不是 bug：

- **管理员权限的程序移不动**：Windows 的 UIPI 机制禁止低完整性级别进程操作高完整性级别进程的窗口，普通权限下 `SetWindowPos` 会被拒绝（错误 5）。首次失败时 `events.log` 会写明是哪个程序、什么原因，随后按 exe 静默 30 分钟，不反复重试也不刷日志。托盘右键「以管理员身份重启」可提权并自动注册计划任务（登录时以最高权限运行，之后不再弹 UAC，取决于系统 UAC 档位）；也可手动在管理员终端（`Win+X` →「终端(管理员)」）整段粘贴命令（不新建 .ps1/.bat 脚本）：结束旧实例 → 注册 `RunLevel Highest` 的登录计划任务 → 删旧 `Run` 键 → 立即启动，完整命令见 [使用手册 · 开机自启](docs/使用手册.md#开机自启)。不这么做的代价就是这类窗口留在原屏
- **启动器和壳进程**：有些程序的窗口不属于你双击的那个 exe。WeGame 的窗口在 `browser.exe`、百度网盘在 `BaiduNetdiskUnite.exe`、WPS 在 `wps.exe`。工具会沿父进程链找配了规则的祖先（WeGame / 百度网盘能覆盖到），但**启动器退出了、主进程独立启动的（WPS、雷神加速器）追不到父链** —— 这时用设置页的「最近打开、但没配规则的程序」，点一下「→ 副屏」就把真实的 exe 加进规则
- **少数 UWP / 商店应用移动后内部布局错乱**：这类窗口由系统代管，位置改了但内部元素可能没跟着重排，最大化一次再还原通常能恢复
- **绿色免安装软件扫不到**：没快捷方式、不在桌面、不在 Program Files / 其他磁盘里且主程序名与所在目录名对不上、当前也没运行的 exe，列表里不会出现 —— 在设置页点「添加程序…」直接指定它的 exe，或「添加文件夹…」把所在目录加入扫描（写入 `scan_dirs`），也可以手写 exe 名进 `rules`
- **部分软件会抢回位置**：已经加了两次校正，仍有极个别程序抢赢

## 常见问题

**杀毒软件报毒？**
正常。全局窗口钩子 + 写注册表自启 + 常驻后台，这三点组合是杀软判定可疑行为的典型特征。源码全部公开、只用 Windows 官方 API、不联网、不读用户数据。不放心就直接跑源码，不要用打包好的 exe。

**装好了，但打开程序什么反应都没有？**
正常，首次运行默认「不干预」。打开托盘右键 → 设置…，在底部把「名单外的程序默认放到」选成副屏（或主屏），或者逐行给程序指定去处，点「保存并应用」后新开的窗口才会被接管。

**设置页打开是空白 / 打不开？**
先看 `%LOCALAPPDATA%\AutoPlace\events.log`：若写着「内嵌 WebView2 不可用」，说明系统缺 WebView2 Runtime 或初始化失败，程序会自动改用 Edge/Chrome 窗口；两者都没有时会在终端里打印 `http://127.0.0.1:<端口>/?token=…`，复制到任意浏览器打开即可。想恢复内置窗口，装一下微软官方的 WebView2 Evergreen Runtime（Win11 一般自带）。

**换了显示器，规则要重配吗？**
不用。屏幕尺寸全部运行时读取，`primary` / `secondary` 也是按系统主显示器动态判定的。但按 `device:\\.\DISPLAYn` 绑定的规则依赖 Windows 设备编号：换接口/拆屏后编号可能变化，此时 `events.log` 会记一条 `目标屏幕不存在：…`，打开设置页重新选（或用「命名屏幕」按设备名确认）即可。

**为什么点「保存并应用」后没反应？**
保存后会立即重排一次现存窗口。若这个窗口是你亲手拖过的，它的位置会被尊重（记忆存放在 `user_moved.json`，重启后仍生效）；想让它重新按规则归位，用托盘「清除手动位置记忆」。

**开机时有些程序留在主屏没被移过去？**
旧版本会漏——它启动得比那些自启程序晚，而窗口显示事件早就过去了。现在启动后 1 秒会补扫所有已存在的窗口，这种漏管不会再有。如果仍有程序死活不动，多半是以管理员权限运行的进程，见上面的「已知限制」。

**我把它拖到别的屏幕，它自己又跳回去了？**
手动拖动会被记住（并落盘到 `user_moved.json`），巡检和标题变化事件都不再碰它。但如果是别的窗口工具或系统快捷键（Win+Shift+方向键）把窗口移走，工具无法区分；不想被拉回的话，在设置页关掉「巡检纠偏」，或把那个窗口的标题/命令行填进「忽略」名单。

**任务管理器里结束进程，它又回来了？**
正常，值守进程接管了。要彻底关掉请用托盘「退出」，它会写退出标记，值守不再拉起。

## 卸载

四步，顺序别乱（先停进程，否则会自己复活）：

1. **托盘右键 → 退出**。它会写退出标记，值守进程不再拉起。直接在任务管理器结束进程会立刻被接管
2. **取消开机自启**：托盘里点一次「开机自启」取消勾选，或运行 `pythonw autoplace.py --uninstall`
3. **删掉程序目录**
4. **删掉数据目录** `%LOCALAPPDATA%\AutoPlace`——配置、心跳文件、事件日志、设置页用的浏览器 profile 都在这，**约 60~90 MB**，不删会一直留着。**注意配置也在这，删了就没了**

第 4 步可以直接粘贴（确认路径无误再执行）：

```powershell
Remove-Item -Recurse -Force "$env:LOCALAPPDATA\AutoPlace"
```

想确认自启项已清干净：

```powershell
Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name AutoPlace -ErrorAction SilentlyContinue
```

没有输出就说明清掉了。

## English

AutoPlace pins each program's windows to a chosen monitor on multi-monitor Windows 10/11 setups. Pure Python standard library — zero third-party dependencies, no network access, MIT licensed. The detailed manual is in Chinese; this section covers everything needed to use and configure it. ([中文说明](#autoplace))

### Features

- **Place on show**: hooks `EVENT_OBJECT_SHOW` and `EVENT_OBJECT_NAMECHANGE`, placing windows as soon as they appear (typically within 0.4 s).
- **Per-program rules**: `weixin.exe → primary`, `msedge.exe → secondary`; optional `title` / `cmdline` / `path` conditions split instances of the same exe (e.g. by Edge profile); `uwp:<AUMID>` covers Store apps; rules can be a list of condition-ordered rules. A built-in **multi-rule editor** (click 编辑 on any configured row) lets you add/remove rules, edit conditions and reorder them with ↑↓ — single rule ↔ list is converted automatically.
- **Named monitors**: top-of-page shows **physical resolutions** (e.g. `1920×1080`); name monitors by Windows device (`\\.\DISPLAY1`, `\\.\DISPLAY2`, …); targets support `primary` / `secondary` / `none` / `left` / `right` / `top` / `bottom` / `monitor:N` / `device:\\.\DISPLAYn`.
- **Bilingual UI (中文 / English)**: pick **界面语言** at the top of the settings page (or set `"language": "en"` in `config.json`); the settings page, tray menu, balloons and event log all switch together (default Chinese).
- **Two-column settings UI**: left = configured rules, right = unconfigured programs (scanned from running windows, manually added paths, Start Menu and Desktop shortcuts, Uninstall registry, shallow scans of Program Files and other fixed drives, and `shell:AppsFolder`). Pick a target and 全屏 on the right and save — it moves to the left and applies instantly. Store/system apps from “All apps” are **hidden by default** (~60 % of scan entries); tick **显示系统/商店应用** to show them. A **manually add** row (添加程序… / 添加文件夹…, stored in `scan_dirs`, shown as removable chips) covers portable apps the scan cannot find. The bottom **最近事件** card shows the last 15 `events.log` lines (newest first, auto-refreshed). Follows system light/dark theme; only one settings window ever opens.
- **Coexistence with other window tools**: `ignore_titles`, `ignore_cmdlines`, and `sweep_pullback: false` (watchdog only handles new windows).
- **User intent wins**: windows dragged/resized by hand are remembered in `user_moved.json` (`exe|title`, up to 200 entries, **no expiry** — kept across restarts until cleared from the tray menu).
- **Login → main window**: if the same window grows by >25% on its own, it is laid out again; small dialogs (<25 % of work area, or both width and height below `small_window_size`) are moved without being maximized.
- **Robustness**: rule keys/condition names are lower-cased on load/save; config is type-validated; saving is transactional (disk write succeeds before runtime config is swapped); previous config is kept as `config.json.bak` and auto-recovered if `config.json` is corrupted. Missing target monitors are logged (`目标屏幕不存在：…`) instead of silently ignored; minimized windows are never touched.
- **Dual-process keepalive**: a standby process takes over in place within ~15 s if the active one dies; tray **Quit** writes `disabled.flag` so standby does not resurrect it.
- **Elevation guidance**: one-time tray notice on first non-elevated start; when an elevated window cannot be moved, the settings page shows a banner with a one-click **Restart as administrator**.
- **First-run guide**: on first launch with no rules configured, a tray notice appears and the settings page opens automatically with a 3-step banner (pick a program on the right → pick screen / 全屏 → Save & apply). Existing configurations with rules are left alone.
- **No focus stealing**: relocating and maximizing windows goes through `SetWindowPlacement` without activating them; background placement leaves the current foreground window untouched.
- **Fullscreen windows left alone**: borderless/exclusive fullscreen windows, fullscreen emulators and fullscreen video are skipped by default (no forced fullscreen exit or black flash); set `fullscreen: "move"` in a rule to move them anyway.
- **One-command autostart**: `AutoPlace.exe --install-autostart` (self-elevates via UAC when needed, then registers a highest-privilege logon scheduled task); remove with `AutoPlace.exe --uninstall-autostart`. Same for the source build: `python autoplace.py --install-autostart`.
- **Config import / export**: export the active config as JSON from the settings header; importing validates the whole file, replaces the config, and keeps the previous one as `config.json.bak`.
- **Prebuilt exe**: `AutoPlace-v<version>-win64.zip` on Releases (PyInstaller onedir), no Python required.
- **Tray menu**: Settings…, Reload config, Clear manual-position memory, View log, Enable auto-placement, Start at login, Check for updates, Restart as administrator (when not elevated), Quit.

### Requirements

| Item | Requirement |
|---|---|
| OS | Windows 10 / 11 (x64) |
| Python | 3.9+ with `pythonw.exe` on `PATH` |
| Monitors | At least two (single monitor works but has nowhere to move windows) |
| Settings window | System WebView2 Runtime (preinstalled on Win11; comes with Edge on Win10). Falls back to an Edge/Chrome app window, then to a manually opened URL |

### Quick start

**Option A — prebuilt exe (no Python needed):** download `AutoPlace-v<version>-win64.zip` from [Releases](https://github.com/chengdabiao147/autoplace/releases/latest), extract it anywhere and run `AutoPlace.exe` (keep the `_internal` folder next to it). Windows 10/11 x64 only. The exe is **unsigned**: if SmartScreen says “Windows protected your PC”, click **More info → Run anyway**; antivirus false positives likewise (source is fully readable — or use `AutoPlace-source-v<version>.zip` from Releases to build yourself). To enable at login, run `AutoPlace.exe --install-autostart` (one UAC prompt; registers a highest-privilege logon scheduled task); remove with `AutoPlace.exe --uninstall-autostart`. On first launch with no rules, the settings page opens once with a 3-step guide banner.

**Option B — from source (Python 3.9+):**

```bat
git clone https://github.com/chengdabiao147/autoplace.git
cd autoplace
pythonw autoplace.py
```

Or double-click `start.bat`. On first run nothing is moved: `default_target` starts as `none`; pick targets in the settings page and click **Save & apply** (保存并应用). Config and runtime files live in `%LOCALAPPDATA%\AutoPlace` (`config.json`, `user_moved.json`, `events.log`, `webview2\`, `browser\`), so the program directory can be read-only (e.g. `C:\Program Files`). The settings page opens in a built-in WebView2 window when the WebView2 Runtime is available; tray **检查更新** checks the latest GitHub release (checked once per 24 h in the background on startup).

### Configuration (`%LOCALAPPDATA%\AutoPlace\config.json`)

```json
{
  "enabled": true,
  "language": "zh",
  "default_target": "secondary",
  "default_maximize": true,
  "rules": {
    "weixin.exe": { "target": "primary", "maximize": false },
    "msedge.exe": [
      { "cmdline": "--user-data-dir=...other-tool", "target": "secondary", "maximize": false },
      { "target": "primary" }
    ],
    "uwp:Microsoft.WindowsCalculator_8wekyb3d8bbwe!App": { "target": "secondary" }
  },
  "ignore_exe": ["applicationframehost.exe", "textinputhost.exe"],
  "ignore_titles": [],
  "ignore_cmdlines": [],
  "hidden_exe": [],
  "scan_dirs": ["D:\\Games\\MyPortableApp", "D:\\Games\\App\\app.exe"],
  "monitor_names": { "\\\\.\\DISPLAY1": "Primary", "\\\\.\\DISPLAY2": "Side" },
  "sweep_pullback": true,
  "small_window_ratio": 0.25,
  "small_window_size": [520, 400],
  "recheck_ms": [120, 900],
  "autostart": false
}
```

- `language`: `zh` (default) or `en` — UI language for the settings page, tray menu, balloons and event log.
- `recheck_ms`: two check timestamps (ms, ascending) applied only after a window was actually moved.
- `small_window_ratio` / `small_window_size`: small-window thresholds; rules may override with `small_window: true/false`.
- `scan_dirs`: custom scan paths added from the settings page (exe files and/or folders); listed as removable chips there.
- `rules[].fullscreen`: `skip` (default) / `move` — skip windows that have no title bar and fill (≥97% of) their monitor; `move` moves them instead.
- `rules[].layout`: `max` / `fill` / `keep` / `cover` / `left` / `right` / `top` / `bottom` / `topleft` / `topright` / `bottomleft` / `bottomright` / `custom` (with `rect: [x,y,w,h]`, pixels or `"50%"`); `force_max`, `class` (window class, wildcards allowed), `enabled: false`, `delay_ms`, `fallback` are optional per-rule fields.
- Global rules: key `"*"` acts as a fallback for every app (evaluated after app-specific rules). Targets also accept `id:mid-…` stable monitor IDs.
- Monitoring: `window` diagnostics, sanitized diagnostics export, `Ctrl+Alt+1/2/3` quick actions, config undo history (`config.history.json`), and sleep-safe keepalive.
- After hand-editing, use tray **Reload config** (重新载入配置); no restart needed. Save & apply works too.

### Keepalive & data files

| File | Purpose |
|---|---|
| `config.json` / `config.json.bak` | rules and settings / previous good copy |
| `user_moved.json` | hand-moved windows to leave alone (exe + title) |
| `autoplace.alive` / `main.pid` | active process heartbeat (10 s) and pid |
| `watchdog.alive` / `watchdog.pid` | standby process heartbeat (15 s) and pid |
| `disabled.flag` | present after tray Quit; standby will not relaunch |
| `events.log` | startup / takeover / crash / move failures, rolls at 200 KB |
| `webview2\` | WebView2 user data for the built-in settings window |
| `browser\` | isolated Edge/Chrome profile when falling back to a browser window |
| `update_check.json` | last GitHub release check (cached 24 h; only tag and release URL) |

The active lock is a named mutex; standby attempts to acquire it and take over when the active process is gone or its heartbeat is stale (>90 s). Autostart can be a HKCU `Run` entry (normal privileges) or a scheduled task at logon with highest privileges (needed to move elevated app windows); **Restart as administrator** from the tray sets up the task, and the manual one-shot paste commands (no script files) are in [manual · 开机自启](docs/使用手册.md#开机自启).

### Known limitations

- **Elevated programs** (games launchers, accelerators, anything run as administrator) cannot be moved from a normal-privilege process (UIPI / error 5). Launch AutoPlace as administrator, or use **Restart as administrator** in the tray. To make elevation persistent manually without writing any script file, paste the one-shot commands from [manual · 开机自启](docs/使用手册.md#开机自启) into an elevated terminal (`Win+X` → Terminal (Admin)): it stops the normal-privilege instance, registers a logon scheduled task with `RunLevel Highest`, removes the `Run` entry, and starts it right away. Failures are logged once per exe, then silenced for 30 minutes.
- **Launcher/wrapper processes**: some apps' windows belong to a child exe (`WeGame → browser.exe`, `BaiduNetdisk → BaiduNetdiskUnite.exe`, `WPS → wps.exe`). Parent-chain lookup covers launchers that keep running; for detached launchers, use the right-hand "unconfigured" list to add the real exe.
- **UWP apps** may need a maximize/restore cycle after being moved to re-layout internal content.
- **Portable apps** with no shortcut and not running are not scanned; add their exe or folder via **添加程序… / 添加文件夹…** in the settings page (stored in `scan_dirs`), or put the exe name into `rules` manually.
- **Some apps fight back** and restore their remembered position; AutoPlace re-checks twice, but a few can still win.
- **Monitor device renumbering** (e.g. changing ports) invalidates `device:\\.\DISPLAYn` targets; `events.log` reports `目标屏幕不存在`.

### Uninstall

1. Tray → **Quit** (退出) — kills both processes and prevents standby respawn.
2. Tray → uncheck **Start at login** (开机自启), or run `pythonw autoplace.py --uninstall-autostart` (`AutoPlace.exe --uninstall-autostart` for the prebuilt exe).
3. Delete the program directory.
4. Delete `%LOCALAPPDATA%\AutoPlace` (config, logs, browser profile, ~60–90 MB):

```powershell
Remove-Item -Recurse -Force "$env:LOCALAPPDATA\AutoPlace"
```

## License

[MIT](LICENSE)
