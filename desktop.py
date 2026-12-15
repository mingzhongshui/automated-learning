#!/usr/bin/env python3
"""daka 桌面端入口：双击 exe 后显示状态窗口，学习任务在后台子进程运行。

普通命令行用法不变：python main.py / python main.py login / probe
桌面端：python desktop.py（打包后为 daka.exe）
"""
from __future__ import annotations

import sys

from auto_study.logger import logger


def main() -> None:
    # 后台学习进程（GUI 用 --worker 拉起）：绝不能进入 GUI，否则两套 WebView2 抢句柄
    if "--worker" in sys.argv:
        from auto_study.config import Config
        from main import cmd_run
        cmd_run(Config.load("config.yaml"))
        return

    logger.info("=== 桌面端启动 ===")
    from gui.app import run
    run()


if __name__ == "__main__":
    main()
