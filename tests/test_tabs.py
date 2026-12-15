"""离线验证：课程分类标签遍历（人工智能课/其他通识课/专业课），跳过研修总结。

route 拦截离线 mock，不访问真实站点、不碰真实登录态、不影响正在运行的进程。
"""
import logging
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from auto_study.config import Config
from auto_study.course import CourseRunner
from auto_study.logger import logger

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
HTML = (ROOT / "tests" / "mock_tabs.html").read_text(encoding="utf-8")


class FakeNav:
    def navigate_to_classroom(self, page):
        page.goto(ENTRY, wait_until="domcontentloaded")
        return page


class FakeLearner:
    def __init__(self):
        self.learned = []

    def learn_all_in_course(self, page, course_name=""):
        self.learned.append(course_name)
        page.evaluate("(n) => window.__markDone(n)", course_name)
        return True


def main():
    cfg = Config.load("config.yaml")
    cfg.browser.headless = True
    cfg.entry_url = ENTRY

    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        ctx = b.new_context()
        ctx.route("**/*", lambda route: route.fulfill(
            status=200, content_type="text/html; charset=utf-8", body=HTML)
            if "myClassroom" in route.request.url else route.abort())
        page = ctx.new_page()

        learner = FakeLearner()
        runner = CourseRunner(cfg, None, learner, None, FakeNav())
        runner._enter_course = lambda pg, card: True
        runner._find_learning_page = lambda pg: pg

        t0 = time.time()
        runner.run(page)
        print(f"耗时 {time.time() - t0:.1f}s")
        print("学过的课程:", learner.learned)

        expect = ["课程B-人工智能", "课程C-通识", "课程E-专业"]
        assert learner.learned == expect, f"期望 {expect} 实际 {learner.learned}"
        print("分类遍历顺序正确：人工智能课 → 其他通识课 → 专业课，研修总结已跳过 ✓")
        print("=== 分类遍历验证通过 ===")
        b.close()


if __name__ == "__main__":
    main()
