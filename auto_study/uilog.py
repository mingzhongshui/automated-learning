"""面向普通用户的人话日志：单独写 logs/ui.log，GUI 默认只显示这个文件。

开发者日志继续写 logs/study.log（完整、含调试细节），GUI 可切到"开发者模式"查看。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .config import PROJECT_ROOT

UI_LOG = PROJECT_ROOT / "logs" / "ui.log"

# 过滤词：即使有人误用了 logger.info，这些调试型日志也不会进 ui.log
DEBUG_HINTS = (
    "banner", "令牌", "SSO", "sso", "banner数量", "首页 banner", "锁定学习入口",
    "启动浏览器", "注入 stealth", "channel=", "探测", "api/v2", "casLogin",
    "iframe", "定位", "元素", "selector", "脚本",
)


def ui_log(message: str, level: str = "INFO") -> None:
    """写入人话日志（GUI 用户模式显示）：只保留时间 + 大白话，不带 [INFO] 等技术前缀。

    level 参数保留兼容旧调用，但不写入文件——完整级别信息在 study.log（开发者模式）。
    """
    if not message:
        return
    if any(h in message for h in DEBUG_HINTS):
        return
    try:
        UI_LOG.parent.mkdir(parents=True, exist_ok=True)
        with UI_LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime('%H:%M:%S')} {message}\n")
    except Exception:
        pass  # 人话日志失败绝不影响学习
