"""离线验证：视频页弹出"您已退出登录，请重新登录"的兼容处理。

场景：
1. 弹窗识别 + 点「确定」关闭
2. 视频学习主循环检测到弹窗 → 抛 SessionExpiredError
3. 课程层捕获 SessionExpiredError → 重新导航登录 → 切回原分类 → 重试这门未学完的课
route 拦截离线 mock，不访问真实站点、不碰真实登录态、不影响正在运行的进程。
"""
import logging
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from auto_study.checkin import CheckinHandler
from auto_study.config import Config
from auto_study.course import CourseRunner
from auto_study.dialogs import (
    SessionExpiredError,
    dismiss_session_expired_dialog,
    has_session_expired_dialog,
)
from auto_study.logger import logger
from auto_study.video import VideoLearner

ROOT = Path(__file__).resolve().parent.parent

for h in list(logger.handlers):
    if isinstance(h, logging.FileHandler):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
logger.addHandler(logging.FileHandler(str(ROOT / "tests" / "_test.log"), encoding="utf-8"))

ENTRY = "https://www.ttcdw.cn/p/uc/myClassroom/test?orgId=1"
TABS_HTML = (ROOT / "tests" / "mock_tabs.html").read_text(encoding="utf-8")

DIALOG_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<div id="dlg" style="border:1px solid #ccc;padding:16px;width:300px;">
  <div>提示</div>
  <div>您已退出登录，请重新登录。</div>
  <button id="ok" type="button" onclick="document.getElementById('dlg').style.display='none'">确定</button>
</div>
</body></html>"""


class FakeNav:
    def __init__(self):
        self.calls = 0

    def navigate_to_classroom(self, page):
        self.calls += 1
        page.goto(ENTRY, wait_until="domcontentloaded")
        return page


class FakeLearner:
    def __init__(self):
        self.success = []
        self.attempts = {}

    def learn_all_in_course(self, page, course_name=""):
        self.attempts[course_name] = self.attempts.get(course_name, 0) + 1
        if course_name == "课程B-人工智能" and self.attempts[course_name] == 1:
            raise SessionExpiredError("模拟：弹窗后跳转登录页，需要重新登录", need_login=True)
        self.success.append(course_name)
        page.evaluate("(n) => window.__markDone(n)", course_name)
        return True


def main():
    cfg = Config.load("config.yaml")
    cfg.browser.headless = True
    cfg.entry_url = ENTRY

    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)

        # --- 1) 弹窗识别 + 关闭 ---
        page = b.new_page()
        page.set_content(DIALOG_HTML)
        assert has_session_expired_dialog(page) is True
        assert dismiss_session_expired_dialog(page) is True
        assert has_session_expired_dialog(page) is False
        print("场景1 弹窗识别 + 点击确定关闭 ✓")
        page.close()

        # --- 2) 视频学习主循环遇到弹窗 → SessionExpiredError ---
        page = b.new_page()
        page.set_content(DIALOG_HTML)
        learner = VideoLearner(cfg, CheckinHandler(cfg), humanizer=None)
        learner._wait_list_ready = lambda pg, timeout=15: True
        learner.first_unfinished = lambda pg, skip=None: True
        try:
            learner.learn_all_in_course(page, course_name="测试课程")
            raise AssertionError("应当抛出 SessionExpiredError")
        except SessionExpiredError as e:
            print(f"场景2 视频主循环抛出 SessionExpiredError ✓ ({e})")
        page.close()

        # --- 3) 课程层恢复：重新登录 → 回原分类 → 重试刚才那门课 ---
        ctx = b.new_context()
        ctx.route("**/*", lambda route: route.fulfill(
            status=200, content_type="text/html; charset=utf-8", body=TABS_HTML)
            if "myClassroom" in route.request.url else route.abort())
        page = ctx.new_page()

        nav = FakeNav()
        fake_learner = FakeLearner()
        runner = CourseRunner(cfg, None, fake_learner, None, nav)
        runner._enter_course = lambda pg, card: True
        runner._find_learning_page = lambda pg: pg

        t0 = time.time()
        runner.run(page)

        print(f"耗时 {time.time() - t0:.1f}s")
        print("成功学完:", fake_learner.success)
        print("尝试次数:", fake_learner.attempts)
        print("导航次数:", nav.calls, "(1 次初始 + 1 次重新登录)")

        expect = ["课程B-人工智能", "课程C-通识", "课程E-专业"]
        assert fake_learner.success == expect, f"期望 {expect} 实际 {fake_learner.success}"
        assert fake_learner.attempts["课程B-人工智能"] == 2, "登录失效后应重试该课程"
        assert nav.calls == 2, f"应发生 1 次重新登录导航，实际 {nav.calls}"
        print("场景3 登录失效 → 重新登录 → 重试原课程 → 继续其他分类 ✓")
        ctx.close()

        b.close()
    print("=== 登录失效兼容测试全部通过 ===")


if __name__ == "__main__":
    main()
