"""验证：日志首次加载与增量都保持"最新在最上"，不再出现首次正序/延迟刷新。"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
HTML = Path(os.environ.get("DAKA_HTML", str(ROOT / "gui" / "index.html"))).resolve().as_uri()


def main() -> None:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        ctx = b.new_context(viewport={"width": 900, "height": 650})
        # 模拟后端：首次 offset=0 返回正序多行(旧→新)，增量只返回新增行
        ctx.add_init_script("""
          const FIRST = '09:21:00 [INFO] 旧日志A\\n09:45:00 [INFO] 日志B\\n09:48:00 [INFO] 新日志C';
          window.__phase = 0;
          window.pywebview = { api: {
            get_log_mode: async () => 'all', get_show_log_switch: async () => true,
            set_log_mode: async m => m,
            get_settings: async () => ({active_hours:[],video_timeout_min:180,login_timeout_sec:300,
              browser_channel:'msedge',log_mode:'all',entry_url:'',login_url:'',home_url:''}),
            get_status: async () => ({state:'learning',session_courses:[],categories:[],pct:0}),
            get_logs: async (o) => {
              if (o === 0) { window.__phase = 1; return {text: FIRST, offset: 100}; }
              if (window.__phase === 1) { window.__phase = 2; return {text: '09:49:00 [INFO] 增量日志D', offset: 200}; }
              return {text:'', offset:200};
            },
            start: async()=>({}), stop: async()=>({}), open_login: async()=>{}, save_settings: async()=>({ok:true,message:'ok'})
          }};
        """)
        pg = ctx.new_page()
        pg.goto(HTML, wait_until="domcontentloaded")
        pg.wait_for_timeout(1600)  # 等首次 + 一次增量

        lines = pg.locator("#logs > div").all_inner_texts()
        print("日志顺序(从上到下):", lines)
        assert len(lines) >= 4, f"应有4行日志: {lines}"
        # 最新必须在最上：09:49 > 09:48 > 09:45 > 09:21
        assert "09:49" in lines[0], f"第一行应是最新增量日志09:49: {lines[0]}"
        assert "09:48" in lines[1], f"第二行应是09:48: {lines[1]}"
        print("① 首次加载 + 增量都保持最新在最上 ✓")

        # 关键：首次加载后立刻（不等增量）就应最新在最上
        ctx2 = b.new_context(viewport={"width": 900, "height": 650})
        ctx2.add_init_script("""
          const FIRST = '09:21:00 A\\n09:45:00 B\\n09:48:00 C';
          window.pywebview = { api: {
            get_log_mode: async () => 'all', get_show_log_switch: async () => true,
            set_log_mode: async m => m,
            get_settings: async () => ({active_hours:[],video_timeout_min:180,login_timeout_sec:300,
              browser_channel:'msedge',log_mode:'all',entry_url:'',login_url:'',home_url:''}),
            get_status: async () => ({state:'learning',session_courses:[],categories:[],pct:0}),
            get_logs: async (o) => o===0 ? {text:FIRST, offset:100} : {text:'', offset:100},
            start: async()=>({}), stop: async()=>({}), open_login: async()=>{}, save_settings: async()=>({ok:true,message:'ok'})
          }};
        """)
        pg2 = ctx2.new_page()
        pg2.goto(HTML, wait_until="domcontentloaded")
        pg2.wait_for_timeout(500)  # 只等首次加载，不等增量
        lines2 = pg2.locator("#logs > div").all_inner_texts()
        print("首屏日志(从上到下):", lines2)
        assert "09:48" in lines2[0], f"首屏第一行就应是最新09:48，不应停在09:21: {lines2}"
        print("② 首屏立即显示最新，无延迟刷新 ✓")
        b.close()
    print("=== 日志顺序验证通过 ===")


if __name__ == "__main__":
    main()
