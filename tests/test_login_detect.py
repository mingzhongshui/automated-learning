"""离线验证：首页登录态检测——未登录（无用户名）必须判定未登录，避免跳过登录乱跳。"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study.config import Config  # noqa: E402
from auto_study.navigate import Navigator  # noqa: E402

HOME = "https://www.jx.smartedu.cn/home"

# 未登录首页：只有"登 录"链接，没有用户名
NOT_LOGGED = """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<a href="javascript:;" class="login-link">登 录</a>
<div class="banner">首页内容</div>
</body></html>"""

# 已登录首页：有用户名元素
LOGGED = """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<a href="javascript:;" class="userinfo-link" id="ebgnav-navUserinfo"><span>冯* 教职工</span></a>
<div class="banner">首页内容</div>
</body></html>"""


def main() -> None:
    cfg = Config.load("config.yaml")
    nav = Navigator(cfg)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)

        for name, html, expect in (("未登录", NOT_LOGGED, True), ("已登录", LOGGED, False)):
            ctx = b.new_context()

            def make_handler(body: str):
                def h(route):
                    route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)
                return h

            ctx.route("**/*", make_handler(html))
            pg = ctx.new_page()
            pg.goto(HOME, wait_until="domcontentloaded")
            got = nav._home_not_logged_in(pg)
            print(f"{name}首页 → 判定未登录={got}（期望 {expect}）")
            assert got is expect, f"{name}判定错误: {got}"
            ctx.close()
        b.close()
    print("=== 登录态检测验证通过 ===")


if __name__ == "__main__":
    main()
