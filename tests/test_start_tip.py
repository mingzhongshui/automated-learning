"""验证：首次开始学习弹确认框，确认后才启动，且只弹一次。"""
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
          window.__starts = 0;
          window.pywebview = { api: {
            get_log_mode: async () => 'user', get_show_log_switch: async () => true,
            set_log_mode: async m => m,
            get_settings: async () => ({active_hours:[],video_timeout_min:180,login_timeout_sec:300,
              browser_channel:'msedge',log_mode:'user',entry_url:'',login_url:'',home_url:''}),
            get_status: async () => ({state:'idle',session_courses:[],categories:[],pct:0}),
            get_logs: async () => ({text:'',offset:0}),
            start: async () => { window.__starts++; return {ok:true,message:'正在启动…'}; },
            stop: async()=>({}), open_login: async()=>{}, save_settings: async()=>({ok:true,message:'ok'})
          }};
        """)
        pg = ctx.new_page()
        pg.goto(HTML, wait_until="domcontentloaded")
        pg.wait_for_timeout(400)

        tip = pg.locator("#startTipMask")
        # ① 初始确认框隐藏
        assert not tip.is_visible()
        # ② 点开始学习 → 弹确认框，但尚未启动
        pg.locator("#btnStart").click()
        pg.wait_for_timeout(200)
        assert tip.is_visible(), "首次点击应弹确认框"
        assert pg.evaluate("window.__starts") == 0, "确认前不应启动浏览器"
        print("① 首次点击弹框，未启动 ✓")

        # ③ 取消 → 关闭弹框，仍不启动
        pg.locator("#btnStartCancel").click()
        pg.wait_for_timeout(150)
        assert not tip.is_visible()
        assert pg.evaluate("window.__starts") == 0
        print("② 取消不启动 ✓")

        # ④ 再点 → 弹框 → 确认 → 启动
        pg.locator("#btnStart").click()
        pg.wait_for_timeout(150)
        pg.locator("#btnStartConfirm").click()
        pg.wait_for_timeout(300)
        assert pg.evaluate("window.__starts") == 1, "确认后应启动一次"
        assert not tip.is_visible()
        print("③ 确认后启动 ✓")

        # ⑤ 再次点开始（模拟继续）→ 不再弹框，直接启动
        pg.locator("#btnStart").click()
        pg.wait_for_timeout(300)
        assert not tip.is_visible(), "确认过一次后不应再弹框"
        assert pg.evaluate("window.__starts") == 2, "应直接启动第二次"
        print("④ 只弹一次，后续直接启动 ✓")
        b.close()
    print("=== 首次启动确认验证通过 ===")


if __name__ == "__main__":
    main()
