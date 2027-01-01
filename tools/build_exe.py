"""打包免 Python 的 Windows 版（PyInstaller onedir）。

用法：
    pip install pyinstaller
    python tools/build_exe.py          # 产物 dist/AutoPlace/AutoPlace.exe
    python tools/build_exe.py --zip    # 额外生成 dist/AutoPlace-v<版本>-win64.zip

产物目录里 AutoPlace.exe 与 _internal 必须放在一起分发；zip 已按此结构打好。
版本号唯一来源是 autoplace.py 的 APP_VERSION：exe 文件版本资源由它生成，
不再单独维护 tools/version_info.txt。
"""
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

# CI（windows-latest）标准输出为 cp1252，中文会抛 UnicodeEncodeError；无法编码的字符退化为 ?
for _stream in (sys.stdout, sys.stderr):
    if _stream is not None:
        try:
            _stream.reconfigure(encoding="cp1252", errors="replace")
        except (AttributeError, ValueError):
            pass

ROOT = Path(__file__).resolve().parent.parent


def app_version():
    """从 autoplace.py 读 APP_VERSION，避免版本号多处维护。"""
    text = (ROOT / "autoplace.py").read_text(encoding="utf-8")
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    return m.group(1) if m else "0.0.0"


def make_version_file(version):
    """用 tools/version_info.txt 模板 + APP_VERSION 生成 PyInstaller 版本资源。"""
    parts = [int(x) for x in re.findall(r"\d+", version)][:4]
    parts += [0] * (4 - len(parts))
    tup = "(%d, %d, %d, %d)" % tuple(parts)
    text = (ROOT / "tools" / "version_info.txt").read_text(encoding="utf-8")
    text = re.sub(r"filevers=\([^)]*\)", "filevers=" + tup, text)
    text = re.sub(r"prodvers=\([^)]*\)", "prodvers=" + tup, text)
    text = re.sub(r"(StringStruct\('FileVersion', ')[^']*(')",
                  lambda m: m.group(1) + version + m.group(2), text)
    text = re.sub(r"(StringStruct\('ProductVersion', ')[^']*(')",
                  lambda m: m.group(1) + version + m.group(2), text)
    fd, path = tempfile.mkstemp(prefix="autoplace_ver_", suffix=".txt")
    with open(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def main():
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("缺少 PyInstaller，请先运行：pip install pyinstaller")
        return 1

    ver = app_version()
    dist = ROOT / "dist"
    build = ROOT / "build"
    version_file = make_version_file(ver)
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed", "--onedir",
        "--name", "AutoPlace",
        "--icon", str(ROOT / "icon.ico"),
        "--add-data", f"{ROOT / 'ui.html'};.",
        "--add-data", f"{ROOT / 'icon.ico'};.",
        "--add-data", f"{ROOT / 'icon-paused.ico'};.",
        "--add-data", f"{ROOT / 'icon-error.ico'};.",
        "--add-binary", f"{ROOT / 'WebView2Loader.dll'};.",
        "--version-file", version_file,
        "--distpath", str(dist),
        "--workpath", str(build),
        "--specpath", str(build),
        str(ROOT / "autoplace.py"),
    ]
    print("运行：", " ".join(cmd))
    try:
        rc = subprocess.call(cmd)
    finally:
        Path(version_file).unlink(missing_ok=True)
    exe = dist / "AutoPlace" / "AutoPlace.exe"
    if rc != 0 or not exe.exists():
        print("打包失败，退出码 %s" % rc)
        return 1
    print("打包完成：%s（v%s）" % (exe, ver))

    if "--zip" in sys.argv:
        out = dist / ("AutoPlace-v%s-win64.zip" % ver)
        if out.exists():
            out.unlink()
        base = dist / "AutoPlace"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for p in sorted(base.rglob("*")):
                if p.is_file():
                    zf.write(p, Path("AutoPlace") / p.relative_to(base))
        print("已生成压缩包：%s（%.1f MB）" % (out, out.stat().st_size / 1048576))
    return 0


if __name__ == "__main__":
    sys.exit(main())
