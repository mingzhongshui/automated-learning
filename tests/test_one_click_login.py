"""离线验证：一键自动登录（route 拦截所有请求，不访问真实站点，不动真实登录态）。

覆盖：
1. 判据：/login 才是登录页（casLogin 不算）
2. 已登录首页（无登录按钮）→ 不触发登录
3. 未登录 → 打开登录页 → 登录成功自动保存 → 回首页
4. 登录页有表单但不登录 → 超时返回 False
5. SSO 停 login 页但无表单（已登录）→ 3 秒后判成功
6. CLI：无参默认 run；--version
"""
import json
import logging
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from auto_study.config import Config
from auto_study.logger import logger
from auto_study.navigate import Navigator

ROOT = Path(__file__).resolve().parent.parent

# 日志改写到测试文件，避免污染用户正在使用的 logs/study.log
for h in list(logger.handlers):
    if isinstance(h, logging.FileHandler):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
logger.addHandler(logging.FileHandler(str(ROOT / "tests" / "_test.log"), encoding="utf-8"))

TMP_STATE = ROOT / "tests" / "_tmp_state.json"
HOME_URL = "https://www.jx.smartedu.cn/home"
LOGIN_URL = "https://auth.jx.smartedu.cn:8880/login?auth_type=sso&redirect=https%3A%2F%2Fwww.jx.smartedu.cn%2Fhome"

HOME_UNLOGGED = "<!DOCTYPE html><html><head><meta charset='utf-8'></head><body><button type='button'>登 录</button></body></html>"
HOME_LOGGED = "<!DOCTYPE html><html><head><meta charset='utf-8'></head><body><div>冯* 教职工</div></body></html>"
LOGIN_NO_FORM = "<!DOCTYPE html><html><head><meta charset='utf-8'></head><body><div>loading...</div></body></html>"


def login_form(redirect_ms: int) -> str:
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'></head><body>"
        "<input id='account' type='text'/>"
        "<input type='password'/>"
        "<button type='button'>登 录</button>"
        f"<script>setTimeout(function(){{ location.href = '{HOME_URL}'; }}, {redirect_ms});</script>"
        "</body></html>"
    )


def main() -> None:
    cfg = Config.load("config.yaml")
    cfg.browser.headless = True
    cfg.state_file = "tests/_tmp_state.json"  # 临时登录态，绝不覆盖真实 state
    cfg.login_timeout_sec = 20
    cfg.home_url = HOME_URL
    if TMP_STATE.exists():
        TMP_STATE.unlink()

    nav = Navigator(cfg)

    assert nav._is_login_url(LOGIN_URL)
    assert not nav._is_login_url("https://www.ttcdw.cn/p/uc/thirdLogin/casLogin?account=x")
    assert not nav._is_login_url(HOME_URL)
    print("判据: /login 才判登录页，casLogin 不算 ✓")

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)

        # 场景 1：已登录首页（无登录按钮）
        ctx = browser.new_context()
        ctx.route("**/*", lambda route: route.fulfill(
            status=200, content_type="text/html; charset=utf-8", body=HOME_LOGGED))
        page = ctx.new_page()
        page.goto(HOME_URL)
        assert nav._home_not_logged_in(page) is False
        print("场景1 已登录首页 → 不触发登录 ✓")
        ctx.close()

        # 场景 2：未登录 → 自动打开登录页 → 登录成功 → 自动保存 → 回首页
        state = {"logged": False}

        def handler(route):
            url = route.request.url
            if "/login" in url.lower():
                state["logged"] = True  # 模拟用户在这页完成登录
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=login_form(1200))
            elif "jx.smartedu.cn" in url:
                body = HOME_LOGGED if state["logged"] else HOME_UNLOGGED
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)
            else:
                route.abort()

        ctx = browser.new_context()
        ctx.route("**/*", handler)
        page = ctx.new_page()
        page.goto(HOME_URL)
        assert nav._home_not_logged_in(page) is True
        t0 = time.time()
        ok = nav.ensure_logged_in(page, timeout=15)
        print(f"场景2 未登录→登录→自动保存: {ok}（耗时 {time.time() - t0:.1f}s，应 True）")
        assert ok
        assert TMP_STATE.exists() and TMP_STATE.stat().st_size > 0, "登录态未保存"
        saved = json.loads(TMP_STATE.read_text(encoding="utf-8"))
        assert "cookies" in saved and "origins" in saved
        assert page.url == HOME_URL, page.url
        print("  已自动保存登录态，并回到首页 ✓")
        TMP_STATE.unlink(missing_ok=True)
        ctx.close()

        # 场景 3：登录页有表单但一直不登录 → 超时
        ctx = browser.new_context()
        ctx.route("**/*", lambda route: route.fulfill(
            status=200, content_type="text/html; charset=utf-8", body=login_form(999999))
            if "/login" in route.request.url.lower() else route.abort())
        page = ctx.new_page()
        t0 = time.time()
        ok3 = nav.ensure_logged_in(page, timeout=3)
        print(f"场景3 登录超时: {ok3}（耗时 {time.time() - t0:.1f}s，应 False）")
        assert ok3 is False
        ctx.close()

        # 场景 4：SSO 停在 login 页但无登录表单（已登录）→ 开临时标签确认首页已登录 → 判成功
        def handler4(route):
            url = route.request.url
            if "/login" in url.lower():
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=LOGIN_NO_FORM)
            elif "jx.smartedu.cn" in url:
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=HOME_LOGGED)
            else:
                route.abort()

        ctx = browser.new_context()
        ctx.route("**/*", handler4)
        page = ctx.new_page()
        t0 = time.time()
        ok4 = nav.ensure_logged_in(page, timeout=15)
        print(f"场景4 SSO停login无表单: {ok4}（耗时 {time.time() - t0:.1f}s，应 True）")
        assert ok4 is True
        ctx.close()

        # 场景 6：登录页空白/加载中（无表单）+ 首页未登录 → 不能误判成功（应等到超时）
        def handler6(route):
            url = route.request.url
            if "/login" in url.lower():
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=LOGIN_NO_FORM)
            elif "jx.smartedu.cn" in url:
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=HOME_UNLOGGED)
            else:
                route.abort()

        ctx = browser.new_context()
        ctx.route("**/*", handler6)
        page = ctx.new_page()
        t0 = time.time()
        ok6 = nav.ensure_logged_in(page, timeout=6)
        print(f"场景6 登录页空白(无表单)但首页未登录: {ok6}（耗时 {time.time() - t0:.1f}s，应 False 不误判）")
        assert ok6 is False
        ctx.close()

        browser.close()

    # 场景 5：命令行
    r = subprocess.run([sys.executable, "main.py", "--version"], cwd=ROOT, capture_output=True, text=True)
    print("场景5 --version:", r.stdout.strip())
    assert r.returncode == 0 and "daka 0.2.0" in r.stdout
    from main import build_parser
    assert build_parser().parse_args([]).command == "run"
    assert build_parser().parse_args(["login"]).command == "login"
    print("  无参数默认命令 = run ✓")

    print("=== 全部通过 ===")


if __name__ == "__main__":
    main()
