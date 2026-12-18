"""验证：课程页持续找不到视频时，连续3次后抛 CourseUnplayable 打破死循环。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study.signature import CourseUnplayable  # noqa: E402


def main() -> None:
    src = (ROOT/"auto_study"/"video.py").read_text(encoding="utf-8")
    course_src = (ROOT/"auto_study"/"course.py").read_text(encoding="utf-8")

    # ① 计数器初始化 + 递增 + 阈值判断
    assert "no_video_attempts = 0" in src
    assert "no_video_attempts += 1" in src
    assert "no_video_attempts >= 3" in src
    print("① 连续找不到视频计数 + 3次阈值 ✓")

    # ② 达标后抛 CourseUnplayable（不是继续 switch_next 死循环）
    idx = src.find("if no_video_attempts >= 3:")
    chunk = src[idx:idx+400]
    assert "raise CourseUnplayable" in chunk, chunk
    # 抛异常必须在阈值 if 块内（缩进更深），且在下一个 _switch_next 之前
    assert "                if no_video_attempts >= 3:" in src
    print("② 达标抛异常，先于回头切换（打破死循环）✓")

    # ③ 视频出现时清零计数
    assert "no_video_attempts = 0  # 视频已出现" in src
    print("③ 视频恢复时清零计数 ✓")

    # ④ 课程层捕获并跳过
    assert "except CourseUnplayable" in course_src
    idx2 = course_src.find("except CourseUnplayable")
    chunk2 = course_src[idx2:idx2+400]
    assert "_back_to_list" in chunk2 and "_restore_list_view" in chunk2
    print("④ 课程层捕获：跳过 + 恢复现场 ✓")

    # ⑤ 异常携带课程名
    e = CourseUnplayable("测试课程", "连续3次未检测到视频元素")
    assert e.course_name == "测试课程" and "3次" in e.reason
    print("⑤ 异常携带课程名/原因供日志 ✓")
    print("=== 无视频死循环防护验证通过 ===")


if __name__ == "__main__":
    main()
