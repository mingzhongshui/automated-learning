"""验证：分享包 config.yaml 锁 user 模式 + 隐藏切换按钮；前端据此隐藏按钮且无法切换。"""
import glob
import sys
import tempfile
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> None:
    # ① 生成分享包，检查 config.yaml
    import pack_share
    pack_share.main()
    zpath = Path(glob.glob(str(ROOT / "dist" / "daka-分享版-*.zip"))[-1])
    with zipfile.ZipFile(zpath) as z:
        cfg = yaml.safe_load(z.read("daka/config.yaml").decode("utf-8"))
    print("分享包 gui 配置:", cfg.get("gui"))
    assert cfg["gui"]["log_mode"] == "user"
    assert cfg["gui"]["show_log_switch"] is False
    assert "auth_state" not in "".join(z.namelist())
    print("① 分享包配置锁定 user + 隐藏开关 ✓")

    # ② 前端：show_log_switch=false 时按钮隐藏，且 get_show_log_switch /api 拦截
    from playwright.sync_api import sync_playwright
    HTML = (ROOT / "gui" / "index.html").as_uri()
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        ctx = b.new_context(viewport={"width": 1000, "height": 700})
        ctx.add_init_script("""
          window.pywebview = { api: {
            get_log_mode: async () => 'user',
            get_show_log_switch: async () => false,
            set_log_mode: async m => { window.__switched = true; return 'all'; },
            get_settings: async () => ({active_hours:[],video_timeout_min:180,login_timeout_sec:300,
              browser_channel:'msedge',log_mode:'user',entry_url:'',login_url:'',home_url:''}),
            get_status: async () => ({state:'idle',session_courses:[],categories:[],pct:0}),
            get_logs: async () => ({text:'',offset:0}), start: async () => ({}), stop: async () => ({}),
            open_login: async () => {}, save_settings: async () => ({ok:true,message:'ok'}),
          }};
        """)
        pg = ctx.new_page()
        pg.goto(HTML, wait_until="domcontentloaded")
        pg.wait_for_timeout(300)
        assert not pg.locator("#btnDev").is_visible(), "分享版应隐藏开发者按钮"
        assert not pg.locator("#btnUser").is_visible(), "分享版应隐藏用户按钮"
        pg.evaluate("document.getElementById('btnDev').click()")  # 绕过隐藏强行触发
        pg.wait_for_timeout(200)
        assert pg.evaluate("window.__switched || false") is False, "分享版不应调用 set_log_mode"
        print("② 前端隐藏按钮 + 禁止切换 ✓")
        b.close()
    print("=== 分享版日志模式验证通过 ===")


if __name__ == "__main__":
    main()
