#!/usr/bin/env python3
"""ttcdw 网培视频学习助手 - 命令行入口。

用法:
    python main.py login   # 首次：打开浏览器手动登录，保存登录态
    python main.py run     # 自动学习
    python main.py probe   # 抓取当前页面结构，辅助调试选择器
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from auto_study.browser import BrowserSession
from auto_study.checkin import CheckinHandler
from auto_study.config import Config, PROJECT_ROOT
from auto_study.course import CourseRunner
from auto_study.humanize import Humanizer
from auto_study.locator import iter_frames, active_video, video_state
from auto_study.logger import logger
from auto_study.navigate import Navigator
from auto_study.video import VideoLearner


def cmd_login(cfg: Config) -> None:
    logger.info("=== 登录模式 ===")
    with BrowserSession(cfg) as s:
        page = s.page
        login_url = cfg.login_url or cfg.entry_url
        page.goto(login_url, wait_until="domcontentloaded")
        print("\n" + "=" * 50)
        print("请在打开的浏览器中完成登录（智慧教育 SSO：账号密码 或 短信验证码）")
        print("登录成功后，回到这里按【回车】保存登录态")
        print("=" * 50)
        input()
        s.save_state()
        logger.info("登录态已保存，下次运行 run 将自动登录")


def cmd_run(cfg: Config) -> None:
    logger.info("=== 学习模式 ===")
    with BrowserSession(cfg) as s:
        if not cfg.state_path.exists():
            logger.error("未找到登录态，请先运行: python main.py login")
            return
        humanizer = Humanizer(cfg)
        humanizer.wait_until_active()  # 时段限制：不在允许时段则休眠等待
        checkin = CheckinHandler(cfg, humanizer)
        learner = VideoLearner(cfg, checkin, humanizer)
        navigator = Navigator(cfg, humanizer)
        runner = CourseRunner(cfg, checkin, learner, humanizer, navigator)
        try:
            runner.run(s.page)
        except KeyboardInterrupt:
            logger.info("用户中断，正在保存现场")
            s.save_state()
        except Exception as e:
            logger.exception("运行出现异常: %s", e)
            s.save_state()


def cmd_probe(cfg: Config) -> None:
    """抓取页面文本/按钮/视频状态，输出为 JSON，辅助校准选择器。"""
    logger.info("=== 探测模式 ===")
    with BrowserSession(cfg) as s:
        page = s.page
        page.goto(cfg.entry_url, wait_until="domcontentloaded")
        time.sleep(3)
        data = {
            "url": page.url,
            "title": page.title(),
            "frames": [],
            "videos": video_state(page),
            "active_video": active_video(page),
        }
        for frame in iter_frames(page):
            try:
                body_text = frame.locator("body").inner_text(timeout=3000)
            except Exception:
                body_text = ""
            buttons = []
            try:
                bs = frame.get_by_role("button")
                for i in range(min(bs.count(), 200)):
                    b = bs.nth(i)
                    if b.is_visible():
                        buttons.append(b.inner_text().strip())
            except Exception:
                pass
            data["frames"].append({
                "url": frame.url,
                "buttons": buttons,
                "body_text": body_text[:4000],
            })
        out = PROJECT_ROOT / "logs" / "probe.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        # 同时截图
        shot = PROJECT_ROOT / "logs" / "probe.png"
        try:
            page.screenshot(path=str(shot), full_page=True)
        except Exception:
            pass
        logger.info("探测结果已保存: %s", out)
        logger.info("页面截图已保存: %s", shot)
        print(json.dumps({
            "url": data["url"],
            "video_count": len(data["videos"]),
            "buttons_sample": data["frames"][0]["buttons"][:30] if data["frames"] else [],
        }, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="ttcdw 网培视频学习助手")
    parser.add_argument("command", choices=["login", "run", "probe"],
                        help="login=登录保存状态, run=自动学习, probe=抓取页面结构")
    parser.add_argument("-c", "--config", default="config.yaml", help="配置文件路径")
    args = parser.parse_args()

    cfg = Config.load(args.config)
    {"login": cmd_login, "run": cmd_run, "probe": cmd_probe}[args.command](cfg)


if __name__ == "__main__":
    main()
