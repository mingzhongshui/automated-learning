"""集成验证：进入过期课程时预检能拦截并抛 CourseSignatureExpired，不进入学习循环。"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study.signature import (  # noqa: E402
    CourseSignatureExpired,
    check_course_signatures,
)
from auto_study.video import VideoLearner  # noqa: E402


class FakeResp:
    def __init__(self, data): self._data = data
    def json(self): return self._data


class FakeRequest:
    def __init__(self, data): self._data = data; self.calls = []
    def get(self, url, timeout=0): self.calls.append(url); return FakeResp(self._data)


class FakeContext:
    def __init__(self, data): self.request = FakeRequest(data)


class FakePage:
    def __init__(self, url, data):
        self.url = url
        self.context = FakeContext(data)


def make_learner():
    from auto_study.checkin import CheckinHandler
    from auto_study.config import Config
    from auto_study.humanize import Humanizer
    cfg = Config.load("config.yaml")
    return VideoLearner(cfg, CheckinHandler(cfg, Humanizer(cfg)), Humanizer(cfg))


def main() -> None:
    now = int(time.time())
    expired_t = now - 3600
    valid_t = now + 3600

    def lesson_data(t, names):
        return {"success": True, "data": [
            {"name": n, "urls": [{"url": f"https://x.play.bokecc.com/a.mp4?t={t}&key=abc"}]}
            for n in names
        ]}

    # ① 全过期课程 → all_expired=True，expired_names 齐全
    r = check_course_signatures(
        FakeContext(lesson_data(expired_t, ["片段A", "片段B"])),
        "cid1", "proj", "org", now=now)
    assert r.all_expired and r.total == 2 and r.expired == 2
    assert r.expired_names == {"片段A", "片段B"}
    print("① 全过期课程判定 ✓")

    # ② 全有效课程 → all_expired=False，expired_names 空
    r2 = check_course_signatures(
        FakeContext(lesson_data(valid_t, ["片段A", "片段B"])),
        "cid2", "proj", "org", now=now)
    assert not r2.all_expired and r2.expired == 0 and not r2.expired_names
    print("② 全有效课程判定 ✓")

    # ③ 部分过期
    mixed = {"data": [
        {"name": "过期片段", "urls": [{"url": f"https://x.mp4?t={expired_t}"}]},
        {"name": "有效片段", "urls": [{"url": f"https://x.mp4?t={valid_t}"}]},
    ]}
    r3 = check_course_signatures(FakeContext(mixed), "cid3", "proj", "org", now=now)
    assert not r3.all_expired and r3.expired == 1 and r3.expired_names == {"过期片段"}
    print("③ 部分过期判定 ✓")

    # ④ 从视频页URL提取cid + 全过期课程抛异常（完整预检链路）
    learner = make_learner()
    page = FakePage("https://www.ttcdw.cn/p/course/videorevision/v_123456789?ddtab=true",
                    lesson_data(expired_t, ["片段A"]))
    try:
        learner._precheck_signature(page, "测试过期课程")
        raise AssertionError("全过期应抛 CourseSignatureExpired")
    except CourseSignatureExpired as e:
        assert e.course_name == "测试过期课程", e.course_name
        assert e.total == 1, e.total
        print("④ 全过期课程触发 CourseSignatureExpired ✓（携带课程名+数量供日志显示）")
    assert "/lesson/123456789" in page.context.request.calls[0], "应使用URL中的courseId请求lesson"
    print("⑤ 从视频页URL提取courseId请求 ✓")
    print("=== 签名预检集成验证通过 ===")


if __name__ == "__main__":
    main()
