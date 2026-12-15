"""离线验证 GUI 状态读写、日志增量读取、worker 命令构造（无需启动窗口/浏览器）。"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study.status import DEFAULT_STATUS, StatusStore, read_status, status_path  # noqa: E402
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

    # 日志增量读取
    log = ROOT / "logs" / "study.log"
    before = log.stat().st_size
    api = Api()
    r1 = api.get_logs(before)
    with log.open("a", encoding="utf-8") as f:
        f.write("[INFO] GUI 测试日志行\n")
    r2 = api.get_logs(r1["offset"])
    assert "GUI 测试日志行" in r2["text"], r2
    assert r2["offset"] > r1["offset"]
    print("日志增量读取 ✓ offset", r1["offset"], "->", r2["offset"])

    r0 = api.get_logs(0)
    assert "GUI 测试日志行" in r0["text"]
    assert r0["offset"] == log.stat().st_size
    assert len(r0["text"].splitlines()) <= 40
    print(f"首次日志只读最近 40 行 ✓（实际 {len(r0['text'].splitlines())} 行）")

    bring_existing_to_front()  # 无窗口时应静默不抛错
    print("重复启动置前函数（无窗口时）无副作用 ✓")

    cmd = worker_cmd()
    assert cmd[0] == sys.executable and cmd[-1].endswith("main.py"), cmd
    print("worker 命令（开发态）:", cmd[-1])

    print("=== GUI 后端验证通过 ===")


if __name__ == "__main__":
    main()
