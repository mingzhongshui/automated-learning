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
    # --clean 会清空整个 dist：打包前先把用户改过的配置备份到源码目录外
    dst_cfg = DIST / "config.yaml"
    keep = ROOT / "config.user-keep.yaml"
    had_user_cfg = dst_cfg.exists()
    if had_user_cfg:
        shutil_copy(dst_cfg, keep)
        print("[提示] 打包前已备份用户配置 config.user-keep.yaml")

    subprocess.run(cmd, cwd=str(ROOT), check=True)

    DIST.mkdir(parents=True, exist_ok=True)
    if had_user_cfg:
        shutil_copy(keep, dst_cfg)
        keep.unlink(missing_ok=True)
        print("[提示] 已还原用户修改后的 config.yaml（未用源码默认值覆盖）")
    else:
        shutil_copy(ROOT / "config.yaml", dst_cfg)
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
