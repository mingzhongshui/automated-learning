"""元素定位工具：跨 iframe 查找文本按钮、视频元素。"""
from __future__ import annotations

from typing import Iterator

from playwright.sync_api import Frame, Page, Locator

from .logger import logger


def iter_frames(page: Page) -> Iterator[Frame]:
    """遍历主页面及所有子 iframe。"""
    yield page.main_frame
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        yield frame


def find_text(frame: Frame, text: str, exact: bool = False) -> Locator | None:
    """在某个 frame 中按可见文本查找元素，返回第一个可见匹配。"""
    try:
        loc = frame.get_by_text(text, exact=exact)
        if loc.count() == 0:
            return None
        for i in range(loc.count()):
            if loc.nth(i).is_visible():
                return loc.nth(i)
    except Exception as e:
        logger.debug("find_text(%s) 异常: %s", text, e)
    return None


def find_text_any(page: Page, text: str, exact: bool = False) -> tuple[Frame, Locator] | None:
    """跨所有 frame 查找可见文本。"""
    for frame in iter_frames(page):
        loc = find_text(frame, text, exact=exact)
        if loc is not None:
            return frame, loc
    return None


def find_button(frame: Frame, text: str) -> Locator | None:
    """优先按 button role + 名称查找，退化到文本查找。"""
    try:
        btn = frame.get_by_role("button", name=text)
        for i in range(btn.count()):
            if btn.nth(i).is_visible():
                return btn.nth(i)
    except Exception:
        pass
    return find_text(frame, text)


def click_text(page: Page, text: str, timeout_ms: int = 5000) -> bool:
    """跨 frame 点击一个文本按钮，成功返回 True。"""
    found = find_text_any(page, text)
    if found is None:
        return False
    frame, loc = found
    try:
        loc.click(timeout=timeout_ms)
        return True
    except Exception as e:
        logger.warning("点击【%s】失败: %s", text, e)
        return False


def video_state(page: Page) -> list[dict]:
    """读取所有 frame 中 <video> 的播放状态。

    返回字段：currentTime, duration, paused, ended, src, visible, frameUrl, idx。
    - src: 视频源地址（用于识别视频是否切换）
    - visible: 元素是否可见（切视频后旧的 video 常残留在 DOM 但不可见）
    """
    results: list[dict] = []
    js = """() => Array.from(document.querySelectorAll('video')).map((v, idx) => {
        const r = v.getBoundingClientRect();
        return {
            currentTime: Number(v.currentTime) || 0,
            duration: Number(v.duration) || 0,
            paused: !!v.paused,
            ended: !!v.ended,
            readyState: Number(v.readyState) || 0,
            src: (v.currentSrc || v.src || '').slice(-200),
            visible: r.width > 0 && r.height > 0,
            idx: idx
        };
    })"""
    for frame in iter_frames(page):
        try:
            states = frame.evaluate(js)
            for s in states:
                s["frameUrl"] = frame.url
                results.append(s)
        except Exception:
            continue
    return results


def active_video(page: Page) -> dict | None:
    """返回当前正在播放的视频状态。

    关键修复（进度累加 bug）：不能再用 max(currentTime)，因为切换视频后
    旧的 video 元素可能仍残留在 DOM 中且 currentTime 较大，会被误判为当前视频。
    新策略按优先级选择：
      1) 可见且正在播放(paused=False)且有 duration 的 video
      2) 可见且未结束的 video（暂停中，如打卡弹窗时）
      3) 可见的 video（含已 ended 的——播完等待页面跳转时必须选中它，
         否则会误选隐藏的下一集，导致"还没跳就被当成已切换"）
      4) 任意未 ended 的 video
      5) 任意 video
    并用 src + duration 生成 video_key，供上层检测视频切换。
    """
    states = [s for s in video_state(page) if s.get("duration", 0) > 0]
    if not states:
        return None

    # 优先：可见 + 正在播放
    playing = [s for s in states if s.get("visible") and not s.get("paused") and not s.get("ended")]
    if playing:
        chosen = playing[0]
        # 次选：可见 + 未结束
    else:
        visible = [s for s in states if s.get("visible") and not s.get("ended")]
        if visible:
            chosen = visible[0]
        else:
            # 再次：任何可见的（包含了刚播完、ended=True 的当前视频）
            visible_any = [s for s in states if s.get("visible")]
            if visible_any:
                chosen = visible_any[0]
            else:
                not_ended = [s for s in states if not s.get("ended")]
                chosen = not_ended[0] if not_ended else states[0]

    # 生成视频唯一标识：src + duration（切换视频时两者至少一个变化）
    chosen["video_key"] = f"{chosen.get('src','')}#{chosen.get('duration',0):.1f}"
    return chosen
