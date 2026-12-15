"""验证：播完后不主动切，等页面自动跳；第二个播完后正确结束课程。"""
import time

from playwright.sync_api import sync_playwright

from auto_study.checkin import CheckinHandler
from auto_study.config import Config
from auto_study.video import VideoLearner

cfg = Config.load("config.yaml")
cfg.browser.headless = True
cfg.poll_interval = 1

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    page = b.new_page()
    import sys
    url = "file:///E:/agents/workbuddy/daka/tests/mock_auto_advance.html"
    params = []
    if "--noadv" in sys.argv:
        params.append("noadv=1")
        print("模式：页面不自动跳（验证兜底点击）")
    start = None
    for a in sys.argv:
        if a.startswith("--start="):
            start = a.split("=", 1)[1]
            params.append(f"start={start}")
            print(f"模式：从 {start}% 断点续播（验证不会在98%提前切）")
    if params:
        url += "?" + "&".join(params)
    page.goto(url)

    learner = VideoLearner(cfg, CheckinHandler(cfg), humanizer=None)
    # 测试用：把自动跳转等待从 40s 缩到 5s，避免测试过长（第2段没有下一个会走兜底）
    _orig = learner._wait_auto_advance

    def short_wait(pg, key, timeout=40):
        return _orig(pg, key, timeout=5)

    learner._wait_auto_advance = short_wait

    print("=== 开始：第1段播完应等页面自动跳，第2段播完应结束课程 ===")
    ok = learner.learn_all_in_course(page, course_name="模拟课程")
    print("课程返回:", ok)
    print("页面日志:", page.evaluate("() => window.__log"))
    print("最终列表:", page.evaluate(
        "() => Array.from(document.querySelectorAll('.videorevision-catalogue-single'))"
        ".map(e => e.innerText.replace(/\\n/g,' '))"))
    b.close()
print("=== 测试完成 ===")
