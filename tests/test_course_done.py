"""验证：课程学完后 session_courses[].done 被正确置 true（GUI 显示"完成"标签）。

回归 bug：learn_all_in_course 内部所有 return True 都没写 done，
导致课程明明学完（日志有"右侧列表所有视频均已100%"），GUI 仍显示"学习中"。
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study import status as st  # noqa: E402
from auto_study.video import VideoLearner  # noqa: E402


def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "status.json"
        os.environ["DAKA_STATUS_FILE"] = str(p)
        st._default_store = st.StatusStore(p)

        from auto_study.checkin import CheckinHandler
        from auto_study.config import Config
        from auto_study.humanize import Humanizer
        cfg = Config.load("config.yaml")
        learner = VideoLearner(cfg, CheckinHandler(cfg, Humanizer(cfg)), Humanizer(cfg))

        # 先累计该课程学习时长（done=false）
        st.record_course_time("习近平新时代中国特色社会主义思想的主要内容", "", 1500)
        items = {c["name"]: c for c in st.read_status(p)["session_courses"]}
        assert not items["习近平新时代中国特色社会主义思想的主要内容"]["done"]
        print("① 学习中 done=false ✓")

        # 模拟内部实现判定"课程学完"返回 True
        learner._learn_all_in_course_impl = lambda page, course_name="": True  # type: ignore[method-assign]
        ok = learner.learn_all_in_course(object(), "习近平新时代中国特色社会主义思想的主要内容")
        assert ok is True
        items = {c["name"]: c for c in st.read_status(p)["session_courses"]}
        hit = items["习近平新时代中国特色社会主义思想的主要内容"]
        print("② 学完后状态:", hit)
        assert hit["done"] is True, "学完后 done 应为 true"
        assert hit["seconds"] == 1500, "标记完成时不应改变累计时长"
        print("② 学完后 done=true 且时长不变 ✓")

        # 反向：未学完（返回 False）不应标记 done
        st.record_course_time("未学完的课程", "", 300)
        learner._learn_all_in_course_impl = lambda page, course_name="": False  # type: ignore[method-assign]
        learner.learn_all_in_course(object(), "未学完的课程")
        items = {c["name"]: c for c in st.read_status(p)["session_courses"]}
        assert not items["未学完的课程"]["done"]
        print("③ 未学完不标记 done ✓")

        del os.environ["DAKA_STATUS_FILE"]
    print("=== 课程完成标记验证通过 ===")


if __name__ == "__main__":
    main()
