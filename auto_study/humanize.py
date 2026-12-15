"""人类化行为：随机延迟、带轨迹的鼠标移动、随机滚动、时段限制。

目的：让自动化操作在行为层面更接近真人，降低被风控识别的概率。
"""
from __future__ import annotations

import math
import random
import time
from datetime import datetime, time as dtime

from playwright.sync_api import Frame, Locator, Page

from .config import Config
from .logger import logger


class Humanizer:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.st = cfg.stealth
        self.last_scroll_ts = time.time()

    # ---------- 延迟 ----------
    def action_delay(self) -> None:
        """普通操作前的随机短停顿。"""
        time.sleep(random.uniform(self.st.action_delay_min, self.st.action_delay_max))

    def checkin_delay(self) -> None:
        """打卡前的随机反应延迟（模拟真人看到弹窗后的反应时间）。"""
        d = random.uniform(self.st.checkin_delay_min, self.st.checkin_delay_max)
        logger.info("模拟真人反应，延迟 %.1f 秒后打卡", d)
        time.sleep(d)

    # ---------- 鼠标轨迹 ----------
    def _bezier_points(self, x0: int, y0: int, x1: int, y1: int, steps: int) -> list[tuple[int, int]]:
        """生成带轻微弧度的鼠标移动轨迹（二次贝塞尔）。"""
        # 随机控制点，让轨迹有自然弯曲
        cx = (x0 + x1) / 2 + random.uniform(-80, 80)
        cy = (y0 + y1) / 2 + random.uniform(-60, 60)
        pts = []
        for i in range(1, steps + 1):
            t = i / steps
            # 缓动：起步慢、中间快、结尾慢
            e = t * t * (3 - 2 * t)
            x = (1 - e) ** 2 * x0 + 2 * (1 - e) * e * cx + e ** 2 * x1
            y = (1 - e) ** 2 * y0 + 2 * (1 - e) * e * cy + e ** 2 * y1
            pts.append((int(x), int(y)))
        return pts

    def move_to(self, page: Page, x: int, y: int) -> None:
        """分多步移动鼠标到目标坐标。"""
        if not self.st.mouse_trail:
            page.mouse.move(x, y)
            return
        # 从当前大致位置或随机位置起步
        sx = random.randint(0, 200) + x // 4
        sy = random.randint(0, 200) + y // 4
        page.mouse.move(sx, sy)
        for px, py in self._bezier_points(sx, sy, x, y, self.st.mouse_steps):
            page.mouse.move(px, py)
            time.sleep(random.uniform(0.008, 0.025))

    def human_click(self, page: Page, locator: Locator) -> bool:
        """带轨迹 + 随机偏移 + 随机停顿的点击。"""
        self.action_delay()
        try:
            box = locator.bounding_box(timeout=3000)
            if box is None:
                locator.click(timeout=5000)
                return True
            # 点击位置在元素内随机偏移（真人不会每次点正中）
            x = int(box["x"] + box["width"] * random.uniform(0.3, 0.7))
            y = int(box["y"] + box["height"] * random.uniform(0.3, 0.7))
            self.move_to(page, x, y)
            time.sleep(random.uniform(0.05, 0.18))  # 到位后短暂停顿
            page.mouse.click(x, y)
            return True
        except Exception as e:
            logger.debug("人类化点击失败，退回普通点击: %s", e)
            try:
                locator.click(timeout=5000)
                return True
            except Exception:
                return False

    # ---------- 随机滚动 ----------
    def maybe_scroll(self, page: Page) -> None:
        """按随机间隔模拟滚动页面（仅在启用时）。"""
        if not self.st.random_scroll:
            return
        interval = random.randint(self.st.scroll_interval_min, self.st.scroll_interval_max)
        if time.time() - self.last_scroll_ts < interval:
            return
        try:
            delta = random.randint(180, 420)
            page.mouse.wheel(0, delta)
            time.sleep(random.uniform(0.3, 0.8))
            # 一半概率滚回来，模拟来回浏览
            if random.random() < 0.5:
                page.mouse.wheel(0, -delta)
            logger.debug("模拟页面滚动 %d px", delta)
        except Exception:
            pass
        self.last_scroll_ts = time.time()

    # ---------- 时段限制 ----------
    def is_active_time(self) -> bool:
        """当前是否处于允许学习的时段。未配置时段则始终允许。"""
        if not self.cfg.active_hours:
            return True
        now = datetime.now().time()
        for h in self.cfg.active_hours:
            try:
                start = self._parse_time(h.start)
                end = self._parse_time(h.end)
            except Exception:
                continue
            if start <= end:
                if start <= now <= end:
                    return True
            else:  # 跨午夜时段，如 22:00-02:00
                if now >= start or now <= end:
                    return True
        return False

    @staticmethod
    def _parse_time(s: str) -> dtime:
        hh, mm = s.strip().split(":")
        return dtime(int(hh), int(mm))

    def next_active_at(self) -> str:
        """返回下一个允许时段的开始时间（HH:MM），用于 GUI 显示等待原因。"""
        from datetime import datetime
        now_t = datetime.now().time()
        starts = []
        for h in self.cfg.active_hours:
            try:
                start = self._parse_time(h.start)
            except Exception:
                continue
            if start > now_t:
                starts.append(start)
        if not starts and self.cfg.active_hours:
            try:
                starts.append(self._parse_time(self.cfg.active_hours[0].start))
            except Exception:
                pass
        return starts[0].strftime("%H:%M") if starts else ""

    def wait_until_active(self, check_interval: int = 10) -> None:
        """若不在允许时段，休眠等待到时段开始（状态文件写入等待原因）。"""
        if self.is_active_time():
            return
        try:
            from .status import update_status
            at = self.next_active_at()
            msg = f"当前不在允许学习时段，休眠等待至 {at} 自动继续" if at else "当前不在允许学习时段，休眠等待"
            logger.info(msg)
            update_status(state="waiting", message=msg)
        except Exception:
            logger.info("当前不在允许学习时段，进入休眠等待")
        while not self.is_active_time():
            time.sleep(check_interval)
        try:
            from .status import update_status
            update_status(state="checking", message="进入允许学习时段，恢复运行…")
        except Exception:
            pass
        logger.info("进入允许学习时段，恢复运行")
