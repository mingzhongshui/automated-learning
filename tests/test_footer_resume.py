"""验证：① 日志超长时停止按钮仍在视口内；② 停止后显示"继续学习"且点击能重启。"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
import os
HTML = Path(os.environ.get("DAKA_HTML", str(ROOT / "gui" / "index.html"))).resolve().as_uri()


def main() -> None:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        # 用较矮视口模拟"日志很长"的场景
        ctx = b.new_context(viewport={"width": 900, "height": 560})
        # 可变状态：running → stopped
        ctx.add_init_script("""
          window.__state = 'learning';
          window.__started = 0;
          window.__stopped = 0;
          window.pywebview = { api: {
            get_log_mode: async () => 'user', get_show_log_switch: async () => true,
            set_log_mode: async m => m,
            get_settings: async () => ({active_hours:[],video_timeout_min:180,login_timeout_sec:300,
              browser_channel:'msedge',log_mode:'user',entry_url:'',login_url:'',home_url:''}),
            get_status: async () => ({state: window.__state, course:'人工智能导论', pct:46,
              session_courses:[{name:'人工智能导论',seconds:900,done:false}], categories:[]}),
            get_logs: async o => {
              if (o === 0) {
                let lines=[]; for (let i=0;i<60;i++) lines.push(`14:${String(i%60).padStart(2,'0')}:01 播放进度 ${i}%`);
                return {text: lines.join('\\n')+'\\n', offset: 9999};
              }
              return {text:'', offset:9999};
            },
            start: async () => { window.__started++; window.__state='learning'; return {ok:true,message:'已重新开始'}; },
            stop: async () => { window.__stopped++; window.__state='idle'; return {}; },
            open_login: async () => {}, save_settings: async () => ({ok:true,message:'ok'}),
          }};
        """)
        pg = ctx.new_page()
        pg.goto(HTML, wait_until="domcontentloaded")
        # 标记"首次确认已看过"，让本测试专注验证底栏与继续学习
        pg.evaluate("try{localStorage.setItem('daka_start_tip_shown','1')}catch(e){}")
        pg.reload(wait_until="domcontentloaded")
        pg.wait_for_timeout(600)

        # ① 日志 60 行撑满后，停止按钮仍必须在视口内可见
        stop = pg.locator("#btnStop")
        assert stop.is_visible(), "运行中应显示停止按钮"
        box = stop.bounding_box()
        assert box and box["y"] + box["height"] <= 560, f"停止按钮被挤出视口: {box}"
        print("① 日志超长时停止按钮仍可见 ✓ box=", {k: round(v) for k, v in box.items()})

        # main 区应可滚动，footer 不随之移动
        scroll = pg.evaluate("""() => {
          const m=document.querySelector('.main');
          return {scrollable: m.scrollHeight > m.clientHeight, overflow: getComputedStyle(m).overflowY};
        }""")
        assert scroll["scrollable"], "日志长时 main 应可滚动"
        assert scroll["overflow"] == "auto", scroll
        print("② main 独立滚动 ✓")

        # ③ 停止 → 状态变 idle → 显示"继续学习"，停止按钮隐藏
        stop.click()
        pg.wait_for_timeout(1300)  # 等下一秒轮询 tick
        resume = pg.locator("#btnResume")
        assert resume.is_visible(), "停止后应显示继续学习按钮"
        assert not stop.is_visible(), "停止后应隐藏停止按钮"
        assert resume.inner_text().strip() == "继续学习"
        print("③ 停止后显示【继续学习】✓")

        # ④ 点继续学习 → 调用 start → 切回停止按钮
        resume.click()
        pg.wait_for_timeout(1300)
        assert pg.evaluate("window.__started") == 1, "继续学习应调用 start()"
        assert stop.is_visible(), "重启后应显示停止按钮"
        print("④ 继续学习可重启 ✓")
        b.close()
    print("=== 底部按钮与继续学习验证通过 ===")


if __name__ == "__main__":
    main()
