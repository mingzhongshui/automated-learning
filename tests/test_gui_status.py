"""离线验证 GUI 状态读写、日志增量读取、worker 命令构造（无需启动窗口/浏览器）。"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study.status import DEFAULT_STATUS, StatusStore, read_status, record_course_time, status_path  # noqa: E402
from auto_study.uilog import UI_LOG as UI_LOG_FILE, ui_log  # noqa: E402
from gui.app import Api, bring_existing_to_front, worker_cmd  # noqa: E402


def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "status.json"
        os.environ["DAKA_STATUS_FILE"] = str(p)
        assert status_path() == p

        store = StatusStore()
        store.update(state="checking", message="正在检查登录态…")
        assert read_status(p)["state"] == "checking"

        store.update(state="waiting_login", login_deadline=12345, course="课程A")
        d = read_status(p)
        assert d["state"] == "waiting_login" and d["login_deadline"] == 12345 and d["course"] == "课程A"
        assert d["message"] == "正在检查登录态…", "未覆盖字段应保留"
        print("状态文件读写 + 字段合并 ✓")

        # 原子写：文件始终是合法 JSON
        import json
        json.loads(p.read_text(encoding="utf-8"))
        print("状态文件为合法 JSON ✓")

        del os.environ["DAKA_STATUS_FILE"]
        assert status_path() is None
        StatusStore().update(state="learning")  # 未启用时应无副作用（不抛错）
        print("CLI 未启用状态文件时无副作用 ✓")

    # 人话日志格式：只有时间 + 大白话，不带 [INFO] 等技术前缀
    ui_log("这是一条人话日志")
    last = UI_LOG_FILE.read_text(encoding="utf-8").splitlines()[-1]
    assert "[INFO]" not in last and "这是一条人话日志" in last, last
    print("人话日志无 [INFO] 前缀 ✓ :", last)

    # 日志增量读取：API 默认读 ui.log（人话日志）
    api = Api()
    assert api.get_log_mode() == "user", api.get_log_mode()
    log = UI_LOG_FILE
    before = log.stat().st_size if log.exists() else 0
    r1 = api.get_logs(before)
    with log.open("a", encoding="utf-8") as f:
        f.write("GUI 测试日志行\n")
    r2 = api.get_logs(r1["offset"])
    assert "GUI 测试日志行" in r2["text"], r2
    assert r2["offset"] > r1["offset"]
    print("人话日志增量读取 ✓ offset", r1["offset"], "->", r2["offset"])

    # 开发者模式：读完整 study.log
    assert api.set_log_mode("all") == "all"
    r3 = api.get_logs(0)
    assert len(r3["text"].splitlines()) <= 40
    print("开发者模式日志读取 ✓（最多 40 行）")
    api.set_log_mode("user")

    r0 = api.get_logs(0)
    assert "GUI 测试日志行" in r0["text"]
    assert r0["offset"] == log.stat().st_size
    assert len(r0["text"].splitlines()) <= 40
    print(f"首次日志只读最近 40 行 ✓（实际 {len(r0['text'].splitlines())} 行）")

    # 课程时长累加
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "status.json"
        os.environ["DAKA_STATUS_FILE"] = str(p)
        record_course_time("课程A", "人工智能课", 600)
        record_course_time("课程A", "人工智能课", 300)
        record_course_time("课程B", "专业课", 120, done=True)
        d = read_status(p)
        items = {c["name"]: c for c in d["session_courses"]}
        assert items["课程A"]["seconds"] == 900 and not items["课程A"]["done"], items
        assert items["课程B"]["seconds"] == 120 and items["课程B"]["done"], items
        print("本次课程时长累计 ✓ 课程A=900秒 课程B=120秒(完成)")
        del os.environ["DAKA_STATUS_FILE"]

    bring_existing_to_front()  # 无窗口时应静默不抛错
    print("重复启动置前函数（无窗口时）无副作用 ✓")

    cmd = worker_cmd()
    assert cmd[0] == sys.executable and cmd[-1].endswith("main.py"), cmd
    print("worker 命令（开发态）:", cmd[-1])

    print("=== GUI 后端验证通过 ===")


if __name__ == "__main__":
    main()
