"""页面弹窗处理：多课程保护等干扰弹窗。

多课程保护弹窗（来自实测截图）：
  文案："您打开了多门课程，该课程已暂停学习" / "同一时间只可以学习一门课程"
  按钮："关闭页面"、"刷新页面，继续学习"
  处理：优先点"刷新页面，继续学习"恢复学习；其次"关闭页面"由上层重进。
"""
from __future__ import annotations

import time

from playwright.sync_api import Frame, Locator, Page

from .locator import iter_frames
from .logger import logger


MULTI_COURSE_HINTS = ("您打开了多门课程", "该课程已暂停学习", "同一时间只可以学习一门课程")
RESUME_TEXTS = ("刷新页面，继续学习", "刷新页面", "继续学习")
CLOSE_TEXTS = ("关闭页面",)


def _find_visible_text(frame: Frame, text: str) -> Locator | None:
    try:
        loc = frame.get_by_text(text)
        for i in range(loc.count()):
            if loc.nth(i).is_visible():
                return loc.nth(i)
    except Exception:
        pass
    return None


def _find_visible_button(frame: Frame, text: str) -> Locator | None:
    try:
        btn = frame.get_by_role("button", name=text)
        for i in range(btn.count()):
            if btn.nth(i).is_visible():
                return btn.nth(i)
    except Exception:
        pass
    # 有些是 <a> 或 div 按钮
    try:
        loc = frame.get_by_text(text, exact=False)
        for i in range(loc.count()):
            if loc.nth(i).is_visible():
                return loc.nth(i)
    except Exception:
        pass
    return None


def has_multi_course_dialog(page: Page) -> bool:
    """是否出现多课程保护弹窗。"""
    for frame in iter_frames(page):
        for hint in MULTI_COURSE_HINTS:
            if _find_visible_text(frame, hint) is not None:
                return True
    return False


def handle_multi_course_dialog(page: Page) -> bool:
    """处理多课程弹窗：点"刷新页面，继续学习"恢复。

    返回 True 表示检测到并已处理。
    """
    for frame in iter_frames(page):
        hit = any(_find_visible_text(frame, h) is not None for h in MULTI_COURSE_HINTS)
        if not hit:
            continue
        logger.warning("检测到多课程保护弹窗，尝试恢复学习")
        # 1) 优先"刷新页面，继续学习"
        for txt in RESUME_TEXTS:
            btn = _find_visible_button(frame, txt)
            if btn is not None:
                try:
                    btn.click(timeout=5000)
                    logger.info("已点击【%s】，等待恢复", txt)
                    time.sleep(3)
                    return True
                except Exception as e:
                    logger.debug("点击【%s】失败: %s", txt, e)
        # 2) 其次"关闭页面"（由上层重新进入课程）
        for txt in CLOSE_TEXTS:
            btn = _find_visible_button(frame, txt)
            if btn is not None:
                try:
                    btn.click(timeout=5000)
                    logger.warning("已点击【%s】，需重新进入课程", txt)
                    time.sleep(2)
                    return True
                except Exception:
                    pass
        logger.warning("多课程弹窗出现但未找到可点击按钮")
        return True
    return False
