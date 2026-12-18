"""单个视频片段的学习：播放监控 + 打卡联动 + 切换下一个。"""
from __future__ import annotations

import time

from playwright.sync_api import Page

from .checkin import CheckinHandler
from .config import Config
from .dialogs import (
    DailyLimitError,
    SessionExpiredError,
    dismiss_session_expired_dialog,
    handle_multi_course_dialog,
    has_daily_limit_dialog,
    has_multi_course_dialog,
    has_session_expired_dialog,
)
from .humanize import Humanizer
from .locator import active_video, click_text, iter_frames
from .logger import logger
from .signature import (
    CourseSignatureExpired,
    CourseSignCheck,
    CourseUnplayable,
    check_course_signatures,
    project_params_from_url,
)
from .status import record_course_time, update_status
from .uilog import ui_log


class VideoLearner:
    def __init__(self, cfg: Config, checkin: CheckinHandler, humanizer: Humanizer | None = None):
        self.cfg = cfg
        self.checkin = checkin
        self.humanizer = humanizer
        # 本次运行内：当前课程的过期视频片段名（签名预检结果，内存态不持久化）
        self.expired_video_names: set[str] = set()
        self._sign_cache: dict[str, CourseSignCheck] = {}  # 课程ID → 预检结果，避免重复请求

    def _precheck_signature(self, page: Page, course_name: str) -> CourseSignCheck:
        """进入课程页后预检该课视频签名（只读接口，毫秒级）。

        - 全过期：抛 CourseSignatureExpired，让课程层跳过（本次跳过，下次重测）
        - 部分过期：记录过期片段名，供片段选择时跳过
        """
        check = CourseSignCheck()
        try:
            import re
            m = re.search(r"/videorevision/v_(\d+)", page.url or "")
            cid = m.group(1) if m else ""
            if not cid:
                return check
            if cid in self._sign_cache:
                check = self._sign_cache[cid]  # 复用本次运行的预检结果
            else:
                project, org = project_params_from_url(self.cfg.entry_url)
                check = check_course_signatures(page.context, cid, project, org)
                self._sign_cache[cid] = check
        except Exception as e:
            logger.warning("签名预检跳过（不影响学习）: %s", str(e).splitlines()[0][:100])
            return CourseSignCheck()
        self.expired_video_names = check.expired_names
        if check.all_expired:
            logger.warning("课程[%s] 全部 %d 个视频签名已过期，本次跳过（下次重新检测）", course_name, check.total)
            # 人话日志由 course.py 统一输出一次，避免重复
            raise CourseSignatureExpired(course_name, check.total)
        if check.expired:
            logger.info("课程[%s] 有 %d/%d 个视频签名过期，将跳过这些片段", course_name, check.expired, check.total)
            ui_log(f"课程【{course_name}】有 {check.expired}/{check.total} 个视频源失效，将跳过这些片段")
        return check

    def learn_all_in_course(self, page: Page, course_name: str = "") -> bool:
        """外层包装：课程真正学完（返回 True）时，把本次记录里的该课程标记为 done。

        GUI 的「本次运行的学习记录」靠 session_courses[].done 显示"完成/学习中"标签，
        之前内部所有 return True 都没写 done，导致学完仍显示"学习中"。
        """
        # 签名预检：全过期则抛异常让课程层跳过，不算完成
        self._precheck_signature(page, course_name)
        ok = self._learn_all_in_course_impl(page, course_name)
        if ok and course_name:
            record_course_time(course_name, "", 0, done=True)  # 0 秒：只标记完成，不重复累计时长
            logger.info("课程已标记完成: %s", course_name)
            ui_log(f"课程已完成：{course_name}")
        return ok

    def _is_expired_video(self, title: str) -> bool:
        """片段是否在预检中判定为签名过期（DOM 标题与接口名做宽松匹配）。"""
        if not self.expired_video_names or not title:
            return False
        t = title.strip()
        for name in self.expired_video_names:
            if name and (name in t or t in name):
                return True
        return False

    def _learn_all_in_course_impl(self, page: Page, course_name: str = "") -> bool:
        """学习当前课程页里的所有视频片段，直到没有下一个。

        返回 True 表示正常学完（或检测到全部完成）。
        """
        logger.info("开始学习课程: %s", course_name or "(未命名)")
        update_status(state="learning", course=course_name or "当前课程", message="正在学习…", pct=0)
        # 等视频列表渲染完成后，定位第一个未完成（<100%）的片段开始学习
        self._wait_list_ready(page, timeout=15)
        if not self.first_unfinished(page):
            # 没有未完成片段：若列表已全部 100%，说明该课程早已学完
            # （常见于列表数据未刷新导致的重复进入），立即退出，不要白播已完成的片段
            if self._all_done(page):
                logger.info("该课程所有片段均已 100%%，无需学习，直接返回")
                return True
        last_progress = -1.0
        last_cur = -1.0
        last_time_report = time.time()  # 本次课程时长累计的上次写入时间
        stuck_since = time.time()
        progress_stuck_since = time.time()  # 进度停滞计时（不管 paused 状态）
        recover_attempts = 0  # 连续停滞恢复次数，多次无效则强制切下一段
        no_video_attempts = 0  # 连续"找不到视频元素"次数，防黑屏死循环
        total_segments = 0
        current_video_key = None  # 当前视频标识，用于检测手动/自动切换
        done_items: set[str] = set()  # 本轮已播完的片段，避免回头补播时重播

        while True:
            # 页面被关闭（如点了"关闭页面"）则退出，交由上层重新进入
            try:
                if page.is_closed():
                    logger.warning("课程页已被关闭，退出当前课程")
                    return False
            except Exception:
                return False

            # 时段限制：播放中不打断，仅在检查点确认（超出时段则暂停等待）
            if self.humanizer and not self.humanizer.is_active_time():
                logger.info("当前视频播放中已超出允许时段，等本段播完再暂停")
                self.humanizer.wait_until_active()

            # 模拟真人偶尔滚动页面
            if self.humanizer:
                self.humanizer.maybe_scroll(page)

            # 0) 最高优先：每日学习时长上限弹窗——出现即当天后续学习无效，立即停
            if has_daily_limit_dialog(page):
                raise DailyLimitError("今日学习时长已达平台上限")

            # 0) 最高优先：登录态失效弹窗（"您已退出登录，请重新登录"）
            #    处理：点确定 → 页面自动刷新 → 定位未 100% 的片段播放（默认会从第一个播）
            #    刷新后空白/异常 → 交课程层回课程页刷新重试；跳 /login → 走重新登录
            if has_session_expired_dialog(page):
                res = self._recover_after_session_dialog(page, skip=done_items)
                if res == "all_done":
                    logger.info("刷新后本课程右侧片段已全部 100%，结束本课程")
                    return True
                if res == "need_relogin":
                    raise SessionExpiredError("点击确定后跳转到登录页，需要重新登录", need_login=True)
                if res != "ok":
                    raise SessionExpiredError("点击确定后页面空白/异常（可能是网络波动）")
                # 恢复成功：已切到未完成片段，重置基准继续监控
                last_progress = -1.0
                last_cur = -1.0
                current_video_key = None
                stuck_since = time.time()
                progress_stuck_since = time.time()  # 切片段重置进度停滞计时
                time.sleep(1)
                continue
            #    以及整个页面被踢到登录页（没有弹窗直接跳转的情况）
            try:
                url_now = page.url or ""
            except Exception:
                url_now = ""
            if "/login" in url_now.lower():
                raise SessionExpiredError("课程页被重定向到登录页，登录态已失效", need_login=True)

            # 0b) 其次：多课程保护弹窗（会导致视频被暂停）
            if has_multi_course_dialog(page):
                handle_multi_course_dialog(page)
                current_video_key = None
                last_progress = -1.0
                last_cur = -1.0
                stuck_since = time.time()
                progress_stuck_since = time.time()  # 切片段重置进度停滞计时
                time.sleep(2)
                continue

            # 1) 优先处理打卡弹窗（可能随时出现）
            if self.checkin.has_dialog(page):
                ok = self.checkin.handle(page)
                if not ok:
                    # 处理失败时短暂冷却，避免死循环刷错误，同时不阻断播放
                    logger.warning("打卡处理未成功，5秒后重试（不影响视频播放）")
                    time.sleep(5)
                else:
                    time.sleep(1)
                continue

            # 2) 读取当前视频状态
            v = active_video(page)
            if v is None:
                # 视频元素短暂消失：多数是正在切集，先等页面自己加载出来
                if self._wait_for_video(page, seconds=25):
                    continue
                no_video_attempts += 1
                logger.warning("25 秒内未检测到视频元素，开始兜底处理（第 %d 次）", no_video_attempts)
                # 连续多次找不到视频（典型：黑屏"请刷新试试"/源失效）→ 跳过该课程，
                # 否则 _switch_next 回头点同一个视频会无限循环（实测每30秒一轮，永不停止）。
                if no_video_attempts >= 3:
                    logger.warning("课程[%s] 连续 %d 次找不到可播放视频，判定不可学，本次跳过", course_name, no_video_attempts)
                    ui_log(f"跳过课程【{course_name}】：视频无法加载（请刷新），本次不学，下次自动重试")
                    raise CourseUnplayable(course_name, "连续3次未检测到视频元素")
                if self._all_done(page):
                    logger.info("右侧列表全部 100%%，课程 %s 全部学完", course_name)
                    return True
                if self._switch_next(page):
                    current_video_key = None
                    stuck_since = time.time()
                    progress_stuck_since = time.time()  # 切片段重置进度停滞计时
                    continue
                if self.first_unfinished(page, skip=done_items):
                    current_video_key = None
                    stuck_since = time.time()
                    progress_stuck_since = time.time()  # 切片段重置进度停滞计时
                    continue
                logger.info("没有下一个视频，课程结束")
                break

            no_video_attempts = 0  # 视频已出现，清零连续失败计数

            # 2b) 视频切换检测（关键修复：进度累加 bug）
            vkey = v.get("video_key", "")
            if current_video_key is None:
                current_video_key = vkey
            elif vkey != current_video_key:
                # 视频已切换（可能是程序切的，也可能是用户手动切的）
                logger.info("检测到视频切换，重置进度基准 (%.0fs -> %.0fs)", last_cur, v["currentTime"])
                current_video_key = vkey
                last_progress = -1.0
                last_cur = -1.0
                stuck_since = time.time()
                progress_stuck_since = time.time()  # 切片段重置进度停滞计时
                time.sleep(1)
                continue  # 重新读取，避免用旧数据判定

            cur, dur = v["currentTime"], v["duration"]
            if dur > 0:
                pct = cur / dur * 100
                seg_title = self._item_key(page).split(":", 1)[-1]
                if int(pct) // 10 != int(last_progress) // 10:
                    logger.info("播放进度 %.1f%% (%.0f/%.0fs)", pct, cur, dur)
                    ui_log(f"{seg_title}：已播放 {int(pct)}%")
                    last_progress = pct
                left_s = max(0, int(dur - cur))
                update_status(
                    pct=int(pct),
                    segment=seg_title,
                    remaining=f"{left_s // 60}分{left_s % 60}秒",
                )
                # 本次学习时长累计（每 10 秒写一次状态，避免频繁磁盘 IO）
                now_t = time.time()
                if now_t - last_time_report >= 10:
                    record_course_time(course_name, "", int(now_t - last_time_report))
                    last_time_report = now_t

            # 3) 完成判定：必须真正播完（ended），或已到最后一秒且暂停
            #    不再用 98% 提前收工——抢在平台进度上报前切走，会导致只记到 94%~96%
            finished = False
            if dur > 1:
                if v.get("ended"):
                    finished = True
                elif cur >= dur - 1 and v.get("paused"):
                    finished = True
            if finished:
                pct_now = (cur / dur * 100) if dur else 100.0
                logger.info("当前片段已播完（%.1f%%），等待页面自动切换", pct_now)
                ui_log(f"片段学完：{seg_title if 'seg_title' in locals() else self._item_key(page).split(':', 1)[-1]}")
                total_segments += 1
                done_items.add(self._item_key(page))
                last_progress = -1.0
                last_cur = -1.0

                # 被动优先：等页面自己跳到下一段（平台自己的连播逻辑最稳）
                if self._wait_auto_advance(page, current_video_key, timeout=40):
                    logger.info("页面已自动切换到下一段")
                    current_video_key = None
                    stuck_since = time.time()
                    progress_stuck_since = time.time()  # 切片段重置进度停滞计时
                    continue

                # 兜底：页面没自动跳，主动点一次
                logger.info("页面未自动切换，兜底点击下一个")
                if not self._switch_next(page):
                    # 后面没有了，回头补前面未完成的（如断点续播剩下的尾巴）
                    if self.first_unfinished(page, skip=done_items):
                        logger.info("回头补播前面未完成的片段")
                        current_video_key = None
                        stuck_since = time.time()
                        progress_stuck_since = time.time()  # 切片段重置进度停滞计时
                        continue
                    # 结束前复核：给平台进度上报留时间，避免刚播完就判结束
                    if not self._all_done(page):
                        logger.info("等待 10 秒后复核列表进度...")
                        time.sleep(10)
                    if self._all_done(page):
                        logger.info("右侧列表全部 100%%，课程 %s 全部学完", course_name)
                        return True
                    if self.first_unfinished(page, skip=done_items):
                        logger.info("复核后发现未完成片段，继续学习")
                        current_video_key = None
                        stuck_since = time.time()
                        progress_stuck_since = time.time()  # 切片段重置进度停滞计时
                        continue
                    logger.info("没有下一个视频，课程结束")
                    return True
                current_video_key = None
                stuck_since = time.time()
                progress_stuck_since = time.time()  # 切片段重置进度停滞计时
                continue

            # 4) 卡住检测：比较 currentTime（秒）而非百分比
            #    注意：不能只看 paused。视频"假播放"（缓冲卡死/网络断/页面无响应）时
            #    paused=False 但 currentTime 不涨，旧逻辑既不重置也不处理，要等 180 分钟超时。
            #    用独立的 progress_stuck_since：只要 currentTime 不推进就计时，超阈值主动恢复。
            if cur > last_cur + 0.5:  # 进度有实际推进（无论 paused 状态）
                progress_stuck_since = time.time()
                stuck_since = time.time()
                recover_attempts = 0  # 恢复正常，清零连续恢复计数
            last_cur = cur

            stall_sec = time.time() - progress_stuck_since
            if stall_sec > 75:  # 75秒进度没动 → 判定卡住
                recover_attempts += 1
                logger.warning("视频进度停滞 %.0f 秒（paused=%s），第 %d 次恢复", stall_sec, v.get("paused"), recover_attempts)
                ui_log(f"检测到视频进度停滞，正在尝试恢复（第{recover_attempts}次）…")
                if self.checkin.has_dialog(page):
                    self.checkin.handle(page)
                else:
                    self._try_play(page)
                    # 仍未恢复则刷新当前课程页（兜底，解除假播放/缓冲卡死）
                    time.sleep(5)
                    try:
                        v2 = active_video(page)
                        if v2 and v2.get("currentTime", 0) <= cur + 0.5:
                            logger.warning("重播无效，刷新课程页重试")
                            page.reload(wait_until="domcontentloaded")
                            time.sleep(3)
                    except Exception as e:
                        logger.warning("刷新恢复失败: %s", e)
                # 连续 3 次仍不动：强制切下一个片段，避免无限卡在这一段
                if recover_attempts >= 3:
                    logger.warning("连续 %d 次恢复无效，强制跳到下一段", recover_attempts)
                    ui_log("视频反复卡住，已自动跳过该片段")
                    if not self._switch_next(page):
                        return False
                    recover_attempts = 0
                progress_stuck_since = time.time()
                stuck_since = time.time()
                current_video_key = None
                continue

            # 5) 单片段超时保护
            if time.time() - stuck_since > self.cfg.video_timeout_min * 60:
                logger.warning("单个视频超过 %d 分钟未完成，跳过", self.cfg.video_timeout_min)
                if not self._switch_next(page):
                    return False
                stuck_since = time.time()
                progress_stuck_since = time.time()  # 切片段重置进度停滞计时
                current_video_key = None

            time.sleep(self.cfg.poll_interval)

        return True

    def _recover_after_session_dialog(self, page: Page, skip: set[str] | None = None,
                                      timeout: float = 20, reload_wait: float = 8) -> str:
        """处理"您已退出登录，请重新登录"弹窗：点确定 → 等自动刷新 → 定位未 100% 片段。

        页面点确定后会自动刷新并默认从第一个片段播（哪怕它 100%）；
        这里刷新完成后主动切到第一个未完成（<100%）的片段。

        返回：
          "ok"           刷新成功，已切到未完成片段在播
          "all_done"     刷新后列表已全部 100%
          "need_relogin" 刷新后跳到 /login（真掉登录）
          "fail"         刷新后页面空白/异常（超时没有视频列表）
        """
        skip = skip or set()
        # 打标记：刷新后新文档没有这个标记 → 用来确认"确实刷新过了"
        marker = None
        try:
            marker = page.evaluate("() => (window.__dakaReloadMarker = Math.random())")
        except Exception:
            pass

        if not dismiss_session_expired_dialog(page):
            logger.warning("未点到「确定」（弹窗可能已自己消失），继续等页面状态")

        # 等页面自动刷新生效（旧文档被替换：标记消失，或 evaluate 因上下文销毁报错）
        if marker is not None:
            deadline = time.time() + reload_wait
            refreshed = False
            while time.time() < deadline:
                try:
                    cur = page.evaluate("() => window.__dakaReloadMarker")
                except Exception:
                    refreshed = True  # 上下文销毁 = 正在导航/刷新
                    break
                if cur != marker:
                    refreshed = True
                    break
                try:
                    page.wait_for_timeout(200)
                except Exception:
                    time.sleep(0.2)
            if refreshed:
                logger.info("已点【确定】，页面已自动刷新")
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception:
                    pass
            else:
                logger.info("点确定后页面未触发刷新（继续按当前页面处理）")

        # 等右侧片段列表重新出现（刷新渲染 / 网络慢）
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if page.is_closed():
                    logger.warning("刷新后页面被关闭")
                    return "fail"
                url = page.url or ""
            except Exception:
                return "fail"
            if "/login" in url.lower():
                return "need_relogin"
            vids = self._video_list(page)
            if vids:
                break
            try:
                page.wait_for_timeout(500)
            except Exception:
                time.sleep(0.5)
        else:
            logger.warning("点确定后 %.0f 秒内未出现视频列表（页面空白/异常）", timeout)
            return "fail"

        time.sleep(1.5)  # 等列表渲染稳定
        if self._all_done(page):
            return "all_done"
        # 刷新后默认从第一个片段播（哪怕它 100%）→ 切到第一个未完成的片段
        if self.first_unfinished(page, skip=skip):
            logger.info("刷新后已切到未完成片段继续播放")
            return "ok"
        logger.warning("刷新后视频列表存在但无法定位未完成片段")
        return "fail"

    def _check_daily_limit(self, page: Page) -> None:
        """等待/播放期间检测每日时长上限弹窗，命中立即抛异常停止（当天学也无效）。"""
        if has_daily_limit_dialog(page):
            raise DailyLimitError("今日学习时长已达平台上限")

    def _wait_for_video(self, page: Page, seconds: int) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if active_video(page) is not None:
                return True
            self._check_daily_limit(page)  # 每日时长上限
            # 登录态失效弹窗：点确定→刷新；能恢复就继续等，不能则抛出
            if has_session_expired_dialog(page):
                res = self._recover_after_session_dialog(page)
                if res in ("ok", "all_done"):
                    continue
                raise SessionExpiredError("等待视频时弹窗刷新失败", need_login=(res == "need_relogin"))
            # 等待期间也要处理干扰弹窗，避免被挡住而超时
            if has_multi_course_dialog(page):
                handle_multi_course_dialog(page)
                time.sleep(2)
                continue
            if self.checkin.has_dialog(page):
                self.checkin.handle(page)
            time.sleep(1)
        return False

    def _current_item_idx(self, page: Page) -> int | None:
        """右侧列表当前高亮项的索引。"""
        for v in self._video_list(page):
            if v["isCurrent"]:
                return v["idx"]
        return None

    def _item_key(self, page: Page) -> str:
        """当前列表项的唯一标识（索引+标题），用于去重。"""
        for v in self._video_list(page):
            if v["isCurrent"]:
                return f"{v['idx']}:{v['title']}"
        return ""

    def _all_done(self, page: Page) -> bool:
        """右侧列表是否全部 100%。读不到列表时不武断判定。

        签名过期的片段视为"无需学习"（本次不可学），不计入未完成。
        """
        vids = self._video_list(page)
        if not vids:
            return False
        return all(v["pct"] >= 100 or self._is_expired_video(v["title"]) for v in vids)

    def _wait_auto_advance(self, page: Page, old_key: str | None, timeout: int = 40) -> bool:
        """播完后等待页面自己切到下一段。

        判据（任一）：
          1) 右侧列表当前高亮项索引变化
          2) video_key 变化且新视频刚开始播
        等待期间继续处理打卡/多课程弹窗，避免被挡住。
        """
        old_idx = self._current_item_idx(page)
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._check_daily_limit(page)
            try:
                if page.is_closed():
                    return False
            except Exception:
                return False

            if has_session_expired_dialog(page):
                res = self._recover_after_session_dialog(page)
                if res in ("ok", "all_done"):
                    continue
                raise SessionExpiredError("等待自动切换时弹窗刷新失败", need_login=(res == "need_relogin"))
            if has_multi_course_dialog(page):
                handle_multi_course_dialog(page)
                time.sleep(2)
                continue
            if self.checkin.has_dialog(page):
                self.checkin.handle(page)
                time.sleep(1)
                continue

            # 列表已全部 100%（平台进度已上报到位），无需再等
            if self._all_done(page):
                logger.info("列表已全部 100%%，无需等待自动切换")
                return False

            # 判据1：列表当前项变了
            idx = self._current_item_idx(page)
            if idx is not None and old_idx is not None and idx != old_idx:
                logger.info("列表当前项 %s → %s，页面已跳转", old_idx, idx)
                return True

            # 判据2：video 换了且新视频从开头播
            v = active_video(page)
            if v is not None:
                nk = v.get("video_key", "")
                if old_key and nk and nk != old_key:
                    if v["currentTime"] < max(5.0, v["duration"] * 0.5):
                        logger.info("视频源已变化，页面已跳转")
                        return True
            time.sleep(1)
        return False

    def _try_play(self, page: Page) -> None:
        """尝试调用 video.play()（在允许的 frame 内）。"""
        for frame in iter_frames(page):
            try:
                frame.evaluate("() => document.querySelectorAll('video').forEach(v => { if (v.paused) v.play().catch(()=>{}); })")
            except Exception:
                pass

    def _video_list(self, page: Page) -> list[dict]:
        """读取右侧视频列表：索引、进度百分比、是否当前项。

        真实 DOM（实测抓取）：
          <div class="videorevision-catalogue-single on"
               data-studyprogress="300"    ← 不是百分比（秒/学习值），绝不可当进度
               data-progress="0.11">       ← 小数比例 0.11 = 11%
            标题 | 00:43:30 | 11%          ← 文本百分比最可靠
          </div>
        进度来源优先级：文本 XX% > data-progress(小数×100)。
        不使用 data-studyprogress（语义不明，曾被误读为 300%）。
        """
        js = r"""(itemSel) => {
            let items = Array.from(document.querySelectorAll(itemSel))
                .filter(e => e.offsetParent !== null)
                .filter(e => e.classList && e.classList.contains('videorevision-catalogue-single'));
            if (items.length < 2) {
                items = Array.from(document.querySelectorAll('.videorevision-catalogue-single'))
                    .filter(e => e.offsetParent !== null);
            }
            return items.map((e, i) => {
                const cls = (e.className || '').toString();
                const text = (e.innerText || '');
                let pct = null;
                // 1) 优先文本中的百分比
                const m = text.match(/(\d{1,3})\s*%/);
                if (m) {
                    pct = parseFloat(m[1]);
                } else {
                    // 2) 退化：data-progress 可能是 0-1 小数
                    const dp = parseFloat(e.getAttribute('data-progress'));
                    if (!isNaN(dp)) pct = dp <= 1 ? dp * 100 : dp;
                }
                if (pct === null) pct = 0;
                return {
                    idx: i,
                    pct: pct,
                    isCurrent: /(^|\s)(on|active|current|playing)(\s|$)/i.test(cls),
                    title: ((e.querySelector('.videorevision-catalogue-single-name') || e).innerText || '').trim().slice(0, 40)
                };
            });
        }"""
        item_sel = self.cfg.selectors.video_item_css
        for frame in iter_frames(page):
            try:
                result = frame.evaluate(js, item_sel)
                if result and len(result) >= 1:
                    return result
            except Exception:
                continue
        return []

    def _click_video_item(self, page: Page, idx: int) -> bool:
        """点击视频列表中指定索引的项。"""
        item_sel = self.cfg.selectors.video_item_css
        for frame in iter_frames(page):
            try:
                items = frame.locator(item_sel)
                if items.count() <= idx:
                    items = frame.locator(".videorevision-catalogue-single")
                if items.count() <= idx:
                    continue
                target = items.nth(idx)
                if not target.is_visible():
                    continue
                if self.humanizer:
                    self.humanizer.human_click(page, target)
                else:
                    target.click(timeout=5000)
                return True
            except Exception:
                continue
        return False

    def _wait_list_ready(self, page: Page, timeout: int = 15) -> bool:
        """等待右侧视频列表渲染完成（出现 >=1 个列表项）。

        修复：之前课程刚打开 2 秒就读列表，列表还没渲染 → 误判"所有视频均已完成"。
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._check_daily_limit(page)
            # 登录态失效弹窗：点确定→刷新；能恢复就继续等列表，不行则抛出
            if has_session_expired_dialog(page):
                res = self._recover_after_session_dialog(page)
                if res in ("ok", "all_done"):
                    continue
                raise SessionExpiredError("打开课程时弹窗刷新失败", need_login=(res == "need_relogin"))
            # 多课程弹窗可能挡住列表，先处理
            if has_multi_course_dialog(page):
                handle_multi_course_dialog(page)
                time.sleep(2)
                continue
            vids = self._video_list(page)
            if vids:
                logger.info("右侧视频列表已加载（%d 个片段）", len(vids))
                return True
            time.sleep(1)
        logger.warning("等待右侧视频列表超时（%d 秒）", timeout)
        return False

    def first_unfinished(self, page: Page, skip: set[str] | None = None) -> bool:
        """定位并播放列表中第一个未完成（进度<100%）的视频。

        skip：本轮已播完的项（"idx:title"），回头补播时跳过，避免重播同一段。
        返回是否成功点击了一个未完成的视频。
        """
        skip = skip or set()
        vids = self._video_list(page)
        if not vids:
            # 列表为空时不武断判"全部完成"，交给上层继续轮询
            logger.warning("未读取到视频列表项，暂不判断完成状态")
            return False
        unfinished = [
            v for v in vids
            if v["pct"] < 100
            and f"{v['idx']}:{v['title']}" not in skip
            and not self._is_expired_video(v["title"])  # 跳过签名过期片段
        ]
        if not unfinished:
            expired_cnt = sum(1 for v in vids if self._is_expired_video(v["title"]))
            if expired_cnt and expired_cnt == len(vids):
                logger.info("右侧列表所有 %d 个片段签名均过期，无可选视频", len(vids))
            else:
                logger.info("右侧列表所有视频均已 100%%（共 %d 个片段）", len(vids))
            return False
        target = unfinished[0]
        logger.info("定位第一个未完成视频: %s (进度 %.0f%%)", target["title"], target["pct"])
        if target["isCurrent"]:
            return True  # 当前就是它，无需点击
        if self._click_video_item(page, target["idx"]):
            time.sleep(2)
            return True
        return False

    def _switch_next(self, page: Page) -> bool:
        """切换到下一个【未完成】视频片段。

        从当前项之后找第一个进度 <100% 的项；若当前项之后没有，
        再从列表开头找（防止当前项非最后但前面有未完成的）。
        """
        vids = self._video_list(page)
        if not vids:
            # 兜底：无列表信息时尝试"下一集"按钮
            for kw in ("下一集", "下一个视频", "播放下一个", "下一节"):
                if click_text(page, kw):
                    logger.info("点击了【%s】切换下一个视频", kw)
                    time.sleep(2)
                    return True
            return False

        # 当前项索引
        idx = -1
        for v in vids:
            if v["isCurrent"]:
                idx = v["idx"]
                break

        # 从当前项后找第一个未完成（排除签名过期片段）
        for v in vids:
            if v["idx"] > idx and v["pct"] < 100 and not self._is_expired_video(v["title"]):
                logger.info("切换下一个未完成视频: %s (进度 %.0f%%)", v["title"], v["pct"])
                if self._click_video_item(page, v["idx"]):
                    time.sleep(2)
                    return True

        # 回头从列表开头找（排除过期），防止当前项在最后但前面还有可学的
        for v in vids:
            if v["pct"] < 100 and not self._is_expired_video(v["title"]):
                logger.info("回头切换未完成视频: %s (进度 %.0f%%)", v["title"], v["pct"])
                if self._click_video_item(page, v["idx"]):
                    time.sleep(2)
                    return True

        logger.info("当前视频之后没有可学（未完成且签名有效）的片段")
        return False
