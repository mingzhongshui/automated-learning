"""课程列表遍历：跳过已完成，逐个进入课程页面学习。

真实 DOM（来自录制数据）：
  课程行：包含 a.btn.study-btn（"学习"）与 span.course-name（课程名）
  已完成标记：行内含"已完成"或进度 100%
  筛选标签：全部 / 学习中 / 未学习 / 已完成
"""
from __future__ import annotations

import re
import time
from urllib.parse import urlparse

from playwright.sync_api import Locator, Page

from .checkin import CheckinHandler
from .config import Config
from .humanize import Humanizer
from .locator import active_video, iter_frames
from .logger import logger
from .navigate import LoginTimeoutError, Navigator
from .video import VideoLearner


class CourseRunner:
    def __init__(self, cfg: Config, checkin: CheckinHandler, learner: VideoLearner,
                 humanizer: Humanizer | None = None, navigator: Navigator | None = None):
        self.cfg = cfg
        self.checkin = checkin
        self.learner = learner
        self.humanizer = humanizer
        self.navigator = navigator

    def run(self, page: Page) -> None:
        # 入口引导：必须从 SSO 走令牌跳转链路，直接访问课程列表页会被踢到登录页
        if self.navigator:
            ok = False
            last_err = None
            for attempt in range(1, 3):  # 偶发加载问题（如 banner 未渲染）重试一次
                try:
                    page = self.navigator.navigate_to_classroom(page)
                    ok = True
                    break
                except RuntimeError as e:
                    last_err = e
                    if isinstance(e, LoginTimeoutError):
                        # 登录未完成：不要再重试（否则又要等一轮登录超时）
                        logger.warning("登录未完成，停止重试: %s", e)
                        break
                    logger.warning("入口引导第 %d 次失败: %s", attempt, e)
                    time.sleep(3)
            if not ok:
                logger.error("入口引导失败（已重试）: %s", last_err)
                return
        else:
            logger.info("打开入口页面: %s", self.cfg.entry_url)
            page.goto(self.cfg.entry_url, wait_until="domcontentloaded")
            time.sleep(3)

        if self._is_video_page(page):
            logger.info("入口为视频播放页，直接学习该课程")
            self.learner.learn_all_in_course(page, course_name=self._page_title(page))
            return

        visited: set[str] = set()
        while True:
            # 等列表数据完整（有进度列）再遍历，避免读到残缺行文本导致重复进入
            if not self._wait_course_list_ready(page, timeout=20):
                logger.warning("课程列表数据未就绪，请运行 python main.py probe 抓取结构")
                return
            cards = self._course_rows(page)
            if not cards:
                logger.warning("未识别到课程列表，请运行 python main.py probe 抓取结构")
                return

            next_course = None
            for card in cards:
                try:
                    # 去重标识用【课程名】而非整行文本：
                    # 行文本会随进度变化、渲染不完整而变化，导致同一门课被重复进入
                    name = self._course_name(card, "").strip()
                    key = name or card.inner_text().strip()[:100]
                except Exception:
                    continue
                if key in visited:
                    continue
                if self._is_done(card):
                    logger.info("跳过已完成课程: %s", name or key[:30])
                    visited.add(key)
                    continue
                next_course = (card, key, name)
                break

            if next_course is None:
                logger.info("全部课程已处理完毕")
                return

            card, key, name = next_course
            visited.add(key)
            name = name or self._course_name(card, key)
            logger.info("进入课程: %s", name)

            # 关键：进入新课程前关闭所有旧课程页
            # 网站有"多门课程保护"：同时打开多门课会暂停学习
            self._close_old_lesson_pages(page)

            if not self._enter_course(page, card):
                logger.warning("进入课程失败，继续下一个")
                # 失败也要清理可能打开了一半的课程页
                self._close_old_lesson_pages(page)
                continue

            time.sleep(3)
            learn_page = self._find_learning_page(page)
            self.learner.learn_all_in_course(learn_page, course_name=name)
            self._back_to_list(page, learn_page)

    def _close_old_lesson_pages(self, page: Page) -> int:
        """关闭所有旧的课程视频页（videorevision），确保同一时间只有一门课。

        网站有"多门课程保护"：同时打开多门课会弹出"该课程已暂停学习"。
        返回关闭的数量。
        """
        closed = 0
        for pg in list(page.context.pages):
            try:
                if pg.is_closed():
                    continue
                url = pg.url
                if "/videorevision/" in url or "/p/course/video" in url:
                    pg.close()
                    closed += 1
            except Exception:
                continue
        if closed:
            logger.info("已关闭 %d 个旧课程页（避免多课程保护）", closed)
            time.sleep(1)
        return closed

    def _find_learning_page(self, page: Page) -> Page:
        """找到含视频播放器的页面（可能是新标签页）。"""
        for pg in page.context.pages:
            try:
                if pg.is_closed():
                    continue
                if active_video(pg) is not None or "/videorevision/" in pg.url:
                    return pg
            except Exception:
                continue
        return page

    def _back_to_list(self, list_page: Page, learn_page: Page) -> None:
        """返回课程列表并刷新，确保进度数据是最新的。

        关键：关闭学习页后列表页不会自动刷新，直接读会拿到残缺的行文本
        （例如只剩"01:36:48  1"），导致 _is_done 误判未完成、重复进入同一门课。
        """
        logger.info("返回课程列表")
        try:
            if learn_page is not list_page and not learn_page.is_closed():
                learn_page.close()
            list_page.bring_to_front()
        except Exception as e:
            logger.warning("返回列表切换失败: %s", e)

        # 主动重新加载，拿最新进度（登录态已在，直接打开即可）
        try:
            list_page.goto(self.cfg.entry_url, wait_until="domcontentloaded")
        except Exception as e:
            logger.warning("重新加载课程列表失败: %s", e)

        # 等待进度列渲染完成再继续，否则会读到残缺文本
        if not self._wait_course_list_ready(list_page, timeout=25):
            logger.warning("返回列表后数据未就绪，下一轮将重试")

    def _wait_course_list_ready(self, page: Page, timeout: int = 20) -> bool:
        """等待课程列表渲染出带进度的行（文本含 XX%）。

        返回 False 表示超时仍未就绪。
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                cards = self._course_rows(page)
            except Exception:
                cards = []
            for c in cards:
                try:
                    txt = c.inner_text()
                except Exception:
                    continue
                if re.search(r"\d{1,3}\s*%", txt):
                    return True
            time.sleep(1)
        return False

    def _is_video_page(self, page: Page) -> bool:
        path = urlparse(page.url).path
        return "/videorevision/" in path or "/video" in path.lower() or active_video(page) is not None

    def _page_title(self, page: Page) -> str:
        try:
            return page.title()[:60]
        except Exception:
            return ""

    def _course_rows(self, page: Page) -> list[Locator]:
        out: list[Locator] = []
        for frame in iter_frames(page):
            try:
                btns = frame.locator(self.cfg.selectors.study_button_css)
                if btns.count() == 0:
                    btns = frame.get_by_text(self.cfg.selectors.study_button, exact=True)
                for i in range(btns.count()):
                    btn = btns.nth(i)
                    if not btn.is_visible():
                        continue
                    row = self._closest_row(btn)
                    if row is not None:
                        out.append(row)
            except Exception:
                continue
        return out

    @staticmethod
    def _closest_row(btn: Locator) -> Locator | None:
        # 真实结构：课程列表是 Element UI 表格，一行 = tr.el-table__row（含课程名/进度/学习按钮）
        for xp in (
            "xpath=ancestor::tr[contains(@class,'el-table__row')][1]",
            "xpath=ancestor::tr[1]",
            "xpath=ancestor::div[.//span[contains(@class,'course-name')]][last()]",
            "xpath=ancestor::li[1]",
            "xpath=ancestor::div[1]",
        ):
            try:
                row = btn.locator(xp)
                if row.count() > 0:
                    return row.first
            except Exception:
                continue
        return None

    def _course_name(self, card: Locator, fallback: str) -> str:
        try:
            name_loc = card.locator(self.cfg.selectors.course_name_css)
            if name_loc.count() > 0:
                return name_loc.first.inner_text().strip()[:50]
        except Exception:
            pass
        return fallback.split("\n")[0][:40]

    def _is_done(self, row: Locator) -> bool:
        """课程是否已完成：只认行内明确的进度 100%。

        不能用笼统的"已完成"文字判断——列表顶部的学时统计（如"已完成1.08学时"）
        可能被算进行文本，导致未完成课程被误判跳过。
        """
        try:
            txt = row.inner_text()
        except Exception:
            return False
        # 提取形如 91% / 100% 的进度值（取最后一个，通常是该课程的进度）
        pcts = re.findall(r"(\d{1,3})\s*%", txt)
        if pcts:
            return any(int(p) >= 100 for p in pcts)
        return False

    def _click_study(self, page: Page, btn: Locator) -> None:
        """点击学习按钮。

        课程列表是 Element UI 表格，"学习"是 <a class="btn study-btn">（无 href，
        靠 Vue 事件）。human_click 的随机偏移易点空，改用 JS click 更可靠；
        仍保留一次人类化移动轨迹（若启用），但点击用 JS 触发。
        """
        try:
            btn.evaluate("e => e.click()")
            return
        except Exception:
            pass
        if self.humanizer:
            self.humanizer.human_click(page, btn)
        else:
            btn.click(timeout=8000)

    def _enter_course(self, page: Page, row: Locator) -> bool:
        """点击课程的学习按钮，等待视频页出现（当前页跳转或新标签均可）。"""
        sel = self.cfg.selectors
        try:
            btn = row.locator(sel.study_button_css)
            if btn.count() == 0:
                btn = row.get_by_text(sel.study_button, exact=True)
            if btn.count() == 0:
                return False
            self._click_study(page, btn.first)
        except Exception as e:
            logger.warning("点击学习按钮异常: %s", e)
            return False

        # 等待视频页出现（可能是当前页跳转，也可能是新标签）
        # 放宽到 25 秒：新标签先 about:blank 再加载，课程页 URL 可能延迟出现
        deadline = time.time() + 25
        while time.time() < deadline:
            for pg in page.context.pages:
                try:
                    if pg.is_closed():
                        continue
                    url = pg.url
                    # 命中视频页 URL
                    if "/videorevision/" in url:
                        logger.info("已进入课程视频页: %s", url[:60])
                        # 等页面加载出 video 元素再返回，避免后续误判
                        self._wait_video_ready(pg, timeout=10)
                        return True
                    # 兜底：页面已有 video 元素（URL 可能还未更新）
                    if active_video(pg) is not None:
                        logger.info("页面已出现视频元素: %s", url[:60])
                        return True
                except Exception:
                    continue
            time.sleep(0.5)
        logger.warning("点击学习后 25 秒内未出现视频页")
        return False

    @staticmethod
    def _wait_video_ready(pg: Page, timeout: int = 10) -> bool:
        """等待视频页内出现可播放的 video 元素（duration>0）。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                v = active_video(pg)
                if v is not None and v.get("duration", 0) > 0:
                    return True
            except Exception:
                pass
            time.sleep(0.5)
        return False
