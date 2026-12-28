## 改了什么

<!-- 一句话说清改动与原因；关联 Issue 写 Fixes #123 -->

## 怎么验证

<!-- 跑过哪些命令 / 在什么系统上手测了什么 -->

- [ ] `python tools/test_logic.py` 通过
- [ ] 改了界面或交互时，已在 Windows 上实际打开设置页确认
- [ ] 改了打包相关文件时，已运行 `python tools/build_exe.py --zip` 并启动过 exe

## 注意

- 版本号只在 `autoplace.py` 的 `APP_VERSION` 一处维护，不用改别处。
- 提交里不要含个人路径、用户名、真实显示器坐标等隐私信息。
