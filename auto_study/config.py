"""配置加载与校验。"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


# 打包后：配置/状态/日志放在 exe 同级目录（可读可写，用户可见），而不是 _internal
PROJECT_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent.parent
)


@dataclass
class BrowserConfig:
    headless: bool = False
    channel: str = "chrome"
    slow_mo: int = 80


@dataclass
class StealthConfig:
    enabled: bool = True
    checkin_delay_min: float = 3.0
    checkin_delay_max: float = 15.0
    action_delay_min: float = 0.3
    action_delay_max: float = 1.2
    mouse_trail: bool = True
    mouse_steps: int = 12
    random_scroll: bool = True
    scroll_interval_min: int = 45
    scroll_interval_max: int = 120


@dataclass
class ActiveHours:
    start: str = "08:00"
    end: str = "22:00"


@dataclass
class Selectors:
    study_button: str = "学习"
    study_button_css: str = "a.btn.study-btn"
    course_name_css: str = "span.course-name"
    checkin_button_css: str = "#comfirmClock"
    checkin_dialog_css: str = ".layui-layer"
    checkin_dialog_hint: str = "随堂打卡"
    done_marker: str = "已完成"
    video_wrapper_css: str = "#video_player_mo, #video, .xgplayer"
    video_item_css: str = "div.videorevision-catalogue-single"


@dataclass
class GuiConfig:
    log_mode: str = "user"        # user=人话日志；all=开发者完整日志（INFO/WARNING/ERROR/DEBUG）
    show_log_switch: bool = True  # 是否显示"用户/开发者"切换按钮；分享版打包时设为 false


@dataclass
class Config:
    entry_url: str = ""
    login_url: str = ""
    home_url: str = "https://www.jx.smartedu.cn/home"
    login_timeout_sec: int = 300
    mode: str = "single"
    browser: BrowserConfig = field(default_factory=BrowserConfig)
    state_file: str = "state/auth_state.json"
    poll_interval: int = 2
    video_timeout_min: int = 180
    checkin_countdown_max: int = 900
    stealth: StealthConfig = field(default_factory=StealthConfig)
    active_hours: list[ActiveHours] = field(default_factory=list)
    selectors: Selectors = field(default_factory=Selectors)
    gui: GuiConfig = field(default_factory=GuiConfig)

    @property
    def state_path(self) -> Path:
        p = Path(self.state_file)
        return p if p.is_absolute() else PROJECT_ROOT / p

    @classmethod
    def load(cls, path: str | Path) -> "Config":
        path = Path(path)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        if not path.exists():
            raise FileNotFoundError(f"配置文件不存在: {path}")
        with path.open("r", encoding="utf-8") as f:
            raw: dict[str, Any] = yaml.safe_load(f) or {}

        browser_raw = raw.get("browser", {}) or {}
        sel_raw = raw.get("selectors", {}) or {}
        stealth_raw = raw.get("stealth", {}) or {}
        gui_raw = raw.get("gui", {}) or {}
        hours_raw = raw.get("active_hours", []) or []

        cfg = cls(
            entry_url=raw.get("entry_url", ""),
            login_url=raw.get("login_url", ""),
            home_url=str(raw.get("home_url") or "https://www.jx.smartedu.cn/home"),
            login_timeout_sec=int(raw.get("login_timeout_sec", 300)),
            mode=raw.get("mode", "single"),
            browser=BrowserConfig(
                headless=bool(browser_raw.get("headless", False)),
                channel=str(browser_raw.get("channel", "chrome") or ""),
                slow_mo=int(browser_raw.get("slow_mo", 80)),
            ),
            state_file=raw.get("state_file", "state/auth_state.json"),
            poll_interval=int(raw.get("poll_interval", 2)),
            video_timeout_min=int(raw.get("video_timeout_min", 180)),
            checkin_countdown_max=int(raw.get("checkin_countdown_max", 900)),
            stealth=StealthConfig(
                enabled=bool(stealth_raw.get("enabled", True)),
                checkin_delay_min=float(stealth_raw.get("checkin_delay_min", 3)),
                checkin_delay_max=float(stealth_raw.get("checkin_delay_max", 15)),
                action_delay_min=float(stealth_raw.get("action_delay_min", 0.3)),
                action_delay_max=float(stealth_raw.get("action_delay_max", 1.2)),
                mouse_trail=bool(stealth_raw.get("mouse_trail", True)),
                mouse_steps=int(stealth_raw.get("mouse_steps", 12)),
                random_scroll=bool(stealth_raw.get("random_scroll", True)),
                scroll_interval_min=int(stealth_raw.get("scroll_interval_min", 45)),
                scroll_interval_max=int(stealth_raw.get("scroll_interval_max", 120)),
            ),
            active_hours=[
                ActiveHours(
                    start=str(h.get("start", "08:00")),
                    end=str(h.get("end", "22:00")),
                )
                for h in hours_raw
                if isinstance(h, dict)
            ],
            gui=GuiConfig(
                log_mode=str(gui_raw.get("log_mode", "user") or "user"),
                show_log_switch=bool(gui_raw.get("show_log_switch", True)),
            ),
            selectors=Selectors(
                study_button=sel_raw.get("study_button", "学习"),
                study_button_css=sel_raw.get("study_button_css", "a.btn.study-btn"),
                course_name_css=sel_raw.get("course_name_css", "span.course-name"),
                checkin_button_css=sel_raw.get("checkin_button_css", "#comfirmClock"),
                checkin_dialog_css=sel_raw.get("checkin_dialog_css", ".layui-layer"),
                checkin_dialog_hint=sel_raw.get("checkin_dialog_hint", "随堂打卡"),
                done_marker=sel_raw.get("done_marker", "已完成"),
                video_wrapper_css=sel_raw.get("video_wrapper_css", "#video_player_mo, #video, .xgplayer"),
                video_item_css=sel_raw.get("video_item_css", "div.videorevision-catalogue-single"),
            ),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if not self.entry_url.startswith("http"):
            raise ValueError("entry_url 必须是合法的 http(s) 地址")
        if self.poll_interval < 1:
            raise ValueError("poll_interval 至少为 1 秒")
        st = self.stealth
        if st.checkin_delay_min > st.checkin_delay_max:
            raise ValueError("checkin_delay_min 不能大于 checkin_delay_max")
        if st.action_delay_min > st.action_delay_max:
            raise ValueError("action_delay_min 不能大于 action_delay_max")
        if st.mouse_steps < 2:
            raise ValueError("mouse_steps 至少为 2")
        for h in self.active_hours:
            try:
                hh, mm = h.start.split(":")
                assert 0 <= int(hh) <= 23 and 0 <= int(mm) <= 59
                hh, mm = h.end.split(":")
                assert 0 <= int(hh) <= 23 and 0 <= int(mm) <= 59
            except Exception:
                raise ValueError(f"active_hours 时间格式错误: {h.start}-{h.end}")
