"""页面弹窗处理：多课程保护、登录态失效等干扰弹窗。

多课程保护弹窗（来自实测截图）：
  文案："您打开了多门课程，该课程已暂停学习" / "同一时间只可以学习一门课程"
  按钮："关闭页面"、"刷新页面，继续学习"
  处理：优先点"刷新页面，继续学习"恢复学习；其次"关闭页面"由上层重进。

登录态失效弹窗（来自实测截图）：
  标题"提示"，文案"您已退出登录，请重新登录。"，按钮"确定"
  处理：关闭弹窗 → 抛 SessionExpiredError → 上层自动重新登录并回到刚才的课程继续学
  （不处理的话：视频被暂停，打卡/多课程检测都认不出它 → 一直卡到单片段超时）
"""
from __future__ import annotations

import time

from playwright.sync_api import Frame, Locator, Page

from .locator import iter_frames
from .logger import logger


MULTI_COURSE_HINTS = ("您打开了多门课程", "该课程已暂停学习", "同一时间只可以学习一门课程")
RESUME_TEXTS = ("刷新页面，继续学习", "刷新页面", "继续学习")
CLOSE_TEXTS = ("关闭页面",)

# 每日学习时长上限弹窗（来自实测截图）：
#   "该项目课程学习时长每日最多6小时，您今日已累计学习6小时，休息一下明天继续！"
#   出现后当天后续学习全部无效，必须立即停止、关浏览器，明天再来。
DAILY_LIMIT_HINTS = (
    "每日最多", "每日累计", "已累计学习", "学习时长每日", "学习时长每天",
    "休息一下明天继续", "休息一下，明天继续", "休息一下明天",
)


class DailyLimitError(RuntimeError):
    """今日学习时长已达平台上限，继续学习无效。上层应停止并关闭浏览器。"""


def has_daily_limit_dialog(page: Page) -> bool:
    """是否出现"每日学习时长已达上限"弹窗（多个可见文本命中才算，避免误判）。

    该弹窗文本被拆成多个 <h4>，如"该项目课程学习时长每日最多6小"、"时，您今日已累计学习6小时…"。
    hint 都是平台特有的强特征词（普通弹窗不会含），任一命中即确认，避免文案微调导致漏检。
    """
    for frame in iter_frames(page):
        for hint in DAILY_LIMIT_HINTS:
            if _find_visible_text(frame, hint) is not None:
                return True
    return False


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


# ---------- 登录态失效弹窗（"您已退出登录，请重新登录。"） ----------

SESSION_EXPIRED_HINTS = ("您已退出登录", "请重新登录", "登录已过期", "登录已失效")


class SessionExpiredError(RuntimeError):
    """学习途中登录态失效 / 弹窗刷新后页面异常。

    need_login=True 表示确实掉登录（跳了 /login），需要走自动重新登录；
    need_login=False 表示点击确定后页面刷新异常（空白/超时），交课程层回课程页刷新重试。
    """

    def __init__(self, msg: str = "", need_login: bool = False):
        super().__init__(msg)
        self.need_login = need_login


def has_session_expired_dialog(page: Page) -> bool:
    """是否出现"您已退出登录，请重新登录"弹窗（或同类登录失效提示）。"""
    for frame in iter_frames(page):
        for hint in SESSION_EXPIRED_HINTS:
            if _find_visible_text(frame, hint) is not None:
                return True
    return False


def dismiss_session_expired_dialog(page: Page) -> bool:
    """关闭登录失效弹窗（点"确定"）。

    实测 DOM（layui 弹窗）：
      <div class="layui-layer layui-layer-dialog">
        <div class="layui-layer-title">提示</div>
        <div class="layui-layer-content">您已退出登录，请重新登录。</div>
        <div class="layui-layer-btn"><a class="layui-layer-btn0">确定</a></div>
      </div>
    按钮是 <a class="layui-layer-btn0">确定</a>（不是 <button>），优先按 class 找；
    用 JS 点击：点完页面很可能立刻自动刷新，普通 click() 等待会被导航打断。
    """
    for frame in iter_frames(page):
        hit = any(_find_visible_text(frame, h) is not None for h in SESSION_EXPIRED_HINTS)
        if not hit:
            continue
        candidates: list[tuple[str, Locator]] = []
        try:
            l0 = frame.locator(".layui-layer-btn0")
            for i in range(min(l0.count(), 5)):
                if l0.nth(i).is_visible():
                    candidates.append(("layui-layer-btn0", l0.nth(i)))
        except Exception:
            pass
        for txt in ("确定", "我知道了", "关闭"):
            btn = _find_visible_button(frame, txt)
            if btn is not None:
                candidates.append((txt, btn))
        for label, btn in candidates:
            try:
                btn.evaluate("e => e.click()")
                logger.info("已点登录失效弹窗【%s】", label)
                return True
            except Exception as e:
                try:
                    btn.click(timeout=3000)
                    logger.info("已点登录失效弹窗【%s】", label)
                    return True
                except Exception as e2:
                    logger.debug("点弹窗按钮失败(%s): %s / %s", label, e, e2)
        logger.warning("登录失效弹窗出现但未找到确定按钮")
        return False
    return False
    return False
