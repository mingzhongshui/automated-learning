#!/usr/bin/env python3
"""ttcdw 网培视频学习助手 - 命令行入口。

用法（推荐一键）:
    python main.py          # 一键：自动检测登录态 → 未登录自动弹登录页 → 登录后自动开始学习
    python main.py login    # 只登录（自动检测成功并保存，无需按回车）
    python main.py run      # 只学习（登录态无效时会自动打开登录页）
    python main.py probe    # 抓取当前页面结构，辅助调试选择器
    python main.py --version
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from auto_study.__version__ import __version__
from auto_study.browser import BrowserSession
from auto_study.checkin import CheckinHandler
from auto_study.config import Config, PROJECT_ROOT
from auto_study.course import CourseRunner
from auto_study.dialogs import DailyLimitError
from auto_study.humanize import Humanizer
from auto_study.locator import iter_frames, active_video, video_state
from auto_study.logger import logger
from auto_study.navigate import Navigator
from auto_study.status import update_status
from auto_study.uilog import ui_log
from auto_study.video import VideoLearner


def cmd_login(cfg: Config) -> None:
    """只登录：打开 SSO 登录页，自动检测登录成功并保存（不再按回车）。"""
    logger.info("=== 登录模式 ===")
    with BrowserSession(cfg) as s:
        nav = Navigator(cfg)
        if nav.ensure_logged_in(s.page):
            logger.info("登录态已保存，之后直接运行 python main.py 即可自动学习")
        else:
            logger.error("登录未完成，请重试: python main.py login")


def cmd_run(cfg: Config) -> None:
    logger.info("=== 学习模式 ===")
    ui_log("开始运行，正在检查登录状态…")
    update_status(state="checking", message="正在检查登录态…", course="", segment="", pct=0, session_courses=[])
    humanizer = Humanizer(cfg)
    humanizer.wait_until_active()  # 时段限制：先等，不在时段内不启动浏览器（省资源）
    with BrowserSession(cfg) as s:
        if not cfg.state_path.exists():
            logger.info("未找到登录态：会先打开 SSO 登录页，登录成功后自动开始学习")
        checkin = CheckinHandler(cfg, humanizer)
        learner = VideoLearner(cfg, checkin, humanizer)
        navigator = Navigator(cfg, humanizer)
        runner = CourseRunner(cfg, checkin, learner, humanizer, navigator)
        try:
            runner.run(s.page)
            ui_log("本次运行结束，所有可学课程已处理完毕")
            update_status(state="done", message="全部任务已完成", course="", segment="", pct=100)
        except KeyboardInterrupt:
            logger.info("用户中断，正在保存现场")
            update_status(state="done", message="已停止学习")
            s.save_state()
        except DailyLimitError:
            # 今日学习时长已达平台上限：继续学无效，立即停止并关闭浏览器（with 退出自动 close）
            msg = "今日学习已满 6 小时，平台已停止计时，继续学习无效。已为你关闭浏览器，明天再来吧！"
            logger.info("检测到每日学习时长上限弹窗，停止学习并关闭浏览器")
            ui_log(msg)
            update_status(state="done", message=msg, course="", segment="", pct=100)
            s.save_state()
        except Exception as e:
            logger.exception("运行出现异常: %s", e)
            update_status(state="error", message=f"运行异常：{str(e).splitlines()[0][:120]}")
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="ttcdw 网培视频学习助手")
    parser.add_argument(
        "command", nargs="?", default="run", choices=["login", "run", "probe"],
        help="缺省=run（一键：登录态无效时自动弹登录页，登录后自动学习）；"
             "login=只登录（自动检测保存）；probe=抓取页面结构",
    )
    parser.add_argument("-c", "--config", default="config.yaml", help="配置文件路径")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)  # 桌面端后台进程
    parser.add_argument("-V", "--version", action="version", version=f"daka {__version__}")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    cfg = Config.load(args.config)
    cmd = "run" if args.worker else args.command
    {"login": cmd_login, "run": cmd_run, "probe": cmd_probe}[cmd](cfg)


if __name__ == "__main__":
    main()
