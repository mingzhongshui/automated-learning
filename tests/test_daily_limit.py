"""验证：每日学习时长上限弹窗检测 + 抛异常停止（Playwright 真实 DOM）。"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study.dialogs import DailyLimitError, has_daily_limit_dialog  # noqa: E402
from auto_study.video import VideoLearner  # noqa: E402

# 用户提供的真实弹窗 HTML（多段 h4 文本 + layui 按钮）
DIALOG_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<div class="layui-layer layui-layer-page" id="layui-layer1" type="page" style="z-index:19891015;">
  <div class="layui-layer-content">
    <div id="modal" class="layui-layer-wrap">
      <div class="tipMsg">
        <h4 class="title">该项目课程学习时长每日最多6小</h4>
        <h4 class="title">时，您今日已累计学习6小时，休</h4>
        <h4 class="title">息一下明天继续！</h4>
      </div>
    </div>
  </div>
  <div class="layui-layer-btn"><a class="layui-layer-btn0">关闭页面</a></div>
</div>
</body></html>"""

NORMAL_HTML = """<!DOCTYPE html><html><body>
<div class="layui-layer"><div class="layui-layer-content">视频播放中</div></div>
</body></html>"""


def main() -> None:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        ctx = b.new_context()

        def make_page(html: str):
            ctx2 = b.new_context()
            def h(route):
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
            ctx2.route("**/*", h)
            return ctx2, ctx2.new_page()

        c1, pg1 = make_page(DIALOG_HTML)
        pg1.goto("https://example.com/course", wait_until="domcontentloaded")
        got = has_daily_limit_dialog(pg1)
        print("时长上限弹窗 → 检测 =", got)
        assert got is True
        c1.close()

        c2, pg2 = make_page(NORMAL_HTML)
        pg2.goto("https://example.com/course", wait_until="domcontentloaded")
        got2 = has_daily_limit_dialog(pg2)
        print("普通弹窗 → 检测 =", got2)
        assert got2 is False
        c2.close()

        # VideoLearner._check_daily_limit 命中应抛 DailyLimitError
        from auto_study.checkin import CheckinHandler
        from auto_study.config import Config
        from auto_study.humanize import Humanizer
        cfg = Config.load("config.yaml")
        learner = VideoLearner(cfg, CheckinHandler(cfg, Humanizer(cfg)), Humanizer(cfg))
        c3, pg3 = make_page(DIALOG_HTML)
        pg3.goto("https://example.com/course", wait_until="domcontentloaded")
        try:
            learner._check_daily_limit(pg3)
            raise AssertionError("应抛 DailyLimitError")
        except DailyLimitError:
            print("_check_daily_limit 抛异常 ✓")
        c3.close()
        b.close()
    print("=== 每日时长上限检测验证通过 ===")


if __name__ == "__main__":
    main()
