# 变更说明


## v1.5.0（2026-12-28）· 内置 WebView2 设置窗口、检查更新与工程治理

### 内置 WebView2 设置窗口

- **设置页改为程序内窗口**：基于系统 WebView2 Runtime（Win11 自带，Win10 装过 Edge 即有）用纯 ctypes 内嵌显示，不再依赖外部 Edge/Chrome 的 `--app` 窗口；窗口直接在副屏工作区铺满，标题栏与任务栏显示 AutoPlace 图标，可最小化/最大化/拖动，关掉再从托盘打开会重新创建，重复点「设置…」只置前已有窗口。
- **自动回退**：检测不到 WebView2 Runtime、初始化超时或加载失败时，本次运行自动退回原来的系统浏览器方式打开设置页，并在 `events.log` 记一行原因；之后可用托盘「重新载入配置」等操作照常使用，不影响主功能。
- **独立数据目录**：WebView2 用户数据放在 `%LOCALAPPDATA%\AutoPlace\webview2`，不碰系统 Edge 的配置；WebView2Loader.dll 随 exe 打包，源码版从项目根目录加载。

### 检查更新

- 启动约 6 秒后在后台查询 GitHub 最新 Release（结果缓存 24 小时，存 `%LOCALAPPDATA%\AutoPlace\update_check.json`），发现新版本时托盘气泡提示一次，同一版本不重复打扰。
- 托盘菜单新增「检查更新」：立即绕过缓存查询；有新版本直接打开下载页，没有则提示已是最新。
- 查询只拉取公开的 tag 名称与 Release 链接，不上传本机配置、路径或窗口信息。

### 中英双语界面

- 设置页右上「界面语言」下拉可选 **中文 / English**，保存并应用后整页即时刷新；也可直接在 `config.json` 写 `"language": "en"`。
- 不只是设置页：托盘右键菜单、托盘气泡、事件日志、`events.log`、命令行输出、诊断/报错信息一并切换；英文下菜单与列宽已调整，不再截断。
- 切换语言时旧事件日志自动轮转为 `events.log.old`，并记一行「界面语言已切换」，避免中英混排；默认仍为中文，老配置无感升级。

### 版本号与打包

- 版本号只在 `autoplace.py` 的 `APP_VERSION` 一处维护：exe 文件版本资源由 `tools/build_exe.py` 按它自动注入，设置页与诊断包、更新检查、打包文件名都用同一来源。
- 打包脚本补齐 `WebView2Loader.dll` 与版本资源模板，打包产物与源码分开维护的情况消除。

### 工程治理与 CI

- CI 新增 ruff 静态检查与 pyright 类型检查（配置统一放 `pyproject.toml`），单测、打包任务保留。
- 新增按 `v*` 标签自动发布：校验 tag 与 `APP_VERSION` 一致 → 打包 exe zip → 生成源码 zip → 附上使用手册 docx → 创建 GitHub Release。
- 新增 Issue 表单（Bug 报告 / 功能建议）、PR 模板、`SECURITY.md` 与 GitHub Actions 的 dependabot 月度更新。


## v1.4.0（2026-12-28）· 规则引擎增强、界面刷新与稳定化

### 界面与托盘

- **界面改版（鸿蒙风 2.0）**：极光光场背景（缓慢漂移的多色柔光）、悬浮药丸式玻璃导航栏与悬浮底栏、大圆角卡片与小标题渐变指示条、胶囊按钮（主按钮渐变发光、按压回弹）与带搜索图标的胶囊搜索框、按下拉伸的胶囊开关、下拉框与输入框统一圆角、表格固定列宽且吸顶表头与整行圆角高亮、弹层放大弹出、卡片入场动效、按钮前置圆润线性图标；深色模式同步适配，遵循「减少动画」；品牌图形从「AP」文字换成双屏图标。只改样式与装饰，功能、字段与操作流程不变，并修复窄窗口下表格下拉框被挤压截断的问题。
- **托盘图标三态**：运行 = 品牌蓝渐变、已暂停 = 灰、异常 = 橙红（窗口事件或拖动监听安装失败时自动变橙，悬停提示写明原因）；图标重绘并内置 16–256 多尺寸，小尺寸单独简化，托盘清晰度提升；三态图标均随包分发。
- **修复设置页「地球」默认图标**：`/favicon.ico` 不再被随机令牌拦截（图标本身不含用户信息），并补上 `<link rel="icon">`，窗口标题栏与任务栏显示 AutoPlace 图标。

### P0 修复与补强

- **商店应用 AUMID 识别扩大**：不再只在窗口宿主为 `ApplicationFrameHost.exe` 时读取 AUMID；`WindowsApps` 路径进程、任意窗口（`SHGetPropertyStoreForWindow`）以及配置里存在 `uwp:` 规则时都会读取，Win11 由自身 exe 承载窗口的打包应用规则也能命中。
- **启动器瞬退可回溯**：主循环每 2 秒采样一次进程表（`pid → ppid/exe`，保留 10 分钟）；祖先链匹配实时快照 + 历史合并，启动器已退出也能按用户配置的 exe 名命中。
- **孤儿窗口一键采纳**：设置页「未配置程序」里最近打开但未命中规则的窗口新增「采纳」按钮，按所选目标屏立即写入规则。
- **落位校验完整外框**：`move_to_workarea` / `move_to_rect` / `move_keep_size` 改为校验窗口四边是否完整落在目标区域内，未通过时补一次校正，仍失败如实返回 `False`（不再只看中心点，解决最大化越出工作区仍判成功的问题）。
- **强制最大化 `force_max`**：规则字段 `force_max: true` 忽略小窗判定，按全屏/布局处理。
- **保持尺寸居中 `layout: "keep"`**：只把窗口挪到目标屏中央，不改变尺寸。
- **铺满整屏 `layout: "cover"`**：铺满整个显示器（含任务栏区域），不进入系统最大化状态。
- **最小化还原不抢焦点**：`restore_noactivate()` 优先用 `SetWindowPlacement(SW_SHOWNOACTIVATE)`，失败才退回 `SW_RESTORE` 并把前台还给原窗口；同时挂上 `EVENT_SYSTEM_MINIMIZEEND` 事件钩子，还原后立即归位，不再只靠 60 秒巡检。
- **心跳改单调计时**：心跳文件写开机单调毫秒数（`GetTickCount64`），值守/看护在检测到刚休眠恢复时会先重置基线，避免休眠后误判主进程卡死而接管。

### P1 能力升级

- **布局预设 `layout`**：`max` / `fill` / `keep` / `cover` / `left` / `right` / `top` / `bottom` / `topleft` / `topright` / `bottomleft` / `bottomright` / `custom`（配合 `rect: [x, y, w, h]`，支持像素或百分比字符串如 `"50%"`）。
- **稳定显示器 ID**：`list_monitors()` 新增 `stable`（`mid:<哈希>`，由 EDID/设备接口 ID 计算），目标屏支持 `id:<stable>`，换接口导致 `\\.\DISPLAYn` 重排也能命中。
- **目标缺失回退 `fallback`**：主目标屏不存在时回退到 `primary` / `secondary` 或其它合法目标。
- **全屏判定增强**：除严格贴满整屏外，无标题栏且与显示器相交面积 ≥97% 的边框全屏也判为全屏；全屏判定在每次巡检/事件复检。
- **规则引擎 v2**：
  - `title` / `cmdline` / `path` 支持通配符 `* ? []`（仍为包含语义，如 `工作*台` 命中「我的工作台」）；
  - 新增窗口类条件 `class`（包含或通配）；
  - 新增全局规则键 `"*"`，作为规则兜底，排在具体规则之后；
  - 单条规则可设 `enabled: false` 临时停用、`delay_ms` 延迟生效（≤10 秒）。
- **隐藏窗口与虚拟桌面过滤**：`list_windows()` 与 `_apply` 跳过 DWM cloaked 窗口与其他虚拟桌面上的窗口。

### P2 体验与运维

- **规则诊断**：设置页「规则诊断」列出当前顶层窗口的命中结果、目标布局与全屏/豁免原因（`GET /api/diagnose`）。
- **脱敏诊断包**：设置页「导出诊断包」下载 JSON（版本、显示器数量/分辨率、规则统计、条件字段名，不含路径/标题/程序名/事件正文）；`?full=1` 可导出完整信息（`GET /api/diagnostics`）。
- **快捷动作与全局热键**：`Ctrl+Alt+1` 当前窗口→主屏、`Ctrl+Alt+2` →副屏、`Ctrl+Alt+3` 当前窗口最大化（被占用自动跳过）；托盘菜单新增对应项、「暂停 1 小时」、「撤销上次配置修改」。
- **配置版本与撤销**：配置新增 `config_version`（当前 2，旧配置读入自动补齐并保留所有字段）；每次保存前压入 `config.history.json`（最多 10 份），托盘或 `POST /api/undo` 可撤销；设置页新增「撤销上次修改」。
- **CI 打包**：`.github/workflows/tests.yml` 增加 `package` 任务，Windows runner 上用 PyInstaller 构建 `dist/AutoPlace-v*-win64.zip` 并上传 artifact。
- **兼容性**：v1.3 及更早的 `config.json`（无新字段）可直接使用，`target` / `maximize` / `fullscreen` / `small_window` 等旧规则语义保持不变；新字段全部可选。
- 版本号升为 `1.4.0`（`autoplace.py`、`tools/version_info.txt`、`webui.py` 的 `AutoPlace/1.4`）。

### 未包含（v1.4.0 打包时）

- 设置页仍依赖系统 Edge/Chrome（未内嵌 WebView2）；未做代码签名、安装器、winget 与自动更新。
- v1.4.0 新增功能以语法编译与逻辑单测（55 项）验证，界面改版经实机启动与截图验证；50 应用批量实测针对的是 v1.3.0 及后续补丁。

## v1.3.0 之后补丁（随 v1.4.0 发布）· 窗口不打扰：全屏窗口默认保护、最大化归位不抢焦点

### 1. 全屏窗口默认保护（规则字段 `fullscreen`）

- `winapi.py` 新增 `is_fullscreen(hwnd)`：窗口不带标题栏（`GWL_STYLE` 无 `WS_CAPTION`）且外框与所在显示器 `rcMonitor` 四边偏差 ≤ 4px 判为全屏；普通最大化窗口（带标题栏、只铺工作区）不会误判。只读查询，不移动窗口。
- 规则新增可选字段 `fullscreen`：`skip`（默认）/ `move`。`_clean_rule` 统一小写、只保留这两个值，其它类型或取值丢弃。
- `Engine._apply` 在 `target` 解析之后、去抖之前判断：窗口为全屏且规则未显式设 `fullscreen: "move"` 时直接跳过——不移动、不记失败、不进去抖与纠偏队列；每 60 秒巡检走同一入口同样生效。
- 设置页多规则编辑弹层每条规则新增「全屏时」下拉：不移动（默认）/ 允许移动。
- 影响范围：独占全屏游戏、无边框全屏游戏、全屏模拟器、浏览器 F11 全屏视频等不再被挪走（避免退出全屏、黑闪、掉回窗口模式）；确实想把无边框全屏窗口挪到副屏的，把该规则 `fullscreen` 设为 `"move"`。

### 2. 最大化 / 已最大化窗口归位不再抢前台焦点

- `winapi.py` 新增 `WINDOWPLACEMENT` 结构及 `GetWindowPlacement` / `SetWindowPlacement` / `GetForegroundWindow` 声明。
- 新增 `_place_noactivate()`：把 `rcNormalPosition` 设为目标工作区，`showCmd` 按需设 `SW_SHOWMAXIMIZED` / `SW_SHOWNORMAL`，经 `SetWindowPlacement` 落位，不再调用 `ShowWindow(SW_RESTORE / SW_MAXIMIZE)`。
- `move_to_workarea()`：已最大化窗口直接走 `_place_noactivate`；普通窗口先 `SetWindowPos(SWP_NOACTIVATE)`，需要最大化时同样走 `_place_noactivate`；仅在该调用失败时才退回 `ShowWindow(SW_MAXIMIZE)`。若系统仍顺带改了前台，移动后把前台还给原 `GetForegroundWindow()`。
- 最小化窗口的恢复仍用 `ShowWindow(SW_RESTORE)`，本轮未改。

### 3. 测试

- `tools/test_logic.py` 新增 `FullscreenGuardTest` 2 项（`_clean_rule` 的 `fullscreen` 归一化、`_is_fullscreen_rect` 判定），共 50 项全过。
- 副屏真实窗口实测：已最大化归位、普通→最大化、普通不最大化、全屏默认跳过、全屏显式 `move` 五种场景落位正确且前台焦点保持不变。

## v1.3.0（2026-12-26）· 五项体验补强：手动补充扫描、列表去噪、多规则可视化、永久记忆与最近事件

### 1. 手动添加程序 / 自定义扫描目录

- `scanner.py` 新增第八个来源 `from_custom_dirs()`（去重优先级 running > custom > startmenu > …），配置新增 `scan_dirs`（默认 `[]`，校验去空白并按忽略大小写去重）。
- 设置页搜索行下方新增「添加程序…」（粘贴 exe 完整路径，直接收下、不按名称黑名单过滤）与「添加文件夹…」：文件夹根目录有 exe 时只认该程序（多个 exe 取名字最像文件夹名的，对不上取体积最大的）；否则把每个第一层子目录当作应用，各自挑主程序（先按目录名匹配，对不上取体积最大的 exe；仍跳过卸载器 / 更新器）。
- 添加的路径在界面显示为标签，可点 `×` 移除；重复 / 不存在 / 非 exe 有明确错误文案；变更立即重扫（新增 `POST /api/scan_dirs` → `Engine.update_scan_dirs()`），同时支持 `/api/config` 保存与导入导出携带 `scan_dirs`。

### 2. 未配置列表去噪：系统 / 商店应用默认收起

- 来自系统「所有应用」列表的条目（`source = apps` 或 `uwp:` 规则键）默认不显示在右栏，只留桌面软件；本机实测 102 项里 60 项属于这类。
- 搜索行新增「显示系统/商店应用」开关，勾选后展开，状态记在浏览器本地存储；右栏计数会注明「另收起 N 个系统/商店应用」，列表为空时提示可勾选查看。

### 3. 多规则可视化编辑

- 左栏已配置行新增「编辑」按钮，打开多规则编辑弹层：每条规则可单独设「打开在」「全屏（默认 / 全屏）」「标题包含」「命令行包含」「路径包含」；支持「添加一条」「删除」与 `↑` `↓` 调整匹配顺序，点「应用」写回草稿，再「保存并应用」落盘。
- 1 条规则与数组形式自动互转：单条仍存为对象，2 条及以上存为数组，删回 1 条自动还原；未改动的目标屏保持原写法（`secondary` / `monitor:N` 等不会被悄悄写死成 `device:\\.\DISPLAYn`）；弹层提示「同一条规则条件需同时满足、多条规则先命中先用」。
- 数组规则行不再显示「请在 config.json 中编辑」，直接展示「N 条规则」并可编辑；含命令行/路径条件的单条规则会带条件角标。

### 4. 手动位置记忆永久有效

- `user_moved.json` 去掉 30 天过期逻辑：`_load_user_moved()` / `_save_user_moved()` 不再按时间过滤，仍保留最多 200 条（超出时淘汰最早的记录），只在托盘「清除手动位置记忆」时清空。
- `clear_user_moved()` 清空后重置落盘节流时间戳，避免清空后马上又写回旧记忆。

### 5. 设置页底部「最近事件」

- 新增 `read_recent_events()` 从 `events.log` 尾部读取（默认最多 64 KB、最后 15 条，截断时不把半截行当记录）；`state()` 返回 `events` 字段。
- 设置页底部新增「最近事件」卡片：最新事件在最上面，等宽字体显示，随 6 秒轮询自动刷新，也可点「刷新」立即拉取；启动 / 接管 / 移动失败 / 错误不用再翻日志文件。

### 6. 首次启动引导

- 首次启动且当前没有配置任何规则时：托盘气泡提示并自动打开设置页（标记文件 `guide.flag`，只一次；已有规则的配置不打扰）。
- 设置页顶部新增可关闭的「三步开始用」引导条：① 右栏找程序（或「添加程序…」）→ ② 选「打开在」与「全屏」→ ③ 点「保存并应用」；配置出第一条规则或点「知道了」后隐藏（localStorage `ap_guide_dismissed`）。

### 7. 一键开机自启命令

- 新增 `--install-autostart` / `--uninstall-autostart`（`--install` / `--uninstall` 为同一入口的别名）：未提权时自动经 UAC 提权重启自身并继续执行，已是管理员则直接注册「登录时以最高权限运行」的计划任务（安装时清掉旧 Run 键）。UAC 被拒时安装退回普通权限 Run 键并如实说明。
- 同步写入配置 `autostart`，避免卸载后下次启动又被 `start()` 装回来；命令行结果有控制台就打印，窗口化 exe 无控制台时弹提示框。
- README 与手册「开机自启 / 卸载」写入一键命令；README 顶部、快速开始与手册「三、装」显著标注打包版未签名、SmartScreen 处理方式与源码 zip 备选。

### 8. 扫描来源扩展到其他磁盘

- `scanner.py` 新增第七个来源 `from_other_drives()`：扫描非系统盘（D:、E: 等固定盘，排除系统盘/可移动盘/网络盘）盘根下 2 层，以及盘上的 `Program Files` / `Program Files (x86)` 3 层；跳过回收站、系统卷信息、`Windows` 等系统目录。第八个来源为上面的 `from_custom_dirs()` 自定义 `scan_dirs`。
- 主程序判定改为「每个应用目录只取一个最佳主程序」`pick_best_main_exe()`：与目录名完全相同 > 目录名以 exe 名结尾（`MySuite\suite.exe`）> exe 名以目录名开头（`loss\VideoTool.exe`）> 目录名以 exe 名开头；同组的浏览器内核/托盘/安装器等子模块不再混进列表。
- `Program Files` 扫描同步改用最佳主程序判定，同一目录下成对的 `Xxx.exe` 与 `Xxx64.exe` 不再同时列出。
- `SKIP_EXE_WORDS` 补充 `reporter` / `report` / `sysinfo` / `sharetarget` / `createdump` / `renamer`；路径过滤同时套用中文名称特征（「卸载」等）。
- 实测本机扫描结果 98 → 102，补上其他磁盘上的若干便携版/绿色软件；`tools/test_logic.py` 增加 `pick_best_main_exe`、`_scan_app_dirs` 用例。

### 同期累积修复（v1.2.0 之后）

- 首次运行默认 `default_target = none`（未配置应用保持自身启动位置，不默认进副屏）；默认最大化默认关闭。
- 右栏未配置行可直接选「目标屏 + 是否全屏」；全屏选项统一只留「默认 / 全屏」；「副屏」与旧写法 `display2` / `secondary` 合并为同一具体屏幕，不再出现重复项；`default_target=default` 的自引用不再递归崩溃。
- 值守进程原位接管（接管时释放值守锁与单实例锁；主进程卡死但心跳停止时先结束再接管）；巡检清理失效的 hwnd 记录、最小化窗口不触碰、缺失屏日志与 1.5 秒重试覆盖所有目标类型；不可最大化窗口只记一次不反复搬；孤儿保活不灌水、TTL 收敛；损坏配置从 `.bak` 自动恢复；规则键与条件字段大小写归一；祖先链遇到 cmd / powershell 等宿主即截断；配置布尔与数值类型严格校验；设置页重渲染前先同步未保存的行内编辑；重启入口兼容打包版。

### 文档与测试

- `README.md`（中英文）、`docs/使用手册.md` 按更新后的软件重写对应章节（新来源 / 手动补充扫描 / 列表去噪 / 多规则编辑 / 永久记忆 / 最近事件 / `scan_dirs`）。
- `tools/test_logic.py` 48 个用例全部通过：新增 `CustomScanTest`（手动目录与 exe、集合目录）、`RecentEventsTest`（尾行与截断）、`UserMovedPersistTest`（旧记录保留、200 条上限、损坏文件容错）、`ScanDirsConfigTest`（合并归一化去重）、`BatchExpectTest`（`test_batch` 的 `expect=keep` 判定与点位判屏）。
- `tools/test_batch.py` 新增 `expect: keep`（保持原位：与刚出现时同屏、中心偏移/尺寸差 ≤ 8px，适配默认 `default_target: none`）；`cases.example.json` 改为 `keep` 示例。
- 版本号统一升为 `v1.3.0`（`autoplace.py` 的 `APP_VERSION`、`tools/version_info.txt`）；新增由 `docs/使用手册.md` 生成的 Word 版手册 `docs/使用手册.docx`，与 `AutoPlace-v1.3.0-win64.zip`、`AutoPlace-source-v1.3.0.zip` 一并随 Release 发布。

## 2026-12-25 · 文档补充：管理员终端手动提权与最高权限自启（无脚本）

仅文档更新，不改程序逻辑。

- `docs/使用手册.md`「开机自启」新增手动提权方法：在管理员终端（`Win+X` →「终端(管理员)」）整段粘贴命令，一步完成「结束普通权限实例 → 注册 `RunLevel Highest` 登录计划任务 → 删除旧 `Run` 键 → 立即启动」，**不新建任何 .ps1/.bat 脚本**；分别给出源码版（pythonw + autoplace.py）与打包版（AutoPlace.exe）命令，并附 `Get-ScheduledTask` 校验命令。
- 保留内置 `--install-task` / `--remove-task` 说明并注明其差异：只建任务，不会结束/重启当前实例。
- `README.md` 中文「已知限制」与英文 Known limitations / Keepalive 段落同步补充该方式并链接到使用手册对应章节。

## 2026-12-25 · 权限引导、配置导入导出、纯逻辑测试与免 Python 打包（v1.2.0）

本轮面向「别人拿到能不能直接用」补齐交付能力，并同步 README（中英双语）、使用手册与本文件。

### 1. 权限引导

- 首次以普通权限启动时用托盘气泡提示一次（标记写入 `%LOCALAPPDATA%\AutoPlace\admin_tip.flag`，不再重复打扰）。
- 引擎检测到「窗口属于管理员进程、当前权限挪不动」（错误 5 / 提权进程）时，设置页顶部出现黄色提示条，列出被挡的 exe，并提供「以管理员身份重启」按钮（调用 `/api/restart-admin`，先起提权实例再延迟退出旧实例）。
- 普通权限但尚未遇到失败时，设置页顶部显示可关闭的浅色提示条（「知道了」后记入浏览器本地存储）。
- 托盘气泡复用系统通知区域，不额外弹窗；已提权运行时所有提示自动隐藏。

### 2. 配置导入导出

- 设置页右上角新增「导出配置」：把当前生效配置下载为 `autoplace-config-日期时间.json`（`GET /api/config/export`，带 `Content-Disposition`）。
- 新增「导入配置」：选择 JSON 后确认覆盖，后端按字段整份校验（缺失字段回默认值，`autostart` 仍由托盘开关管理），写盘成功才替换运行中配置（`POST /api/config/import`）。
- 非法文件（非对象、缺少全部已知字段）直接返回错误，不改动现有配置；覆盖前旧配置照常保留为 `config.json.bak`。

### 3. 纯逻辑测试与 CI

- 新增 `tools/test_logic.py`（标准库 `unittest`，26 个用例）：目标屏解析（primary/secondary/`monitor:N`/`device:`/四方位/三屏）、屏幕默认命名、规则键与字段归一化、规则匹配（标题/命令行懒加载/路径/通配/首条命中）、配置字段校验、`recheck_ms` 校验。不启动真实应用、不读写用户配置，秒级跑完。
- 为便于测试抽出纯函数：`pick_monitor_from`、`auto_monitor_names_from`、`match_rule`、`_merge_config`，`Engine` 原方法改为委托，行为不变。
- 新增 `.github/workflows/tests.yml`，在 `windows-latest` 上自动跑单测。

### 4. 免 Python 打包版

- 新增 `tools/build_exe.py` 与 `tools/version_info.txt`：PyInstaller onedir + `--windowed` 打包，产物 `dist/AutoPlace/AutoPlace.exe`，`ui.html` / `icon.ico` 打进 `_internal`；`--zip` 生成 `AutoPlace-v<版本>-win64.zip`。
- 程序支持 `sys.frozen`：值守进程、开机自启（注册表 Run 与计划任务）、管理员重启在打包版下直接启动 `AutoPlace.exe`；`--version` 可查版本。
- 版本号 `APP_VERSION = 1.2.0`，设置页标题旁显示；设置服务标识更新为 `AutoPlace/1.2`。
- README / 使用手册新增「下载打包版（无需 Python）」安装路径与 SmartScreen / 杀软放行说明。

### 其他

- 清理 `autoplace.py` 中重复定义的 `_migrate_config`（两份完全相同）。

## 2026-12-27 · 设置页重构、屏幕命名与边界修复（v1.1.0）

本轮补齐设置页体验与长期运行时的边界问题，并同步 README（中英双语）、使用手册与本文件。

### 1. 设置页重做

- 跟随系统深浅色（浅色为 Win11 风格）；左栏「已配置规则」、右栏「未配置程序」双栏布局。
- 右栏选好目标屏后点「保存并应用」才写入规则并自动进入左栏，不再把未配置项直接混进配置列。
- 「命名屏幕」：别名按 Windows 显示器设备名（`\\.\DISPLAYn`）持久化到 `monitor_names`，与分辨率、排列顺序无关。
- 顶部显示**真实分辨率**（`rcMonitor`，如 `1920×1080`），不再把 DPI 折算后的工作区（`1536×864`）当屏幕分辨率；最大化/铺满仍按工作区（扣任务栏）。
- 设置窗口最大化铺满副屏工作区；重复点击只保留一个窗口，启动中连点被忽略，慢机不再双开；只接管带独立 profile 标记的浏览器窗口，不抢同时新开的普通浏览器窗口。

### 2. 配置健壮性

- 规则键、条件字段名统一转小写（手写 `Chrome.exe` / `Title` 不再静默失效或变通配），`target` 去空白转小写。
- 逐字段校验类型：字符串 `"false"` / `"0"` 不再被当作真值；`default_target` 与 `recheck_ms` 校验非法值并回落默认。
- 保存改为事务式：写盘成功后才替换运行中的配置，失败时内存/磁盘保持旧值并提示 UI。
- 每次覆盖前保留上一版为 `config.json.bak`，`config.json` 损坏时启动自动尝试从 `.bak` 恢复。
- `apply()` 现在也会处理 `recheck_ms`，并在保存后清理缺失屏提示缓存。

### 3. 性能与巡检

- 纠偏只在窗口**真的被移动过**后排队（120ms / 900ms），60 秒巡检不再对已就位的窗口重复排两次复查。
- 设置页 6 秒轮询不再每次全量扫描：扫描结果缓存 30 秒，`/api/rescan` 强制刷新；孤儿列表无变化时不再重建右栏（不会关掉正在展开的下拉）。
- `is_settings_proc` 只对浏览器进程（Edge/Chrome）检查，其它 exe 省掉一次读命令行的系统调用。
- 托盘「开机自启 / 计划任务」检查结果缓存 15 秒，右键菜单不再每次都同步跑 PowerShell。

### 4. 稳定性与状态清理

- 每轮巡检清理已不存在窗口的 `ignore_hwnds` / `recent` / `last_rect` 与失效的设置页 PID，避免句柄/PID 复用导致无关窗口被永久忽略。
- 最小化窗口显式跳过，`move_to_workarea` 不会再把最小化窗口 `SW_RESTORE` 弹出来。
- 目标显示器找不到时写日志 `目标屏幕不存在：…（当前可用：…）`（同一目标 10 分钟一次），不再静默。
- 设置页 profile 标记匹配兼容带引号的命令行（用户名含空格）；后台线程异常接入 `threading.excepthook` 记入 `events.log`。

### 5. 设置页缺陷修复

- 「恢复全部隐藏」真正生效：后端 `state()` 不再按 `hidden_exe` 过滤 `apps`，恢复后点保存即可重新看到；保存/重新扫描不再从列表里删掉数据。
- 命名屏幕等重渲染不再把未保存的「默认目标」选择冲回旧值。
- 「默认最大化」初始勾选与后端默认值 `false` 一致。

### 新增/变更配置项

| 字段 | 默认值 | 说明 |
|---|---|---|
| `hidden_exe` | `[]` | 设置页隐藏的扫描项 |
| `monitor_names` | `{}` | 显示器设备名 → 自定义别名 |
| `recheck_ms` | `[120, 900]` | 移动后补校正时间点（毫秒，升序） |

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
- **问题**：`EVENT_SYSTEM_MOVESIZEEND` 只认鼠标拖动，外部工具（如 `other-tool`）或 Win+Shift+方向键挪的窗口会被 60 秒巡检拽回。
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
