"""入口引导：从 SSO 出发，走完整令牌跳转链路进入 ttcdw 课程列表。

关键机制（来自录制数据）：
  ttcdw 的登录态依赖 SSO 带令牌跳转，直接访问课程列表页会被踢到 ttcdw 登录页。
  正确链路：
    auth.jx.smartedu.cn (SSO，已登录则自动跳 home)
      -> www.jx.smartedu.cn/home
      -> 点击首页 banner 图 img[class*='img-banner']
      -> ttcdw.cn/p/uc/thirdLogin/casLogin?account=<令牌>   ← 令牌传递
      -> ttcdw.cn/h/spec/jxjszhpt/ (落地页)
      -> 点击 "立即学习" a.nav-learn-btn
      -> ttcdw.cn/p/uc/myClassroom/... (课程列表)
"""
from __future__ import annotations

import time

from playwright.sync_api import Page

from .config import Config
from .humanize import Humanizer
from .locator import iter_frames
from .logger import logger


class Navigator:
    def __init__(self, cfg: Config, humanizer: Humanizer | None = None):
        self.cfg = cfg
        self.humanizer = humanizer

    def navigate_to_classroom(self, page: Page) -> Page:
        """走完整链路进入课程列表页，返回实际的工作 Page（banner 可能开新标签）。

        抛出 RuntimeError 表示登录态失效，需要重新 login。
        """
        # 清理上次残留的 ttcdw 标签，保证每次导航从干净状态开始
        for pg in list(page.context.pages):
            try:
                if not pg.is_closed() and pg != page and "ttcdw.cn" in pg.url:
                    pg.close()
            except Exception:
                pass

        login_url = self.cfg.login_url or self.cfg.entry_url
        logger.info("从 SSO 出发进入学习平台: %s", login_url[:60])
        page.goto(login_url, wait_until="domcontentloaded")
        time.sleep(2)

        # 1) SSO 的自动跳转不稳定（有时停在 login 页），主动导航到首页
        #    登录态保存在 cookie/storage 中，home 会认；若失效则 home 会显示登录入口
        home_url = "https://www.jx.smartedu.cn/home"
        logger.info("导航到智慧教育首页（验证登录态）")
        page.goto(home_url, wait_until="domcontentloaded")
        # 等首页渲染（轮播、banner 异步加载），多给点时间
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        time.sleep(3)

        # 2) 检查首页是否真的已登录（有可见登录按钮 = 登录态失效）
        if self._home_not_logged_in(page):
            raise RuntimeError(
                "登录态已失效：智慧教育首页未识别到登录状态。请重新运行 python main.py login 登录。"
            )

        # 3) 定位首页所在页面（可能是当前页或其他标签）
        work = page
        for pg in page.context.pages:
            if not pg.is_closed() and "jx.smartedu.cn" in pg.url:
                work = pg
                break
        logger.info("已到达智慧教育首页: %s", work.url[:60])
        time.sleep(1)

        # 3) 点击首页 banner，触发带令牌的 casLogin 跳转
        logger.info("点击首页入口，触发 SSO 令牌跳转")
        if not self._click_banner(work):
            raise RuntimeError("未找到首页学习入口 banner，请运行 probe 抓取首页结构")

        # 4) 等待到达 ttcdw（经过 casLogin 令牌页），可能在新标签
        logger.info("等待跳转到 ttcdw 平台...")
        work = self._wait_and_get_page(work, "ttcdw.cn", timeout=30)
        if work is None:
            raise RuntimeError("未能跳转到 ttcdw")
        time.sleep(2)
        logger.info("已进入 ttcdw: %s", work.url[:70])

        # 5) 若在落地页，点"立即学习"进入课程列表
        if "/h/spec/" in work.url or "/myClassroom" not in work.url:
            logger.info("点击【立即学习】进入课程列表")
            self._click_learn_now(work)

        # 6) 关键：等待课程列表真正出现（跳转有延迟，含 casLogin→落地页→center 多跳）
        work = self._wait_for_classroom(work, timeout=30)
        if work is None:
            # 兜底：此时已带令牌跳转过，ttcdw cookie 已就绪，直接打开课程列表页
            logger.warning("等待课程列表超时，尝试直接打开 entry_url（令牌已注入）")
            for pg in page.context.pages:
                if not pg.is_closed() and "ttcdw.cn" in pg.url:
                    work = pg
                    break
            if work is None:
                work = page
            work.goto(self.cfg.entry_url, wait_until="domcontentloaded")
            time.sleep(3)
            work = self._wait_for_classroom(work, timeout=15)
            if work is None:
                raise RuntimeError("点击后立即学习，且直接打开课程列表页也失败")
        logger.info("课程列表已就绪: %s", work.url[:80])
        # 清理重复标签：关闭其他 myClassroom/ttcdw 标签，只保留一个工作页
        self._dedupe_tabs(work)
        try:
            work.bring_to_front()
        except Exception:
            pass
        return work

    def _wait_for_classroom(self, page: Page, timeout: int) -> Page | None:
        """等待课程列表页出现（有"学习"按钮），返回所在页面。

        跳转链有多跳且延迟：落地页 -> myClassroom -> center，
        期间 URL 逐步变化，以"出现课程按钮"为最终判据最可靠。
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            for pg in page.context.pages:
                try:
                    if pg.is_closed():
                        continue
                    # 课程列表页特征：含 myClassroom 且有"学习"按钮
                    if "myClassroom" in pg.url and pg.locator("a.btn.study-btn").count() > 0:
                        logger.info("检测到课程列表（%d 门课程）", pg.locator("a.btn.study-btn").count())
                        return pg
                except Exception:
                    continue
            time.sleep(1)

        # 超时兜底：若已在 center 页即使没识别到按钮也返回（让后续流程处理）
        for pg in page.context.pages:
            try:
                if not pg.is_closed() and "myClassroom" in pg.url:
                    logger.warning("课程列表按钮未识别，但已在 myClassroom 页，继续")
                    return pg
            except Exception:
                continue
        return None

    def _wait_and_get_page(self, page: Page, fragment: str, timeout: int) -> Page | None:
        """等待某个 URL 片段出现，返回所在页面（含新标签）。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            for pg in page.context.pages:
                try:
                    if not pg.is_closed() and fragment in pg.url:
                        return pg
                except Exception:
                    continue
            time.sleep(0.5)
        return None

    def _home_not_logged_in(self, page: Page) -> bool:
        """判断智慧教育首页是否【未登录】。

        已登录首页顶部显示用户名（如"冯* 教职工"），未登录则有"登 录"按钮。
        必须检查 is_visible()，因为页面常有隐藏的登录表单残留。
        """
        for pg in page.context.pages:
            try:
                if pg.is_closed() or "jx.smartedu.cn" not in pg.url:
                    continue
                # 可见的"登录"按钮 = 未登录
                for name in ("登 录", "登录"):
                    btn = pg.get_by_role("button", name=name)
                    for i in range(btn.count()):
                        if btn.nth(i).is_visible():
                            logger.warning("首页检测到可见登录按钮，判定登录态失效")
                            return True
            except Exception:
                continue
        return False

    def _click_banner(self, page: Page) -> bool:
        """逐个尝试首页 banner，找到跳转到 ttcdw 的那张。

        关键点（实测）：
        - 首页有 11 张轮播 banner，只有特定一张指向学习平台
        - 必须用 JS 的 e.click()（Playwright 点击会被轮播遮挡而超时）
        - 点击会开新标签，点错会开无关标签，需检测并清理
        """
        # 等待轮播 banner 渲染（首页异步加载，可能几秒内为 0 张）
        total = 0
        deadline = time.time() + 25
        while time.time() < deadline:
            imgs = page.locator("img[class*='img-banner']")
            total = imgs.count()
            if total > 0:
                break
            # 兜底候选：slick 轮播内的图片
            alt = page.locator(".slick-slide img, img[src*='/homeadminApi/image/']")
            if alt.count() > 0:
                total = alt.count()
                break
            time.sleep(1)

        if total == 0:
            logger.warning("等待 25 秒后首页仍未出现 banner")
            return False

        imgs = page.locator("img[class*='img-banner']")
        if imgs.count() == 0:
            imgs = page.locator(".slick-slide img, img[src*='/homeadminApi/image/']")
        total = imgs.count()
        logger.info("首页 banner 数量: %d，逐个尝试找到学习入口", total)
        for i in range(total):
            try:
                img = imgs.nth(i)
                if not img.is_visible():
                    continue
                # 用 JS 点击（绕过轮播遮挡）
                img.evaluate("e => e.click()")
                time.sleep(1.5)
                # 检查是否出现 ttcdw 标签
                for pg in page.context.pages:
                    if not pg.is_closed() and "ttcdw.cn" in pg.url:
                        logger.info("banner[%d] 成功跳转到 ttcdw", i)
                        # 关闭点错开出的无关标签（保留 home 和 ttcdw）
                        self._cleanup_stray_tabs(page)
                        return True
            except Exception:
                continue
        return False

    def _dedupe_tabs(self, keep: Page) -> None:
        """关闭重复的 myClassroom/ttcdw 标签，只保留 keep。

        导航过程中 banner、立即学习、兜底 goto 可能各开一个标签，
        导致多个课程列表页。这里统一清理。
        """
        closed = 0
        for pg in list(keep.context.pages):
            try:
                if pg.is_closed() or pg == keep:
                    continue
                url = pg.url
                # 关闭重复的学习相关标签（保留首页可留着无妨，但 ttcdw 重复的要关）
                if "ttcdw.cn" in url:
                    pg.close()
                    closed += 1
            except Exception:
                continue
        if closed:
            logger.info("已关闭 %d 个重复的 ttcdw 标签", closed)

    def _cleanup_stray_tabs(self, page: Page) -> None:
        """关闭既非 home 也非 ttcdw 的无关标签（点错 banner 开出的）。"""
        for pg in list(page.context.pages):
            try:
                if pg.is_closed():
                    continue
                url = pg.url
                if "jx.smartedu.cn" in url or "ttcdw.cn" in url:
                    continue
                if "about:blank" in url:
                    continue
                pg.close()
            except Exception:
                pass

    def _click_learn_now(self, page: Page) -> bool:
        """点击 ttcdw 落地页的【立即学习】（JS 点击更可靠）。"""
        for frame in iter_frames(page):
            try:
                btn = frame.locator("a.nav-learn-btn")
                if btn.count() == 0:
                    btn = frame.get_by_text("立即学习", exact=True)
                for i in range(btn.count()):
                    b = btn.nth(i)
                    if b.is_visible():
                        b.evaluate("e => e.click()")
                        logger.info("已点击【立即学习】")
                        time.sleep(2)
                        return True
            except Exception:
                continue
        return False

    def _click(self, page: Page, locator) -> None:
        if self.humanizer:
            self.humanizer.human_click(page, locator)
        else:
            locator.click(timeout=8000)
