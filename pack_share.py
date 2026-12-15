"""生成可直接发给别人的干净压缩包：dist/daka → daka-分享版.zip。

自动排除：
  - state/auth_state.json（登录凭证，最重要）
  - state/status.json、logs/*（运行痕迹）
  - config.yaml.bak、临时文件、__pycache__
保留：daka.exe + _internal + gui/index.html + config.yaml + 空的 state/logs 目录。
"""
from __future__ import annotations

import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "dist" / "daka"
OUT = ROOT / "dist" / f"daka-分享版-{datetime.now().strftime('%Y%m%d')}.zip"

EXCLUDE_NAMES = {"auth_state.json", "status.json", "config.yaml.bak"}
EXCLUDE_SUFFIX = {".log", ".png", ".pyc"}
EXCLUDE_PARTS = {"__pycache__", ".git"}


def should_skip(path: Path) -> bool:
    rel = path.relative_to(SRC)
    if any(p in EXCLUDE_PARTS for p in rel.parts):
        return True
    if path.name in EXCLUDE_NAMES:
        return True
    if path.suffix.lower() in EXCLUDE_SUFFIX:
        return True
    return False


def shared_config_bytes() -> bytes:
    """分享版配置：锁定用户模式人话日志，隐藏日志模式切换按钮。"""
    import re
    text = (SRC / "config.yaml").read_text(encoding="utf-8")
    # 移除旧的 gui 段（若存在），用固定内容替换
    text = re.sub(r"(?m)^gui:\n(?:(?:[ \t]+.*)?\n)*", "", text)
    text += ('\n# 分享版：固定用户模式人话日志，不显示开发者切换按钮\n'
             'gui:\n  log_mode: "user"\n  show_log_switch: false\n')
    return text.encode("utf-8")


def main() -> None:
    if not (SRC / "daka.exe").exists():
        raise SystemExit("找不到 dist/daka/daka.exe，请先运行 python build_exe.py")

    files = [p for p in SRC.rglob("*") if p.is_file() and not should_skip(p)]
    shared_cfg = shared_config_bytes()
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        # 保留空目录结构（state/logs 要让对方程序能写）
        for d in ("state/", "logs/"):
            z.writestr(f"daka/{d}", "")
        for p in files:
            # config.yaml 用改写后的版本，其他文件原样
            if p.name == "config.yaml" and p.parent == SRC:
                z.writestr("daka/config.yaml", shared_cfg)
            else:
                z.write(p, f"daka/{p.relative_to(SRC).as_posix()}")

    leaked = [p.name for p in files if "auth_state" in p.name or p.suffix == ".log"]
    assert not leaked, f"压缩包含敏感文件: {leaked}"
    size_mb = OUT.stat().st_size / 1024 / 1024
    print(f"分享包已生成: {OUT}  ({size_mb:.1f} MB, {len(files)} 个文件)")
    print("已排除: 登录态 / 状态文件 / 运行日志 / 临时文件")
    print("分享版: 固定用户模式人话日志，隐藏开发者日志切换按钮")
    print("对方用法: 解压 → 双击 daka.exe → 首次在弹出的浏览器登录一次")


if __name__ == "__main__":
    main()
