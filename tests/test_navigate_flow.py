"""离线全链路验证 navigate_to_classroom 必须返回可用 Page（不能返回 None）。

route 拦截模拟：智慧教育首页（含 banner）→ banner 新标签 → ttcdw casLogin
→ 自动跳落地页 /h/spec/jxjszhpt/ → 点「立即学习」→ myClassroom 课程列表。
不访问真实站点、不碰真实登录态。
"""
import logging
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
CAS_URL = "https://www.ttcdw.cn/p/uc/thirdLogin/casLogin?redirectType=gateway&account=tok"
LANDING_URL = "https://www.ttcdw.cn/h/spec/jxjszhpt/"
CLASSROOM_URL = "https://www.ttcdw.cn/p/uc/myClassroom/1135035564787998720/center/1135036092828549120?orgId=1"

GIF = "data:image/gif;base64,R0lGODlhAQABAIAAAP///wAAACH5BAEAAAAALAAAAAABAAEAAAICRAEAOw=="

HOME_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<div>冯* 教职工</div>
<a href="{CAS_URL}" target="_self" style="display:block;width:120px;height:60px;">
  <img class="img-banner" src="{GIF}" style="width:120px;height:60px;display:block;">
</a>
</body></html>"""

CAS_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<script>location.replace('{LANDING_URL}');</script>
</body></html>"""

LANDING_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<a class="nav-learn-btn" href="#" onclick="location.href='{CLASSROOM_URL}'; return false;">立即学习</a>
</body></html>"""

CLASSROOM_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<table><tbody>
<tr class="el-table__row">
  <td><span class="course-name">课程A</span></td><td>00:10:00</td><td>0%</td>
  <td><a class="btn study-btn">学习</a></td>
</tr>
</tbody></table>
</body></html>"""


def handler(route):
    u = route.request.url
    if "jx.smartedu.cn/home" in u:
        body = HOME_HTML
    elif "casLogin" in u:
        body = CAS_HTML
    elif "/h/spec/" in u:
        body = LANDING_HTML
    elif "myClassroom" in u:
        body = CLASSROOM_HTML
    else:
        route.abort()
        return
    route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)


def main():
    cfg = Config.load("config.yaml")
    cfg.browser.headless = True
    cfg.home_url = HOME_URL
    cfg.entry_url = CLASSROOM_URL
    cfg.login_url = "https://auth.jx.smartedu.cn:8880/login?auth_type=sso&redirect=x"

    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        ctx = b.new_context()
        ctx.route("**/*", handler)
        page = ctx.new_page()

        nav = Navigator(cfg)
        work = nav.navigate_to_classroom(page)

        assert work is not None, "navigate_to_classroom 返回了 None（return work 丢失）"
        print("navigate_to_classroom 返回 Page:", work.url[:80])
        assert "myClassroom" in work.url, work.url
        assert work.locator("a.btn.study-btn").count() >= 1
        print("返回页为课程列表（含学习按钮）✓")
        b.close()
    print("=== navigate 全链路验证通过 ===")


if __name__ == "__main__":
    main()
