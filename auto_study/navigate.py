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
from .status import update_status
from .uilog import ui_log


class LoginTimeoutError(RuntimeError):
    """等待手动登录超时 / 登录窗口被关闭（上层不应重试）。"""


# 首页 banner 是 slick 轮播 + Vue 点击（无 <a href>），点击时 window.open(目标地址, '_blank')。
# ① 探针：临时把 window.open 换成"只记录不打开"，按图片去重逐张点一下 → 拿到每张的目标地址，
#    锁定跳 ttcdw 的那张并记住元素引用（不产生任何真标签/跳转）。
# ② 再恢复 window.open，只点这张（按元素引用点击，轮播怎么换位都不影响）。
_BANNER_CAPTURE_JS = r"""() => {
    const imgs = Array.from(document.querySelectorAll("img[class*='img-banner']"));
    const orig = window.open;
    const before = location.href;
    const seen = {};
    let found = null;
    try {
        for (let i = 0; i < imgs.length; i++) {
            const el = imgs[i];
            const src = el.getAttribute('src') || '';
            if (seen[src]) continue;
            seen[src] = true;
            let cap = null;
            window.open = function (url) {
                cap = url;
                return { closed: false, focus: function () {}, close: function () {} };
            };
            try { el.click(); } catch (e) {}
            window.open = orig;
            if (cap && /ttcdw\.(cn|com\.cn)/.test(String(cap))) {
                found = { idx: i, src: src, url: String(cap) };
                window.__dakaTargetBanner = el;
                break;
            }
            if (location.href !== before) break;   // 出现同页跳转 → 中止探针
        }
    } finally {
        window.open = orig;
    }
    return found;
}"""

_BANNER_CLICK_JS = r"""(src) => {
    let el = window.__dakaTargetBanner;
    if (!el || !el.isConnected) {
        el = Array.from(document.querySelectorAll("img[class*='img-banner']"))
            .find(e => (e.getAttribute('src') || '').indexOf(src) >= 0);
    }
    if (!el) return false;
    el.click();
    return true;
}"""


class Navigator:
    def __init__(self, cfg: Config, humanizer: Humanizer | None = None):
        self.cfg = cfg
        self.humanizer = humanizer

    def navigate_to_classroom(self, page: Page) -> Page:
        """走完整链路进入课程列表页，返回实际的工作 Page（banner 可能开新标签）。

        一键自愈：登录态有效直接走；无效/未登录时自动打开 SSO 登录页，
        等用户登录成功后自动保存登录态（无需按回车），然后继续走链路。
        等待登录超时会抛 LoginTimeoutError。
        """
        # 清理上次残留的 ttcdw 标签，保证每次导航从干净状态开始
        for pg in list(page.context.pages):
            try:
                if not pg.is_closed() and pg != page and "ttcdw" in pg.url:
                    pg.close()
            except Exception:
                pass

        # 1) 直接到首页验证登录态（登录态在 storage_state 里，home 会认）
        home_url = self._home_url()
        logger.info("导航到智慧教育首页（验证登录态）")
        page.goto(home_url, wait_until="domcontentloaded")
        # 等首页渲染（轮播、banner 异步加载），多给点时间
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        time.sleep(3)

        # 2) 未登录/登录态失效 → 自动进入登录流程（替代"报错 + 手动 login"）
        if self._home_not_logged_in(page):
            logger.info("未检测到有效登录态，自动进入登录流程")
            if not self.ensure_logged_in(page):
                raise LoginTimeoutError("登录未完成（超时或浏览器被关闭）")
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            time.sleep(2)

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
        work = self._wait_and_get_page(work, "ttcdw", timeout=30)
        if work is None:
            raise RuntimeError("未能跳转到 ttcdw")
        time.sleep(2)
        logger.info("已进入 ttcdw: %s", work.url[:70])

        # 5) 若在落地页，点"立即学习"进入课程列表
        #    注意：刚进入 ttcdw 时页面可能还停在 casLogin 页（落地页/按钮尚未渲染），
        #    先等落地页出现再点，否则按钮找不到（点了也白点）
        if "/myClassroom" not in (work.url or ""):
            if "/h/spec/" not in (work.url or ""):
                land = self._wait_and_get_page(work, "/h/spec/", timeout=20)
                if land is not None:
                    work = land
                    time.sleep(1)
            logger.info("点击【立即学习】进入课程列表")
            self._click_learn_now(work)

        # 6) 关键：等待课程列表真正出现（跳转有延迟，含 casLogin→落地页→center 多跳）
        tt_page = work
        found = self._wait_for_classroom(tt_page, timeout=30)

        if found is None:
            # 6b) 落地页可能刚出来：再等落地页，点一次"立即学习"再等
            landing = self._wait_and_get_page(tt_page, "/h/spec/", timeout=10)
            if landing is not None:
                logger.info("落地页已到达，再次点击【立即学习】")
                time.sleep(1)
                self._click_learn_now(landing)
                found = self._wait_for_classroom(landing, timeout=20)

        if found is None:
            # 6c) 兜底：此时已带令牌跳转过，ttcdw cookie 已就绪，直接打开课程列表页
            #     页面可能还在自身跳转（会打断 goto）→ 用重试版跳转，不直接抛错
            logger.warning("等待课程列表超时，尝试直接打开 entry_url（令牌已注入）")
            work = None
            for pg in page.context.pages:
                if not pg.is_closed() and "ttcdw" in pg.url:
                    work = pg
                    break
            if work is None:
                work = page
            self._goto_retry(work, self.cfg.entry_url, ok_fragment="myClassroom")
            time.sleep(3)
            found = self._wait_for_classroom(work, timeout=15)

        if found is None:
            raise RuntimeError("点击后立即学习，且直接打开课程列表页也失败")
        work = found
        logger.info("课程列表已就绪: %s", work.url[:80])

        # 清理重复标签：关闭其他 myClassroom/ttcdw 标签，只保留一个工作页
        self._dedupe_tabs(work)
        try:
            work.bring_to_front()
        except Exception:
            pass
        return work

    def _goto_retry(self, page: Page, url: str, attempts: int = 3, ok_fragment: str | None = None) -> bool:
        """打开 URL；若页面自身正在跳转把 goto 打断（Playwright 抛 interrupted）则等稳定后重试。

        典型场景：点击"立即学习"后页面在 casLogin→落地页之间多跳，
        此时程序兜底 goto 会被页面自身的导航打断，不能直接让整个流程失败。
        """
        for i in range(1, attempts + 1):
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                return True
            except Exception as e:
                first_line = str(e).splitlines()[0][:140] if str(e) else type(e).__name__
                logger.warning("打开页面第 %d 次被打断/失败: %s", i, first_line)
                # 页面可能自己正在跳：等它稳定一会儿；若已到目标片段也算成功
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass
                if ok_fragment:
                    try:
                        if ok_fragment in (page.url or ""):
                            return True
                    except Exception:
                        pass
                time.sleep(2)
        return False

    # ---------- 一键登录：打开登录页 → 自动检测成功 → 自动保存 ----------

    def _home_url(self) -> str:
        return getattr(self.cfg, "home_url", "") or "https://www.jx.smartedu.cn/home"

    @staticmethod
    def _is_login_url(url: str) -> bool:
        """是否停在登录页。注意 casLogin 也含 login，因此用带斜杠的 /login 判断。"""
        return "/login" in (url or "").lower()

    def _visible_login_form(self, page: Page) -> bool:
        """登录页上是否显示了可见的登录表单/按钮（= 还等着用户输账号）。"""
        try:
            for sel in ("input[type='password']", "input#account", "input[name='account']"):
                loc = page.locator(sel)
                for i in range(min(loc.count(), 20)):
                    if loc.nth(i).is_visible():
                        return True
            for name in ("登 录", "登录"):
                btn = page.get_by_role("button", name=name)
                for i in range(min(btn.count(), 20)):
                    if btn.nth(i).is_visible():
                        return True
        except Exception:
            pass
        return False

    def _wait_login_success(self, page: Page, timeout: int = 300) -> bool:
        """等待用户完成登录（替代"回终端按回车"）。

        成功判据：离开 /login 页且页面上不再有登录入口。
        例外：已登录但 SSO 停在 /login 且没有登录表单 → 停留 3 秒后视为成功。
        返回 False = 超时或窗口被关闭。
        """
        deadline = time.time() + timeout
        login_seen_at: float | None = None
        while time.time() < deadline:
            try:
                if page.is_closed():
                    logger.warning("登录窗口已被关闭")
                    return False
                url = page.url
            except Exception:
                return False

            if self._is_login_url(url):
                if login_seen_at is None:
                    login_seen_at = time.time()
                if time.time() - login_seen_at > 3 and not self._visible_login_form(page):
                    # 可能已登录但 SSO 停在 login 页（页面跳转中的瞬时空白也会没表单，
                    # 所以必须用新标签去首页确认，避免误判）
                    if self._check_logged_in_via_new_tab(page):
                        logger.info("检测到已登录（SSO 停在登录页，首页确认为登录态）")
                        return True
                    login_seen_at = time.time()  # 没确认到，重置计时继续等
                try:
                    page.wait_for_timeout(500)  # 派发事件，登录跳转后 URL 才及时可见
                except Exception:
                    time.sleep(0.5)
                continue

            login_seen_at = None
            # 已离开登录页：确认不是"未登录状态的首页"
            if not self._home_not_logged_in(page):
                logger.info("检测到登录成功: %s", url[:70])
                return True
            try:
                page.wait_for_timeout(500)
            except Exception:
                time.sleep(0.5)
        return False

    def _check_logged_in_via_new_tab(self, page: Page) -> bool:
        """开一个临时标签访问首页，确认当前是否已登录（不打扰正在登录的页面）。"""
        try:
            check = page.context.new_page()
        except Exception:
            return False
        try:
            check.goto(self._home_url(), wait_until="domcontentloaded")
            time.sleep(1)
            return not self._home_not_logged_in(check)
        except Exception:
            return False
        finally:
            try:
                check.close()
            except Exception:
                pass

    def ensure_logged_in(self, page: Page, timeout: int | None = None) -> bool:
        """打开 SSO 登录页并等待登录；成功后自动保存登录态并回到首页。

        无需按回车：检测到登录成功立即保存 storage_state。
        返回 True = 已登录并已保存；False = 超时或窗口被关闭。
        """
        timeout = int(timeout or getattr(self.cfg, "login_timeout_sec", 300) or 300)
        login_url = self.cfg.login_url or self.cfg.entry_url
        logger.info("打开 SSO 登录页：请在浏览器中完成登录（账号密码 / 短信验证码）")
        logger.info("检测到登录成功会自动保存并继续，无需回到终端按回车（最长等待 %d 秒）", timeout)
        msg = f"请在弹出的浏览器中登录账号（最多等待 {timeout // 60} 分钟），登录成功后自动继续"
        ui_log(msg)
        update_status(state="waiting_login", message=msg, login_deadline=time.time() + timeout)
        page.goto(login_url, wait_until="domcontentloaded")
        if not self._wait_login_success(page, timeout=timeout):
            logger.warning("等待登录未完成（超时或被取消）")
            ui_log("未检测到登录，已停止并关闭浏览器；请重新打开工具并登录")
            update_status(state="error", message="等待登录超时，浏览器已关闭；请重新启动并登录")
            return False

        # 自动保存登录态（storage_state：cookies + localStorage）
        try:
            path = self.cfg.state_path
            path.parent.mkdir(parents=True, exist_ok=True)
            page.context.storage_state(path=str(path))
            logger.info("登录成功，已自动保存登录态: %s", path)
            update_status(state="checking", message="登录成功，正在进入学习平台…", login_deadline=0)
        except Exception as e:
            logger.warning("保存登录态失败: %s", e)

        # 登录之后跳转到首页
        try:
            page.goto(self._home_url(), wait_until="domcontentloaded")
            time.sleep(2)
        except Exception:
            pass
        return True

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
            try:
                page.wait_for_timeout(1000)  # 必须用 API 等待派发事件：time.sleep 不派发 → URL 变化看不见
            except Exception:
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
            try:
                page.wait_for_timeout(500)  # 派发事件，让 URL 变化及时可见（time.sleep 不派发）
            except Exception:
                time.sleep(0.5)
        return None

    def _home_not_logged_in(self, page: Page) -> bool:
        """判断智慧教育首页是否【未登录】。

        关键：不能只找"登录"按钮——首页未登录态的按钮可能是 <a> 而非 <button>，
        过去因此误判"已登录"，跳过登录直接点 banner，最后卡在 ttcdw 登录页。
        现在采用【正向识别已登录】：可见的用户名元素（如"冯* 教职工"）才算已登录；
        找不到就保守判定未登录（宁可多登录，不要带着失效会话乱跳）。
        """
        for pg in page.context.pages:
            try:
                if pg.is_closed() or "jx.smartedu.cn" not in pg.url:
                    continue
                # ① 正向：可见的用户名 = 已登录（不限定 id/class，兼容站点改版）
                user = pg.locator("#ebgnav-navUserinfo, a.userinfo-link, [id*='navUserinfo'], .userinfo-link")
                found_user = False
                for i in range(min(user.count(), 5)):
                    u = user.nth(i)
                    try:
                        if u.is_visible() and (u.inner_text() or "").strip():
                            found_user = True
                            break
                    except Exception:
                        continue
                if not found_user:
                    # 退化：页面可见文本里出现"教职工 / 学生 / 用户*"等身份标志
                    try:
                        txt = pg.locator("body").inner_text(timeout=2000) or ""
                        if any(k in txt for k in ("教职工", "学生", "教师", "用户名")):
                            found_user = True
                    except Exception:
                        pass
                if found_user:
                    logger.debug("首页检测到用户名，判定已登录")
                    return False
                # ② 反向：可见的"登录"按钮/链接 = 未登录
                for name in ("登 录", "登录", "登陆"):
                    for sel in (f"button:has-text('{name}')", f"a:has-text('{name}')", f"text={name}"):
                        loc = pg.locator(sel)
                        for i in range(min(loc.count(), 5)):
                            try:
                                if loc.nth(i).is_visible():
                                    logger.warning("首页检测到可见登录入口，判定登录态失效")
                                    return True
                            except Exception:
                                continue
            except Exception:
                continue
        # ③ 找不到用户名 → 保守判定未登录
        logger.warning("首页未检测到用户名标志，判定为未登录（触发登录流程）")
        return True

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
        logger.info("首页 banner 数量: %d，识别学习入口 banner", total)

        # 1) 探针：临时把 window.open 换成"只记录不打开"，逐张点一下拿到各自目标地址，
        #    锁定跳到 ttcdw 的那张（轮播正在动也不怕：点的是元素引用，不是位置）
        target = None
        try:
            target = page.evaluate(_BANNER_CAPTURE_JS)
        except Exception as e:
            logger.warning("banner 地址探针异常: %s", str(e).splitlines()[0][:120])

        if target:
            logger.info(
                "锁定学习入口 banner: %s → %s",
                (target.get("src") or "").split("/")[-1],
                (target.get("url") or "")[:70],
            )
            # 2) 真正点击那一张（元素引用，不受轮播换位影响）
            clicked = False
            try:
                clicked = page.evaluate(_BANNER_CLICK_JS, target.get("src") or "")
            except Exception:
                clicked = False
            if clicked:
                if self._wait_ttcdw_tab(page, timeout=8):
                    logger.info("banner 点击成功跳转到 ttcdw")
                    self._cleanup_stray_tabs(page)
                    return True
                logger.warning("点击锁定 banner 后未出现 ttcdw 标签，尝试用捕获地址直接打开")
                url = target.get("url") or ""
                if url:
                    try:
                        np = page.context.new_page()
                        np.goto(url, wait_until="domcontentloaded", timeout=20000)
                        if self._wait_ttcdw_tab(page, timeout=3):
                            logger.info("已用捕获地址打开登录入口: %s", url[:70])
                            self._cleanup_stray_tabs(page)
                            return True
                    except Exception as e:
                        logger.warning("用捕获地址打开失败: %s", str(e).splitlines()[0][:120])

        # 3) 兜底（探针不适用，如 banner 用同页跳转）：探针点击后可能已到 ttcdw
        if self._wait_ttcdw_tab(page, timeout=3):
            logger.info("banner 点击后已在 ttcdw 页面")
            self._cleanup_stray_tabs(page)
            return True

        # 4) 最后兜底：逐个点（保持旧行为）
        for i in range(total):
            try:
                img = imgs.nth(i)
                if not img.is_visible():
                    continue
                img.evaluate("e => e.click()")
                if self._wait_ttcdw_tab(page, timeout=5):
                    logger.info("banner[%d] 成功跳转到 ttcdw", i)
                    self._cleanup_stray_tabs(page)
                    return True
            except Exception:
                continue
        return False

    def _wait_ttcdw_tab(self, page: Page, timeout: int = 8) -> bool:
        """等待任意标签跳到 ttcdw（同时兼容 ttcdw.cn 与 ttcdw.com.cn）。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            for pg in page.context.pages:
                try:
                    if not pg.is_closed() and "ttcdw" in (pg.url or ""):
                        return True
                except Exception:
                    continue
            try:
                page.wait_for_timeout(300)  # 派发事件
            except Exception:
                time.sleep(0.3)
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
                if "ttcdw" in url:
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
                if "jx.smartedu.cn" in url or "ttcdw" in url:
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
