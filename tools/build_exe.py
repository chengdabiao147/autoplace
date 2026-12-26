"""打包免 Python 的 Windows 版（PyInstaller onedir）。

用法：
    pip install pyinstaller
    python tools/build_exe.py          # 产物 dist/AutoPlace/AutoPlace.exe
    python tools/build_exe.py --zip    # 额外生成 dist/AutoPlace-v<版本>-win64.zip

产物目录里 AutoPlace.exe 与 _internal 必须放在一起分发；zip 已按此结构打好。
"""
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def app_version():
    """从 autoplace.py 读 APP_VERSION，避免版本号两处维护。"""
    text = (ROOT / "autoplace.py").read_text(encoding="utf-8")
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    return m.group(1) if m else "0.0.0"


def main():
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("缺少 PyInstaller，请先运行：pip install pyinstaller")
        return 1

    ver = app_version()
    dist = ROOT / "dist"
    build = ROOT / "build"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed", "--onedir",
        "--name", "AutoPlace",
        "--icon", str(ROOT / "icon.ico"),
        "--add-data", f"{ROOT / 'ui.html'};.",
        "--add-data", f"{ROOT / 'icon.ico'};.",
        "--add-data", f"{ROOT / 'icon-paused.ico'};.",
        "--add-data", f"{ROOT / 'icon-error.ico'};.",
        "--version-file", str(ROOT / "tools" / "version_info.txt"),
        "--distpath", str(dist),
        "--workpath", str(build),
        "--specpath", str(build),
        str(ROOT / "autoplace.py"),
    ]
    print("运行：", " ".join(cmd))
    rc = subprocess.call(cmd)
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
