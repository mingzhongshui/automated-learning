#!/usr/bin/env python3
"""伴随录制：用户手动走流程，脚本监听点击 + 页面变化并抓拍，用于校准选择器。

用法：python record.py
启动后浏览器窗口会打开，用户在里面正常操作（登录→进课程→播放→打卡→切下一个）。
脚本每 1 秒检测一次页面变化并保存快照到 logs/record/。
按 Ctrl+C 或运行满 15 分钟自动停止。
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from auto_study.config import Config, PROJECT_ROOT
from auto_study.logger import logger

# 注入到每个 frame 的点击监听：记录用户点的元素完整信息
CLICK_HOOK = r"""
() => {
  if (window.__wbClickLog) return false;
  window.__wbClickLog = [];
  document.addEventListener('click', (e) => {
    const t = e.target;
    const path = [];
    let n = t;
    for (let i = 0; i < 6 && n; i++, n = n.parentElement) {
      path.push({
        tag: n.tagName,
        id: n.id || '',
        cls: (typeof n.className === 'string' ? n.className : ''),
        text: ((n.innerText || n.textContent || '') + '').trim().slice(0, 80)
      });
    }
    window.__wbClickLog.push({
      tag: t.tagName,
      text: ((t.innerText || '') + '').trim().slice(0, 120),
      id: t.id || '',
      cls: (typeof t.className === 'string' ? t.className : ''),
      html: (t.outerHTML || '').slice(0, 600),
      href: t.href || '',
      path: path,
      ts: Date.now(),
      url: location.href
    });
  }, true);
  return true;
}
"""


def collect_clicks(page) -> list[dict]:
    clicks = []
    for frame in page.frames:
        try:
            frame.evaluate(CLICK_HOOK)
            logs = frame.evaluate("() => { const l = window.__wbClickLog || []; window.__wbClickLog = []; return l; }")
            for c in logs:
                c["frame_url"] = frame.url
                clicks.append(c)
        except Exception:
            pass
    return clicks


SNAPSHOT_JS = r"""
() => {
  const vis = e => e.offsetParent !== null || e.getClientRects().length > 0;
  const txt = e => ((e.innerText || e.textContent || '') + '').trim();
  const desc = e => ({
    tag: e.tagName,
    text: txt(e).slice(0, 100),
    id: e.id || '',
    cls: (typeof e.className === 'string' ? e.className : ''),
    role: e.getAttribute('role') || '',
    html: (e.outerHTML || '').slice(0, 500)
  });
  const buttons = Array.from(document.querySelectorAll('button, a, [role=button], input[type=button], input[type=submit]'))
    .filter(vis).filter(e => txt(e).length > 0).slice(0, 150).map(desc);
  const videos = Array.from(document.querySelectorAll('video')).map(v => {
    const d = desc(v);
    d.currentTime = Number(v.currentTime) || 0;
    d.duration = Number(v.duration) || 0;
    d.paused = !!v.paused;
    d.ended = !!v.ended;
    d.src = (v.currentSrc || v.src || '').slice(0, 150);
    d.parentCls = (v.parentElement && typeof v.parentElement.className === 'string') ? v.parentElement.className : '';
    return d;
  });
  const kws = /学习|打卡|完成|继续|下一|播放|进度|课程/;
  const kwElements = Array.from(document.querySelectorAll('div,span,button,a,li,p'))
    .filter(vis).filter(e => kws.test(txt(e)) && txt(e).length < 120)
    .slice(0, 80).map(desc);
  return {
    title: document.title,
    buttons, videos, kwElements,
    bodyText: (document.body.innerText || '').slice(0, 4000)
  };
}
"""


def snapshot(page, idx: int, clicks: list[dict]) -> dict:
    frames = []
    for frame in page.frames:
        try:
            frames.append({"url": frame.url, **frame.evaluate(SNAPSHOT_JS)})
        except Exception:
            continue
    return {
        "index": idx,
        "ts": int(time.time()),
        "page_url": page.url,
        "clicks": clicks,
        "frames": frames,
    }


def fingerprint(page) -> str:
    """页面变化指纹：忽略 currentTime，关注 URL/按钮/关键词/视频时长与暂停态。"""
    parts = [page.url]
    for frame in page.frames:
        try:
            val = frame.evaluate(r"""() => {
              const vis = e => e.offsetParent !== null || e.getClientRects().length > 0;
              const txt = e => ((e.innerText || '') + '').trim();
              const btns = Array.from(document.querySelectorAll('button,a,[role=button]'))
                .filter(vis).map(e => txt(e)).filter(Boolean).join('|');
              const kws = /学习|打卡|完成|继续|下一|进度/;
              const kwtxt = Array.from(document.querySelectorAll('div,span,button'))
                .filter(vis).filter(e => kws.test(txt(e)) && txt(e).length < 60)
                .map(e => txt(e)).slice(0, 40).join('|');
              const vs = Array.from(document.querySelectorAll('video')).map(v =>
                (Number(v.duration)||0).toFixed(0) + ':' + (!!v.paused ? 'P' : 'R'));
              const pct = (document.body.innerText.match(/\d+%/g) || []).join(',');
              return btns + '#' + kwtxt + '#' + vs.join(',') + '#' + pct;
            }""")
            parts.append(val or "")
        except Exception:
            pass
    raw = "||".join(parts)
    return hashlib.md5(raw.encode("utf-8", "ignore")).hexdigest()


def main() -> None:
    cfg = Config.load("config.yaml")
    cfg.browser.headless = False
    # 录制起点：从智慧教育平台 SSO 登录页开始（正式 config 的 entry_url 不变）
    cfg.entry_url = "https://auth.jx.smartedu.cn:8880/login?auth_type=sso&redirect=https%3A%2F%2Fwww.jx.smartedu.cn%2Fhome"
    out = PROJECT_ROOT / "logs" / "record"
    out.mkdir(parents=True, exist_ok=True)
    # 清空上一轮快照
    for old in out.glob("*"):
        try:
            old.unlink()
        except Exception:
            pass

    logger.info("=== 伴随录制模式 ===")
    with sync_playwright() as p:
        b = p.chromium.launch(channel=cfg.browser.channel, headless=False, slow_mo=cfg.browser.slow_mo)
        ctx_kwargs = {}
        state = cfg.state_path
        if state.exists():
            ctx_kwargs["storage_state"] = str(state)
        ctx = b.new_context(**ctx_kwargs)
        pages: list = []
        ctx.on("page", lambda pg: pages.append(pg) or logger.info("检测到新标签页: %s", pg.url))
        page = ctx.new_page()
        pages.append(page)
        logger.info("浏览器已打开，请在浏览器中操作；脚本会自动记录所有标签页的点击与页面变化")
        page.goto(cfg.entry_url, wait_until="domcontentloaded")

        last_fp = None
        idx = 0
        deadline = time.time() + 900
        try:
            while time.time() < deadline:
                # 收集所有标签页的点击；对最新打开的页面做快照
                clicks = []
                for pg in list(pages):
                    try:
                        if not pg.is_closed():
                            clicks.extend(collect_clicks(pg))
                    except Exception:
                        pass
                active = None
                for pg in reversed(pages):
                    try:
                        if not pg.is_closed():
                            active = pg
                            break
                    except Exception:
                        continue
                if active is None:
                    break
                fp = fingerprint(active)
                if fp != last_fp or clicks:
                    idx += 1
                    snap = snapshot(active, idx, clicks)
                    snap["all_pages"] = [pg.url for pg in pages if not pg.is_closed()]
                    (out / f"{idx:03d}.json").write_text(
                        json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
                    try:
                        active.screenshot(path=str(out / f"{idx:03d}.png"), full_page=False)
                    except Exception:
                        pass
                    click_summary = " | ".join(
                        f"{c['tag']}:{c['text'][:20]}" for c in clicks[:5]) or "无点击"
                    logger.info("快照 #%03d 已保存，点击: %s", idx, click_summary)
                    last_fp = fp
                time.sleep(1)
        except KeyboardInterrupt:
            logger.info("录制被用户中断")
        finally:
            try:
                ctx.storage_state(path=str(state))
                logger.info("登录态已更新保存")
            except Exception:
                pass
            b.close()
        logger.info("录制结束，共 %d 个快照，目录: %s", idx, out)


if __name__ == "__main__":
    main()
