"""验证：清除用户数据按钮 + 二次确认流程。"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
HTML = Path(os.environ.get("DAKA_HTML", str(ROOT / "gui" / "index.html"))).resolve().as_uri()


def main() -> None:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        ctx = b.new_context(viewport={"width": 960, "height": 680})
        ctx.add_init_script("""
          window.__cleared = 0;
          window.pywebview = { api: {
            get_log_mode: async () => 'user', get_show_log_switch: async () => true,
            set_log_mode: async m => m,
            get_settings: async () => ({active_hours:[],video_timeout_min:180,login_timeout_sec:300,
              browser_channel:'msedge',log_mode:'user',entry_url:'',login_url:'',home_url:''}),
            get_status: async () => ({state:'idle',session_courses:[],categories:[],pct:0}),
            get_logs: async () => ({text:'',offset:0}),
            clear_user_data: async () => { window.__cleared++; return {ok:true,message:'已清除本机用户数据'}; },
            start: async()=>({}), stop: async()=>({}), open_login: async()=>{},
            save_settings: async()=>({ok:true,message:'ok'})
          }};
        """)
        pg = ctx.new_page()
        pg.goto(HTML, wait_until="domcontentloaded")
        pg.wait_for_timeout(400)

        # ① 按钮存在且可见
        btn = pg.locator("#btnClearData")
        assert btn.is_visible(), "清除用户数据按钮应可见"
        print("① 清除按钮可见 ✓")

        # ② 点击 → 弹二次确认，尚未清除
        mask = pg.locator("#clearDataMask")
        btn.click()
        pg.wait_for_timeout(150)
        assert mask.is_visible(), "应弹二次确认框"
        assert pg.evaluate("window.__cleared") == 0
        print("② 弹二次确认，未清除 ✓")

        # ③ 取消 → 关闭，不清除
        pg.locator("#btnClearCancel").click()
        pg.wait_for_timeout(150)
        assert not mask.is_visible()
        assert pg.evaluate("window.__cleared") == 0
        print("③ 取消不清除 ✓")

        # ④ 确认 → 调用 clear_user_data，关闭弹框
        btn.click()
        pg.wait_for_timeout(150)
        pg.locator("#btnClearConfirm").click()
        pg.wait_for_timeout(300)
        assert pg.evaluate("window.__cleared") == 1, "确认后应调用一次 clear_user_data"
        assert not mask.is_visible()
        print("④ 确认后清除 ✓")
        b.close()
    print("=== 清除用户数据验证通过 ===")


if __name__ == "__main__":
    main()
