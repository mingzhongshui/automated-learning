"""离线验证：首页 banner 锁定学习入口（探针捕获地址 → 只点目标那一张）。

mock 首页：5 个 slide（含 slick-cloned 克隆），仅一张点开 ttcdw.com.cn。
验证：
1. 只点目标图，最终只多出 1 个 ttcdw 标签（无垃圾标签）
2. 不依赖"轮播当前显示哪一张"（目标在中间且克隆重复）
route 拦截离线，不访问真实站点、不碰真实登录态。
"""
import logging
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from auto_study.config import Config
from auto_study.logger import logger
from auto_study.navigate import Navigator

ROOT = Path(__file__).resolve().parent.parent
for h in list(logger.handlers):
    if isinstance(h, logging.FileHandler):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
logger.addHandler(logging.FileHandler(str(ROOT / "tests" / "_test.log"), encoding="utf-8"))

HOME_URL = "https://www.jx.smartedu.cn/home"
HOME_HTML = (ROOT / "tests" / "mock_home_banner.html").read_text(encoding="utf-8")
TTCDW_HTML = "<!DOCTYPE html><html><head><meta charset='utf-8'></head><body>ttcdw login entry</body></html>"


def handler(route):
    u = route.request.url
    if "jx.smartedu.cn/home" in u:
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=HOME_HTML)
    elif "ttcdw" in u:
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=TTCDW_HTML)
    else:
        # basic.jx / jxeduyun 等"点错才会被打开"的地址
        route.abort()


def main():
    cfg = Config.load("config.yaml")
    cfg.browser.headless = True
    cfg.home_url = HOME_URL

    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        ctx = b.new_context()
        ctx.route("**/*", handler)
        page = ctx.new_page()
        page.goto(HOME_URL, wait_until="domcontentloaded")

        nav = Navigator(cfg)
        t0 = time.time()
        ok = nav._click_banner(page)
        print(f"_click_banner: {ok}（耗时 {time.time() - t0:.1f}s，应 True）")
        assert ok is True

        urls = [pg.url for pg in ctx.pages if not pg.is_closed()]
        print("标签列表:")
        for u in urls:
            print("   ", u[:80])
        assert len(urls) == 2, f"应只有 首页 + ttcdw 两个标签，实际 {len(urls)} 个: {urls}"
        assert any("ttcdw" in u for u in urls), urls
        assert sum(1 for u in urls if "basic.jx" in u or "jxeduyun" in u) == 0, "不应打开点错的无关标签"
        print("只点目标 banner：首页 + 1 个 ttcdw 标签，无垃圾标签 ✓")
        b.close()
    print("=== banner 锁定验证通过 ===")


if __name__ == "__main__":
    main()
