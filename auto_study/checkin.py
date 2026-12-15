"""打卡弹窗处理（依据真实 DOM 校准）。

真实流程（来自录制数据）：
  弹窗 .layui-layer，标题"随堂打卡"，提示"请进行课程打卡，需在 00:XX:XX 完成打卡"
  按钮 button#comfirmClock 文字="确定打卡"
  点击后同一按钮文字变为"继续学习"，弹窗内容变为"打卡成功"
  再点该按钮，弹窗关闭、视频恢复播放
"""
from __future__ import annotations

import re
import time

from playwright.sync_api import Frame, Locator, Page

from .config import Config
from .humanize import Humanizer
from .locator import iter_frames
from .logger import logger
from .uilog import ui_log


class CheckinHandler:
    def __init__(self, cfg: Config, humanizer: Humanizer | None = None):
        self.cfg = cfg
        self.sel = cfg.selectors
        self.humanizer = humanizer
        self.last_checkin_ts = 0.0

    def _find_dialog(self, page: Page) -> tuple[Frame, Locator] | None:
        for frame in iter_frames(page):
            try:
                dlg = frame.locator(self.sel.checkin_dialog_css)
                for i in range(dlg.count()):
                    if dlg.nth(i).is_visible():
                        return frame, dlg.nth(i)
            except Exception:
                continue
        return None

    def _find_button(self, frame: Frame) -> Locator | None:
        """用精确 id 找打卡按钮（确定打卡/继续学习同一个按钮）。"""
        try:
            btn = frame.locator(self.sel.checkin_button_css)
            for i in range(btn.count()):
                if btn.nth(i).is_visible():
                    return btn.nth(i)
        except Exception:
            pass
        return None

    def has_dialog(self, page: Page) -> bool:
        """检测打卡弹窗是否真正出现。

        关键：必须同时有【可见弹窗】和【可见 #comfirmClock 按钮】。
        只看 .layui-layer 会误判（页面可能有其他 layui 层），
        导致 handle 找不到按钮→死循环刷错误。
        """
        return self._find_button_any(page) is not None

    def _find_button_any(self, page: Page) -> tuple[Frame, Locator] | None:
        """跨 frame 找可见的打卡按钮。"""
        for frame in iter_frames(page):
            btn = self._find_button(frame)
            if btn is not None:
                return frame, btn
        return None

    def _button_text(self, btn: Locator) -> str:
        try:
            return (btn.inner_text() or "").strip()
        except Exception:
            return ""

    def _read_countdown(self, dialog: Locator) -> str:
        try:
            txt = dialog.inner_text() or ""
            m = re.search(r"(\d{2}:\d{2}:\d{2})", txt)
            return m.group(1) if m else ""
        except Exception:
            return ""

    def handle(self, page: Page) -> bool:
        """完整处理一次打卡。返回是否成功。"""
        logger.info("检测到打卡弹窗")
        found = self._find_dialog(page)
        if found is None:
            for frame in iter_frames(page):
                btn = self._find_button(frame)
                if btn is not None:
                    found = (frame, btn)
                    break
        if found is None:
            logger.error("未找到打卡按钮，无法处理")
            return False
        frame, dialog = found

        cd = self._read_countdown(dialog) if dialog is not None else ""
        if cd:
            logger.info("打卡倒计时剩余 %s", cd)

        btn = self._find_button(frame)
        if btn is None:
            logger.error("未找到 #comfirmClock 按钮")
            return False

        # 模拟真人看到弹窗后的反应延迟（倒计时通常 5 分钟，3-15 秒安全）
        if self.humanizer:
            self.humanizer.checkin_delay()

        # 重新获取按钮（延迟后 DOM 可能刷新）
        btn = self._find_button(frame)
        if btn is None:
            logger.warning("延迟后按钮消失，重新查找")
            found2 = self._find_dialog(page)
            if found2:
                frame = found2[0]
                btn = self._find_button(frame)

        # 第一步：点"确定打卡"
        if btn is not None:
            txt = self._button_text(btn)
            logger.info("当前按钮文字: %s", txt)
            if "确定" in txt or "打卡" in txt:
                self._click(page, btn)
                logger.info("已点击【确定打卡】")
                self._wait_continue_button(frame)
                btn = self._find_button(frame)

        # 第二步：点"继续学习"
        if btn is not None:
            self._click(page, btn)
            logger.info("已点击【继续学习】，视频恢复播放")

        # 兜底：弹窗仍在则按 Esc
        if self._find_dialog(page) is not None:
            try:
                page.keyboard.press("Escape")
                logger.info("弹窗未关闭，按 Esc 兜底")
            except Exception:
                pass

        self.last_checkin_ts = time.time()
        return True

    def _click(self, page: Page, btn: Locator) -> None:
        """人类化点击（若启用 humanizer），否则普通点击。"""
        if self.humanizer:
            self.humanizer.human_click(page, btn)
        else:
            btn.click(timeout=5000)

    def _wait_continue_button(self, frame: Frame, timeout: int = 8) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            btn = self._find_button(frame)
            if btn is not None and "继续" in self._button_text(btn):
                logger.info("弹窗已显示'打卡成功'，按钮变为【继续学习】")
                ui_log("已完成随堂打卡，继续学习")
                return
            time.sleep(0.3)
        logger.debug("未捕获到按钮文字变化，继续后续处理")
