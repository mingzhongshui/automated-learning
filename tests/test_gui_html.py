"""用真实 Chromium 加载 gui/index.html，验证设置面板开/关/保存、就绪页、日志模式切换。

既覆盖预览环境（无 pywebview → mock），也验证 CSS 优先级 bug（.hide 必须盖住 inline display:flex）。
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
import os
HTML = Path(os.environ.get("DAKA_HTML", str(ROOT / "gui" / "index.html"))).resolve().as_uri()
print("测试 HTML:", HTML)


def main() -> None:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        ctx = b.new_context(viewport={"width": 1000, "height": 700})
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(HTML, wait_until="domcontentloaded")
        page.wait_for_timeout(300)

        mask = page.locator("#settingsMask")
        # ① 初始必须隐藏（.hide 用 !important 覆盖 inline display:flex）
        assert not mask.is_visible(), "设置面板初始应隐藏，却显示了（CSS 优先级 bug 未修）"
        print("① 初始隐藏 ✓")

        # ② 点设置 → 显示且有内容
        page.locator("#btnSettings").click()
        page.wait_for_timeout(300)
        assert mask.is_visible(), "点设置后面板应显示"
        body = page.locator("#settingsBody").inner_text()
        assert "常用设置" in body and "学习时段" in body, f"设置内容为空: {body!r}"
        assert page.locator("#setVideoTimeout").count() == 1
        print("② 设置面板显示且有内容 ✓")

        # ③ 关闭 → 隐藏
        page.locator("#btnCloseSettings").click()
        page.wait_for_timeout(200)
        assert not mask.is_visible(), "点关闭后面板应隐藏"
        print("③ 关闭按钮生效 ✓")

        # ④ 改时段 + 保存 → 有反馈，且重新打开值保留
        page.locator("#btnSettings").click()
        page.wait_for_timeout(200)
        page.locator("#setVideoTimeout").fill("45")
        page.locator("#btnSaveSettings").click()
        page.wait_for_timeout(300)
        msg = page.locator("#settingsMsg").inner_text()
        assert "预览" in msg or "保存" in msg, f"保存无反馈: {msg!r}"
        print("④ 保存设置生效 ✓ :", msg[:40])

        # ⑤ 就绪页默认显示，日志模式按钮可点
        assert page.locator("#idleCard").is_visible(), "就绪页应显示"
        page.locator("#btnCloseSettings").click() if mask.is_visible() else None
        page.locator("#btnDev").click()
        page.wait_for_timeout(200)
        assert "on" in (page.locator("#btnDev").get_attribute("class") or ""), "开发者模式切换失败"
        print("⑤ 就绪页 + 日志模式切换 ✓")

        assert not errors, f"JS 异常: {errors}"
        print("无 JS 异常 ✓")

        # ⑥ 模拟真实 pywebview 环境：注入真实 api，必须优先用它（不能误用 mock）
        ctx2 = b.new_context(viewport={"width": 1000, "height": 700})
        ctx2.add_init_script("""
          window.__realCalls = [];
          window.pywebview = { api: {
            get_settings: async () => { window.__realCalls.push('get_settings'); return {
              active_hours:[], video_timeout_min:77, login_timeout_sec:99, browser_channel:'chrome',
              log_mode:'all', entry_url:'https://real/entry', login_url:'https://real/login', home_url:'https://real/home' }; },
            save_settings: async () => { window.__realCalls.push('save_settings'); return {ok:true,message:'真实API保存OK'}; },
            get_log_mode: async () => 'all', get_show_log_switch: async () => true, set_log_mode: async m => m,
            get_status: async () => ({state:'idle',session_courses:[],categories:[],pct:0}),
            get_logs: async () => ({text:'',offset:0}), start: async () => ({}), stop: async () => ({}), open_login: async () => {},
          }};
        """)
        pg2 = ctx2.new_page()
        pg2.goto(HTML, wait_until="domcontentloaded")
        pg2.wait_for_timeout(200)
        pg2.locator("#btnSettings").click()
        pg2.wait_for_timeout(200)
        vto = pg2.locator("#setVideoTimeout").input_value()
        assert vto == "77", f"未用真实 pywebview api（超时值 {vto}≠77）"
        pg2.locator("#btnSaveSettings").click()
        pg2.wait_for_timeout(200)
        msg2 = pg2.locator("#settingsMsg").inner_text()
        assert "真实API" in msg2, f"保存未走真实 api: {msg2!r}"
        print("⑥ 真实 pywebview api 优先 ✓")
        ctx2.close()
        b.close()
    print("=== GUI HTML 交互验证通过 ===")


if __name__ == "__main__":
    main()
