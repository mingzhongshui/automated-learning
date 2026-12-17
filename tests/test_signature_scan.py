"""验证视频签名预检：签名解析、过期判定、课程级跳过、片段级跳过。"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study.signature import (  # noqa: E402
    CourseSignatureExpired,
    CourseSignCheck,
    extract_sign_time,
    project_params_from_url,
)
from auto_study.video import VideoLearner  # noqa: E402


def make_learner():
    from auto_study.checkin import CheckinHandler
    from auto_study.config import Config
    from auto_study.humanize import Humanizer
    cfg = Config.load("config.yaml")
    return VideoLearner(cfg, CheckinHandler(cfg, Humanizer(cfg)), Humanizer(cfg))


def main() -> None:
    # ① 签名时间解析
    assert extract_sign_time("https://x.mp4?t=1797424428&key=abc") == 1797424428
    assert extract_sign_time("https://x.mp4?foo=1") is None
    assert extract_sign_time("https://x.mp4?a=1&t=123&b=2") == 123
    print("① 签名时间解析 ✓")

    # ② 项目参数提取
    p, o = project_params_from_url(
        "https://www.ttcdw.cn/p/uc/myClassroom/1135035564787998720/center/x?orgId=1048741401845014528")
    assert p == "1135035564787998720", p
    assert o == "1048741401845014528", o
    print("② projectId/orgId 提取 ✓")

    # ③ 用真实扫描数据验证过期判定逻辑
    data = json.loads((ROOT/"logs"/"scan_expired_result.json").read_text(encoding="utf-8"))
    now = time.time()
    expired_courses = [c for c in data["courses"] if c.get("all_expired")]
    normal_courses = [c for c in data["courses"] if c.get("total_videos",0)>0 and c.get("expired_videos",0)==0]
    assert expired_courses and normal_courses
    # 过期课程的签名都 < now，正常课程的签名都 > now
    for c in expired_courses:
        for v in c["videos"]:
            assert v["t"] < now, f"过期课签名不应有效: {c['name']}"
    for c in normal_courses:
        for v in c["videos"]:
            assert v["t"] > now, f"正常课签名不应过期: {c['name']}"
    print(f"③ 真实数据判定 ✓（过期{len(expired_courses)}门/正常{len(normal_courses)}门）")

    # ④ 片段级跳过：设置过期片段名后，_is_expired_video 宽松匹配生效
    learner = make_learner()
    learner.expired_video_names = {"学校文化建设的核心功能", "如何推进学校文化建设（上）"}
    assert learner._is_expired_video("学校文化建设的核心功能")
    assert learner._is_expired_video("学校文化建设的核心功能 00:08:04")  # DOM带时长
    assert not learner._is_expired_video("完全无关的片段")
    print("④ 片段名宽松匹配 ✓")

    # ⑤ 全过期异常类型存在且可捕获
    try:
        raise CourseSignatureExpired("测试课程")
    except CourseSignatureExpired:
        pass
    print("⑤ 课程级跳过异常 ✓")
    print("=== 签名预检验证通过 ===")


if __name__ == "__main__":
    main()
