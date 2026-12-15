"""浏览器会话：登录态持久化、启动、关闭。"""
from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright, Browser, BrowserContext, Page, Playwright

from .config import Config
from .logger import logger
from .stealth import STEALTH_JS

# 真实浏览器 UA（避免 HeadlessChrome 字样）
REAL_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)


class BrowserSession:
    """管理一个浏览器上下文，负责登录态保存与复用。"""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._pw: Playwright | None = None
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None

    def __enter__(self) -> "BrowserSession":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def start(self) -> None:
        self._pw = sync_playwright().start()
        launch_kwargs: dict = {
            "headless": self.cfg.browser.headless,
            "slow_mo": self.cfg.browser.slow_mo,
        }
        # 关闭自动化控制特征开关（配合 stealth 脚本）
        launch_kwargs["args"] = [
            "--disable-blink-features=AutomationControlled",
            "--disable-infobars",
        ]
        channel = self.cfg.browser.channel.strip()
        if channel and channel.lower() != "chromium":
            launch_kwargs["channel"] = channel
        logger.info("启动浏览器 channel=%s headless=%s", channel or "chromium", self.cfg.browser.headless)
        self.browser = self._pw.chromium.launch(**launch_kwargs)

        ctx_kwargs: dict = {}
        state_path = self.cfg.state_path
        if state_path.exists():
            ctx_kwargs["storage_state"] = str(state_path)
            logger.info("已加载登录态: %s", state_path)
        ctx_kwargs["user_agent"] = REAL_UA
        ctx_kwargs["viewport"] = {"width": 1440, "height": 900}
        self.context = self.browser.new_context(**ctx_kwargs)
        self.context.set_default_timeout(15000)

        if self.cfg.stealth.enabled:
            self.context.add_init_script(STEALTH_JS)
            logger.info("已注入 stealth 反检测脚本")

        self.page = self.context.new_page()

    def save_state(self) -> None:
        if not self.context:
            return
        path = self.cfg.state_path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.context.storage_state(path=str(path))
        logger.info("登录态已保存: %s", path)

    def close(self) -> None:
        if self.context:
            try:
                self.context.close()
            except Exception:
                pass
        if self.browser:
            try:
                self.browser.close()
            except Exception:
                pass
        if self._pw:
            try:
                self._pw.stop()
            except Exception:
                pass
        logger.info("浏览器已关闭")
