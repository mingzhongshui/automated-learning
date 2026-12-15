"""验证：课程去重标识、列表就绪等待、全 100% 课程不空播。"""
import time

from playwright.sync_api import sync_playwright

from auto_study.checkin import CheckinHandler
from auto_study.config import Config
from auto_study.course import CourseRunner
from auto_study.video import VideoLearner

cfg = Config.load("config.yaml")
cfg.browser.headless = True
cfg.poll_interval = 1

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)

    # --- 1) 课程列表解析 + 去重标识 + 就绪判断 ---
    page = b.new_page()
    page.goto("file:///E:/agents/workbuddy/daka/tests/mock_course_list.html")
    runner = CourseRunner(cfg, None, None, None, None)

    cards = runner._course_rows(page)
    print("课程行数:", len(cards), "(应 3)")
    for c in cards:
        name = runner._course_name(c, "")
        print(f"  名称={name[:30]:30} 完成={runner._is_done(c)}")
    print("列表就绪判断:", runner._wait_course_list_ready(page, timeout=5), "(应 True)")

    # --- 2) 列表延迟渲染：应等待而不是立刻返回 ---
    page2 = b.new_page()
    t0 = time.time()
    page2.goto("file:///E:/agents/workbuddy/daka/tests/mock_course_list.html?delay=3000")
    ok = runner._wait_course_list_ready(page2, timeout=10)
    cost = time.time() - t0
    print(f"延迟渲染等待: {ok} 耗时 {cost:.1f}s (应 True 且 >3s)")

    # --- 3) 全部 100% 的课程：应立即返回，不监控播放 ---
    page3 = b.new_page()
    page3.goto("file:///E:/agents/workbuddy/daka/tests/mock_all_done.html")
    learner = VideoLearner(cfg, CheckinHandler(cfg), humanizer=None)
    t0 = time.time()
    print("=== 全 100% 课程应立刻退出，不出现播放进度 ===")
    r = learner.learn_all_in_course(page3, course_name="已学完的课程")
    cost = time.time() - t0
    print(f"返回={r} 耗时 {cost:.1f}s (应 True 且 <5s)")

    b.close()
print("=== 测试完成 ===")
