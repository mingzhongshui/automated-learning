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
        try:
            from auto_study.config import Config
            from auto_study.status import update_status
            from main import cmd_run
            # 支持 -c 指定配置（GUI 打包态不带 -c，用默认 config.yaml）
            cfg_path = "config.yaml"
            if "-c" in sys.argv:
                i = sys.argv.index("-c")
                if i + 1 < len(sys.argv):
                    cfg_path = sys.argv[i + 1]
            cfg = Config.load(cfg_path)
        except Exception as e:
            # 打包态是 --windowed，无控制台：写状态文件让 GUI 显示友好错误，不弹 traceback 框
            detail = str(e).splitlines()[0][:100]
            hint = "YAML 语法错误，常见原因：冒号后要有空格（如 active_hours: []，不能写 active_hours:[]）"
            try:
                from auto_study.status import update_status
                update_status(state="error", message=f"config.yaml 配置错误：{detail}。{hint}")
            except Exception:
                pass
            logger.exception("配置加载失败: %s | %s", detail, hint)
            return
        cmd_run(cfg)
        return

    logger.info("=== 桌面端启动 ===")
    from gui.app import run
    run()


if __name__ == "__main__":
    main()
