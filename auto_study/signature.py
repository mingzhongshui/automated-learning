"""视频签名预检：批量检测课程的视频源签名是否过期。

背景：平台 lesson 接口返回的视频源 URL 带时效签名（?t=时间戳&key=...），
平台偶尔缓存过期的签名 URL（缓存时长 > 签名有效期），导致播放器拿到过期源
显示"请刷新试试"黑屏。签名过期是平台临时状态，可能几小时后刷新，
因此预检结果只保存在内存（本次运行有效），下次启动重新检测。

lesson 接口是公开的，无需登录态即可请求（实测裸请求 200 返回完整数据）。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

from playwright.sync_api import BrowserContext

from .logger import logger

# lesson 接口模板（公开接口，无需登录）
LESSON_URL = (
    "https://www.ttcdw.cn/p/course/services/course/public/course/lesson/{course_id}"
    "?ddtab=true&projectId={project_id}&orgId={org_id}&type=1&courseType=2"
)
_T_SIGN = re.compile(r"[?&]t=(\d+)")


@dataclass
class SignatureScan:
    """本次运行的预检结果（内存态，不持久化）。"""
    expired_courses: set[str] = field(default_factory=set)       # 全部视频都过期的课程名
    expired_videos: dict[str, set[str]] = field(default_factory=dict)  # 课程名 → 过期视频名集合
    scanned: int = 0                                             # 已扫描课程数
    skipped_courses: int = 0                                     # 本次跳过的课程数

    def is_course_expired(self, name: str) -> bool:
        return (name or "").strip() in self.expired_courses

    def expired_video_names(self, course_name: str) -> set[str]:
        return self.expired_videos.get((course_name or "").strip(), set())


def extract_sign_time(url: str) -> int | None:
    """从视频源 URL 提取签名时间戳 t；无 t 视为永久有效，返回 None。"""
    m = _T_SIGN.search(url or "")
    return int(m.group(1)) if m else None


def project_params_from_url(url: str) -> tuple[str, str]:
    """从课程列表 URL 提取 projectId / orgId，供 lesson 接口使用。"""
    parsed = urlparse(url or "")
    # query 里直接从URL取
    from urllib.parse import parse_qs
    qs = parse_qs(parsed.query)
    project = (qs.get("projectId") or [""])[0]
    org = (qs.get("orgId") or [""])[0]
    # 路径里也常见 /myClassroom/{projectId}/center/...?orgId=...
    if not project:
        m = re.search(r"/myClassroom/(\d+)", parsed.path)
        project = m.group(1) if m else ""
    return project, org


class CourseSignatureExpired(RuntimeError):
    """课程所有视频签名过期，本次应跳过（下次启动重新检测）。"""

    def __init__(self, course_name: str = "", total: int = 0):
        super().__init__(course_name)
        self.course_name = course_name
        self.total = total  # 过期视频数，供日志显示


class CourseUnplayable(RuntimeError):
    """课程页持续找不到可播放视频（源失效/平台异常/黑屏），本次跳过避免死循环。"""

    def __init__(self, course_name: str = "", reason: str = ""):
        super().__init__(course_name)
        self.course_name = course_name
        self.reason = reason


@dataclass
class CourseSignCheck:
    """单门课的签名检查结果。"""
    all_expired: bool = False          # 全部视频签名过期
    expired_names: set[str] = field(default_factory=set)  # 过期视频片段名
    total: int = 0
    expired: int = 0


def check_course_signatures(
    context: BrowserContext,
    course_id: str,
    project_id: str,
    org_id: str,
    now: int | None = None,
) -> CourseSignCheck:
    """检查单门课的签名状态（进入课程页后调用，course_id 从视频页 URL 取）。"""
    now = now or int(time.time())
    result = CourseSignCheck()
    if not course_id:
        return result
    url = LESSON_URL.format(course_id=course_id, project_id=project_id, org_id=org_id)
    try:
        resp = context.request.get(url, timeout=15000)
        data = resp.json()
    except Exception as e:
        logger.warning("签名预检失败(course=%s): %s", course_id, str(e).splitlines()[0][:100])
        return result  # 失败时按"无过期"处理，不影响正常学习
    items = data.get("data", []) if isinstance(data, dict) else []
    for it in items if isinstance(items, list) else []:
        vname = (it.get("name") or "").strip()
        for u in (it.get("urls") or []):
            t = extract_sign_time(u.get("url", ""))
            if t is None:
                continue
            result.total += 1
            if t < now:
                result.expired += 1
                if vname:
                    result.expired_names.add(vname)
    result.all_expired = result.total > 0 and result.expired == result.total
    return result


def scan_course_signatures(
    context: BrowserContext,
    course_ids: list[tuple[str, str]],
    project_id: str,
    org_id: str,
    now: int | None = None,
) -> SignatureScan:
    """批量扫描课程签名。

    course_ids: [(课程名, courseId)]，课程名用于和课程列表 DOM 匹配。
    返回 SignatureScan。任一请求失败只记 warning，不影响其他课程。
    """
    now = now or int(time.time())
    result = SignatureScan()
    for name, cid in course_ids:
        if not cid:
            continue
        url = LESSON_URL.format(course_id=cid, project_id=project_id, org_id=org_id)
        try:
            resp = context.request.get(url, timeout=15000)
            data = resp.json()
        except Exception as e:
            logger.warning("签名预检失败 %s(%s): %s", name, cid, str(e).splitlines()[0][:100])
            continue
        items = data.get("data", []) if isinstance(data, dict) else []
        if not isinstance(items, list) or not items:
            continue

        result.scanned += 1
        total = 0
        expired = 0
        expired_names: set[str] = set()
        for it in items:
            vname = (it.get("name") or "").strip()
            for u in (it.get("urls") or []):
                t = extract_sign_time(u.get("url", ""))
                if t is None:
                    continue  # 无签名 = 永久有效
                total += 1
                if t < now:
                    expired += 1
                    if vname:
                        expired_names.add(vname)
        if expired_names:
            result.expired_videos[name] = expired_names
        if total and expired == total:
            result.expired_courses.add(name)
            logger.info("签名预检：课程[%s] 全部 %d 个视频签名过期，本次跳过", name, total)
        elif expired:
            logger.info("签名预检：课程[%s] %d/%d 个视频签名过期", name, expired, total)
    return result
