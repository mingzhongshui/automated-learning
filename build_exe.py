"""打包桌面端：python build_exe.py（产物 dist/daka/daka.exe）。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist" / "daka"


def main() -> None:
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onedir", "--windowed",
        "--name", "daka",
        "--collect-all", "webview",
        "desktop.py",
    ]
    subprocess.run(cmd, cwd=str(ROOT), check=True)

    DIST.mkdir(parents=True, exist_ok=True)
    shutil_copy(ROOT / "config.yaml", DIST / "config.yaml")
    (DIST / "gui").mkdir(parents=True, exist_ok=True)
    shutil_copy(ROOT / "gui" / "index.html", DIST / "gui" / "index.html")

    # 本地自用可复制登录态；对外分发前务必删除 dist/daka/state/auth_state.json
    src = ROOT / "state" / "auth_state.json"
    if src.exists():
        (DIST / "state").mkdir(parents=True, exist_ok=True)
        shutil_copy(src, DIST / "state" / "auth_state.json")
        print("[提示] 已复制本地登录态到 dist/daka/state/；分发给别人前请删除该文件！")

    print(f"打包完成: {DIST / 'daka.exe'}")


def shutil_copy(src: Path, dst: Path) -> None:
    import shutil
    shutil.copy2(src, dst)


if __name__ == "__main__":
    main()
