"""离线验证：登录失效弹窗 → 点确定自动刷新 → 切到未 100% 片段；刷新空白 → 课程页刷新重试。

场景：
1. 点确定 → 页面刷新回来（弹窗消失，默认选第 1 个 100%）→ 自动切到第 2 个（50%）片段
2. 点确定后页面空白（无视频列表）→ 返回 fail（交课程层处理）
3. 回课程页刷新：前两次空白 → 第 3 次正常（3 次内成功）；全空白 → 3 次后返回 None（退出）
route 拦截离线，不访问真实站点、不碰真实登录态。
"""
import logging
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from auto_study.checkin import CheckinHandler
from auto_study.config import Config
from auto_study.course import CourseRunner
from auto_study.dialogs import has_session_expired_dialog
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

MOCK_URL = "https://www.ttcdw.cn/p/course/videorevision/v_test"
REFRESH_HTML = (ROOT / "tests" / "mock_dialog_refresh.html").read_text(encoding="utf-8")

BLANK_DIALOG_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<div class="layui-layer layui-layer-dialog" id="dlg">
  <div class="layui-layer-title">提示</div>
  <div class="layui-layer-content">您已退出登录，请重新登录。</div>
  <div class="layui-layer-btn"><a class="layui-layer-btn0" href="javascript:;">确定</a></div>
</div>
<script>
  document.querySelector('a.layui-layer-btn0').addEventListener('click', function () {
    document.body.innerHTML = '<div class="blank"></div>';  // 模拟刷新后空白/异常
  });
</script>
</body></html>"""

CLASSROOM_OK = """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<table><tbody>
<tr class="el-table__row"><td><span class="course-name">课程X</span></td><td>00:10:00</td><td>50%</td>
<td><a class="btn study-btn">学习</a></td></tr>
</tbody></table>
</body></html>"""

BLANK = "<!DOCTYPE html><html><head><meta charset='utf-8'></head><body></body></html>"


def main():
    cfg = Config.load("config.yaml")
    cfg.browser.headless = True
    cfg.entry_url = "https://www.ttcdw.cn/p/uc/myClassroom/test?orgId=1"
    learner = VideoLearner(cfg, CheckinHandler(cfg), humanizer=None)

    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)

        # --- 场景 1：确定 → 刷新 → 自动切未完成片段 ---
        ctx = b.new_context()
        ctx.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8",
                                              body=REFRESH_HTML) if "videorevision" in r.request.url else r.abort())
        page = ctx.new_page()
        page.goto(MOCK_URL, wait_until="domcontentloaded")
        assert has_session_expired_dialog(page) is True
        assert learner._current_item_idx(page) == 0
        res = learner._recover_after_session_dialog(page, timeout=8)
        cur = learner._current_item_idx(page)
        print(f"场景1 弹窗刷新: res={res} 当前片段idx={cur}（应 ok / 1）")
        assert res == "ok", res
        assert has_session_expired_dialog(page) is False
        assert cur == 1, f"应切到未 100% 的第 2 个片段，实际 {cur}"
        ctx.close()

        # --- 场景 2：确定后页面空白 → fail ---
        ctx = b.new_context()
        ctx.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8",
                                              body=BLANK_DIALOG_HTML) if "videorevision" in r.request.url else r.abort())
        page = ctx.new_page()
        page.goto(MOCK_URL, wait_until="domcontentloaded")
        t0 = time.time()
        res2 = learner._recover_after_session_dialog(page, timeout=1.2, reload_wait=0.4)
        print(f"场景2 刷新后空白: res={res2}（应 fail，耗时 {time.time() - t0:.1f}s）")
        assert res2 == "fail", res2
        ctx.close()

        # --- 场景 3：课程页刷新 3 次内恢复 ---
        attempts = {"n": 0}

        def handler(r):
            if "myClassroom" not in r.request.url:
                r.abort()
                return
            attempts["n"] += 1
            body = BLANK if attempts["n"] < 3 else CLASSROOM_OK
            r.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

        ctx = b.new_context()
        ctx.route("**/*", handler)
        page = ctx.new_page()
        runner = CourseRunner(cfg, None, None, None, None)
        t0 = time.time()
        got = runner._recover_course_page(page, attempts=3, ready_timeout=0.8, retry_gap=0.05)
        print(f"场景3 课程页第3次恢复: ok={got is not None} 请求次数={attempts['n']} 耗时 {time.time() - t0:.1f}s")
        assert got is not None and attempts["n"] == 3
        ctx.close()

        # --- 场景 4：课程页连续 3 次空白 → 返回 None（退出） ---
        attempts2 = {"n": 0}

        def handler2(r):
            if "myClassroom" not in r.request.url:
                r.abort()
                return
            attempts2["n"] += 1
            r.fulfill(status=200, content_type="text/html; charset=utf-8", body=BLANK)

        ctx = b.new_context()
        ctx.route("**/*", handler2)
        page = ctx.new_page()
        got2 = runner._recover_course_page(page, attempts=3, ready_timeout=0.5, retry_gap=0.05)
        print(f"场景4 连续3次空白: ok={got2 is not None} 请求次数={attempts2['n']}（应 None / 3）")
        assert got2 is None and attempts2["n"] == 3
        ctx.close()
        b.close()

    log_text = (ROOT / "tests" / "_test.log").read_text(encoding="utf-8")
    assert "退出程序" in log_text and "连续 3 次刷新课程页仍空白/异常" in log_text
    print("日志包含退出原因 ✓")
    print("=== 弹窗刷新/空白重试验证通过 ===")


if __name__ == "__main__":
    main()
