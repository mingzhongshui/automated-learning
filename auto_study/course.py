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
from .dialogs import SessionExpiredError, dismiss_session_expired_dialog, has_session_expired_dialog
from .humanize import Humanizer
from .locator import active_video, iter_frames
from .logger import logger
from .navigate import LoginTimeoutError, Navigator
from .signature import CourseSignatureExpired, CourseUnplayable
from .status import update_status
from .uilog import ui_log
from .video import VideoLearner


class CourseRunner:
    def __init__(self, cfg: Config, checkin: CheckinHandler, learner: VideoLearner,
                 humanizer: Humanizer | None = None, navigator: Navigator | None = None):
        self.cfg = cfg
        self.checkin = checkin
        self.learner = learner
        self.humanizer = humanizer
        self.navigator = navigator
        # 本次运行因签名过期跳过的课程（内存态，供日志汇总）
        self._skipped_signature_courses: list[str] = []
        self._list_page_no: int = 1  # 当前分类的课程列表页码（从1开始）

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
                except Exception as e:
                    last_err = e
                    if isinstance(e, LoginTimeoutError):
                        # 登录未完成：不要再重试（否则又要等一轮登录超时）
                        logger.warning("登录未完成，停止重试: %s", e)
                        break
                    # 包含 Playwright Error（如导航被页面自身跳转打断：Navigation ... interrupted by ...）
                    logger.warning("入口引导第 %d 次失败: %s", attempt, str(e).splitlines()[0][:160])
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

        # 课程分类标签（人工智能课 / 其他通识课 / 专业课 ...）：
        # 每个分类下有各自的课程列表，要逐个分类学完；"研修总结"等非课程标签跳过。
        all_tabs = self._category_tabs(page)
        if not all_tabs:
            for _ in range(5):  # 分类标签可能异步渲染，稍等
                time.sleep(1)
                all_tabs = self._category_tabs(page)
                if all_tabs:
                    break
        tab_titles = [t["title"] for t in all_tabs if t.get("title")]
        if not tab_titles:
            tab_titles = [""]  # 无分类标签结构（旧页面/单列表）：按默认列表处理
        logger.info("课程分类: %s", " / ".join(tab_titles) or "(无，按单列表处理)")
        cats = [{"name": t, "status": "pending"} for t in tab_titles if t]
        update_status(categories=cats, message="正在遍历课程分类")

        visited: set[tuple[str, str]] = set()
        for tab_title in tab_titles:
            if tab_title and self._is_non_course_tab(tab_title):
                logger.info("跳过非课程分类: %s", tab_title)
                continue
            if tab_title and not self._switch_tab(page, tab_title):
                logger.warning("切换分类「%s」失败，跳过", tab_title)
                continue
            logger.info("=== 分类[%s] ===", tab_title or "默认")
            self._list_page_no = 1  # 每个分类从第1页开始
            update_status(category=tab_title or "默认", message=f"正在学习分类：{tab_title or '默认'}", pct=0)
            for c in cats:
                if c["name"] == tab_title:
                    c["status"] = "learning"
                elif c["status"] == "learning":
                    c["status"] = "done"
            update_status(categories=list(cats))

            while True:
                # 登录态失效弹窗（"您已退出登录，请重新登录"）：关闭 → 重新登录 → 回当前分类
                if has_session_expired_dialog(page):
                    page = self._handle_session_expired(page, tab_title)
                    if page is None:
                        logger.error("登录态失效且重新登录未完成，停止学习")
                        return
                    continue

                # 等列表数据完整（有进度列）再遍历，避免读到残缺行文本导致重复进入
                if not self._wait_course_list_ready(page, timeout=20):
                    if has_session_expired_dialog(page):
                        page = self._handle_session_expired(page, tab_title)
                        if page is None:
                            logger.error("登录态失效且重新登录未完成，停止学习")
                            return
                        continue
                    logger.warning("列表数据未就绪，跳过该分类: %s", tab_title or "默认")
                    break
                cards = self._course_rows(page)
                if not cards:
                    logger.info("分类「%s」没有课程，跳过", tab_title or "默认")
                    break

                next_course = None
                for card in cards:
                    try:
                        # 去重标识用【分类+课程名】而非整行文本：
                        # 行文本会随进度变化、渲染不完整而变化，导致同一门课被重复进入
                        name = self._course_name(card, "").strip()
                        key = name or card.inner_text().strip()[:100]
                    except Exception:
                        continue
                    vkey = (tab_title, key)
                    if vkey in visited:
                        continue
                    if self._is_done(card):
                        logger.info("跳过已完成课程: %s", name or key[:30])
                        ui_log(f"跳过已完成课程：{name or key[:30]}")
                        visited.add(vkey)
                        continue
                    next_course = (card, vkey, name)
                    break

                if next_course is None:
                    # 当前页处理完：若有下一页则翻页继续，否则该分类才算完成
                    cur_pg, total_pg = self._page_info(page)
                    if cur_pg < total_pg:
                        logger.info("分类「%s」第 %d/%d 页处理完，翻到下一页", tab_title or "默认", cur_pg, total_pg)
                        ui_log(f"【{tab_title or '默认'}】第 {cur_pg} 页学完，继续第 {cur_pg+1} 页")
                        if self._goto_list_page(page, cur_pg + 1):
                            self._list_page_no = cur_pg + 1
                            continue
                        # 翻页失败则按完成处理，避免死循环
                        logger.warning("翻页失败，分类「%s」按已处理完毕退出", tab_title or "默认")
                    logger.info("分类「%s」全部 %d 页课程已处理完毕", tab_title or "默认", self._list_page_no)
                    ui_log(f"分类【{tab_title or '默认'}】已完成")
                    for c in cats:
                        if c["name"] == tab_title:
                            c["status"] = "done"
                    update_status(categories=list(cats))
                    break

                card, vkey, name = next_course
                visited.add(vkey)
                name = name or self._course_name(card, vkey[1])
                logger.info("进入课程: %s", name)
                ui_log(f"开始学习课程：{name}")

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
                try:
                    self.learner.learn_all_in_course(learn_page, course_name=name)
                except CourseSignatureExpired as e:
                    # 本课程所有视频签名过期（平台临时状态），本次跳过、下次重测。
                    # 已加入 visited，不会在本轮反复进入造成死循环。
                    skipped_name = e.course_name or name
                    # 汇总：本次已跳过的课程全程可查（开发者日志）
                    self._skipped_signature_courses.append(skipped_name)
                    logger.info("签名过期跳过课程: %s（%d个视频源失效，下次启动重新检测）",
                                skipped_name, e.total)
                    ui_log(f"跳过课程【{skipped_name}】：{e.total} 个视频源已失效，本次不学，下次自动重试")
                    self._back_to_list(page, learn_page)
                    # 关键：_back_to_list 会 goto entry_url 重置到默认分类第1页，
                    # 必须恢复"分类 + 页码"，否则读到默认分类首页，
                    # 误判"当前分类已全部处理完毕"，漏掉其余课程和后续分页。
                    self._restore_list_view(page, tab_title, self._list_page_no)
                    continue
                except CourseUnplayable as e:
                    # 课程页持续找不到视频（黑屏"请刷新试试"），本次跳过避免无限循环
                    skipped_name = e.course_name or name
                    self._skipped_signature_courses.append(skipped_name)
                    logger.warning("课程不可播放跳过: %s（%s，下次重测）", skipped_name, e.reason)
                    self._back_to_list(page, learn_page)
                    self._restore_list_view(page, tab_title, self._list_page_no)
                    continue
                except SessionExpiredError as e:
                    # 视频页弹窗后刷新空白/异常 → 回课程页刷新重试（最多 3 次，间隔 5 秒）
                    # 真掉登录（跳 /login）→ 走自动重新登录
                    logger.warning("学习途中登录态失效/页面异常：%s", e)
                    if getattr(e, "need_login", False):
                        new_page = self._relogin_and_resume(page)
                    else:
                        new_page = self._recover_course_page(page)
                    if new_page is None:
                        logger.error("页面恢复失败，退出程序")
                        return
                    page = new_page
                    visited.discard(vkey)  # 允许重试这门未学完的课
                    self._restore_list_view(page, tab_title, self._list_page_no)
                    continue

                self._back_to_list(page, learn_page)

                # 登录态可能在学习途中失效：返回列表时被重定向到登录页
                if "/login" in (page.url or "").lower():
                    logger.warning("返回课程列表时被重定向到登录页，重新登录后继续")
                    new_page = self._relogin_and_resume(page)
                    if new_page is None:
                        logger.error("重新登录未完成，停止学习")
                        return
                    page = new_page

                # 返回列表会 goto entry_url（重置到默认分类第1页）→ 恢复分类+页码继续
                self._restore_list_view(page, tab_title, self._list_page_no)

        logger.info("全部分类课程已处理完毕")
        # 本次运行跳过的签名过期课程汇总（用户可在日志中一次看清）
        if self._skipped_signature_courses:
            summary = "、".join(self._skipped_signature_courses)
            logger.info("本次因视频源签名过期跳过 %d 门课程：%s", len(self._skipped_signature_courses), summary)
            ui_log(f"本次有 {len(self._skipped_signature_courses)} 门课程因视频源失效跳过（下次自动重试）：{summary}")

    # ---------- 登录态失效恢复 ----------

    def _handle_session_expired(self, page: Page, tab_title: str = "") -> Page | None:
        """课程列表页出现登录失效弹窗：点确定 → 等刷新。

        刷新后列表恢复就用它；跳 /login 则走自动重新登录；否则回课程页刷新重试。
        返回可用的课程列表页；None 表示恢复失败（上层停止）。
        """
        dismiss_session_expired_dialog(page)
        try:
            page.wait_for_timeout(1500)  # 给页面自动刷新留时间
        except Exception:
            time.sleep(1.5)
        if "/login" in (page.url or "").lower():
            new_page = self._relogin_and_resume(page)
        elif self._wait_course_list_ready(page, timeout=10):
            new_page = page
        else:
            new_page = self._recover_course_page(page)
        if new_page is None:
            return None
        if tab_title:
            self._switch_tab(new_page, tab_title)
        return new_page

    def _relogin_and_resume(self, page: Page) -> Page | None:
        """重新走入口导航（登录态失效时 navigate 内部会自动弹登录页并等待登录）回到课程列表。"""
        if not self.navigator:
            logger.error("未配置导航器，无法自动重新登录")
            return None
        self._close_old_lesson_pages(page)
        for attempt in range(1, 3):
            try:
                new_page = self.navigator.navigate_to_classroom(page)
                logger.info("已重新登录并回到课程列表: %s", (new_page.url or "")[:60])
                return new_page
            except LoginTimeoutError as e:
                logger.error("重新登录未完成: %s", e)
                return None
            except Exception as e:
                logger.warning("重新登录第 %d 次失败: %s", attempt, e)
                time.sleep(3)
        return None

    def _recover_course_page(self, page: Page, attempts: int = 3,
                             ready_timeout: int = 15, retry_gap: int = 5) -> Page | None:
        """视频页刷新后空白/异常：回到课程列表页刷新重试。

        规则：回课程页 → 刷新 → 若仍空白/异常 → 隔 5 秒再刷；最多 3 次。
        3 次都失败 → 记日志说明原因并返回 None（上层退出程序）。
        """
        for attempt in range(1, attempts + 1):
            logger.warning("回到课程列表页刷新（第 %d/%d 次）…", attempt, attempts)
            try:
                page.goto(self.cfg.entry_url, wait_until="domcontentloaded", timeout=30000)
            except Exception as e:
                logger.warning("打开课程页失败（第 %d/%d 次）: %s",
                               attempt, attempts, str(e).splitlines()[0][:140])
            else:
                time.sleep(2)
                if self._wait_course_list_ready(page, timeout=ready_timeout):
                    logger.info("课程列表页已恢复正常（第 %d/%d 次尝试）", attempt, attempts)
                    return page
                logger.warning("课程页刷新后仍空白/异常（第 %d/%d 次）", attempt, attempts)
            if attempt < attempts:
                time.sleep(retry_gap)
        logger.error(
            "连续 %d 次刷新课程页仍空白/异常（可能是网络不稳定或平台异常），退出程序", attempts
        )
        return None

    # ---------- 课程分类标签（人工智能课 / 其他通识课 / 专业课 / 研修总结 ...） ----------

    # 非课程类标签：不学习（如"研修总结"不是课程列表）
    _NON_COURSE_TAB_HINTS = ("研修总结",)

    @classmethod
    def _is_non_course_tab(cls, title: str) -> bool:
        t = (title or "").replace(" ", "")
        return any(h in t for h in cls._NON_COURSE_TAB_HINTS)

    def _category_tabs(self, page: Page) -> list[dict]:
        """读取课程分类标签列表 [{idx, title, active}]（按页面顺序）。

        真实 DOM：
          <div class="assessItem-part">
            <div class="item-one assess-active">
              <span class="item-img"><img .../></span>
              <span class="item-title">人工智能课</span>
            </div>
            ...（其他通识课、专业课、研修总结）
          </div>
        以 .item-title 取标题；无 item-title 时用整块文本（如"研修总结"）。
        """
        js = """() => {
            let items = [];
            document.querySelectorAll('[class*="assessItem"]').forEach(r => {
                r.querySelectorAll('.item-one').forEach(e => items.push(e));
            });
            if (!items.length) items = Array.from(document.querySelectorAll('.item-one'));
            return items.map((e, i) => {
                const t = e.querySelector('.item-title');
                return {
                    idx: i,
                    title: ((t ? t.innerText : e.innerText) || '').trim().slice(0, 30),
                    active: (e.className || '').toString().indexOf('assess-active') >= 0
                };
            });
        }"""
        try:
            return page.evaluate(js) or []
        except Exception:
            return []

    def _switch_tab(self, page: Page, title: str) -> bool:
        """点击指定分类标签，等激活态切过去、列表刷新。"""
        target = None
        for t in self._category_tabs(page):
            if t["title"] == title:
                target = t
                break
        if target is None:
            logger.warning("未找到分类标签: %s", title)
            return False
        if target.get("active"):
            return True
        try:
            ok = page.evaluate("""(idx) => {
                let items = [];
                document.querySelectorAll('[class*="assessItem"]').forEach(r => {
                    r.querySelectorAll('.item-one').forEach(e => items.push(e));
                });
                if (!items.length) items = Array.from(document.querySelectorAll('.item-one'));
                const el = items[idx];
                if (!el) return false;
                el.click();
                return true;
            }""", target["idx"])
            if not ok:
                return False
        except Exception as e:
            logger.warning("点击分类标签失败(%s): %s", title, e)
            return False

        # 等激活态切到目标标签（最多 8 秒），再多等一会儿列表接口返回
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                active_now = [t["title"] for t in self._category_tabs(page) if t.get("active")]
                if title in active_now:
                    break
            except Exception:
                pass
            time.sleep(0.5)
        time.sleep(1.5)
        logger.info("已切换到分类: %s", title)
        return True

    # ---------- 课程列表分页 ----------
    def _page_info(self, page: Page) -> tuple[int, int]:
        """读取分页：返回 (当前页, 总页数)。无分页返回 (1, 1)。"""
        try:
            info = page.evaluate("""() => {
                const pager = document.querySelector('.pagination-container .el-pager')
                    || document.querySelector('.el-pager');
                if (!pager) return {cur:1, total:1};
                const nums = Array.from(pager.querySelectorAll('li.number'))
                    .map(li => parseInt((li.innerText||'').trim(), 10))
                    .filter(n => !isNaN(n));
                const active = pager.querySelector('li.number.active');
                const cur = active ? parseInt((active.innerText||'').trim(),10) : 1;
                const total = nums.length ? Math.max.apply(null, nums) : 1;
                return {cur: cur||1, total: total||1};
            }""")
            return int(info.get("cur") or 1), int(info.get("total") or 1)
        except Exception:
            return 1, 1

    def _goto_list_page(self, page: Page, n: int) -> bool:
        """点击分页到第 n 页，等待列表刷新。"""
        try:
            ok = page.evaluate("""(n) => {
                const pager = document.querySelector('.pagination-container .el-pager')
                    || document.querySelector('.el-pager');
                if (!pager) return false;
                const li = Array.from(pager.querySelectorAll('li.number'))
                    .find(e => (e.innerText||'').trim() === String(n));
                if (!li || li.classList.contains('active')) return false;
                li.click();
                return true;
            }""", n)
            if not ok:
                return False
        except Exception as e:
            logger.warning("点击分页第%d页失败: %s", n, e)
            return False
        time.sleep(2)
        self._wait_course_list_ready(page, timeout=15)
        logger.info("课程列表翻到第 %d 页", n)
        return True

    def _restore_list_view(self, page: Page, tab_title: str, page_no: int) -> None:
        """返回列表后恢复现场：切回分类 + 翻回原页码（goto会重置为默认分类第1页）。"""
        if tab_title:
            self._switch_tab(page, tab_title)
        if page_no > 1:
            self._goto_list_page(page, page_no)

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
            # 登录态失效弹窗挡住页面：提前返回，交由上层恢复登录（不用傻等 20 秒）
            if has_session_expired_dialog(page):
                return False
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
