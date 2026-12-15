"""离线验证：config.yaml 语法错误时，worker 写友好 error 状态而不抛 traceback。"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study.status import read_status  # noqa: E402


def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        bad_cfg = td_path / "config.yaml"
        bad_cfg.write_text("mode: single\nactive_hours:[]\n", encoding="utf-8")  # 少空格 → ScannerError
        status = td_path / "status.json"

        env = os.environ.copy()
        env["DAKA_STATUS_FILE"] = str(status)
        # 用真实 exe/dev 入口跑 worker：必须在解析配置前被 desktop.py 捕获
        r = subprocess.run(
            [sys.executable, str(ROOT / "desktop.py"), "--worker", "-c", str(bad_cfg)],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=30,
        )
        print("exit:", r.returncode)
        assert "Traceback" not in r.stderr, r.stderr[:400]
        d = read_status(status)
        print("状态:", d["state"], "|", d["message"])
        assert d["state"] == "error", d
        assert "配置" in d["message"] and "空格" in d["message"], d
        print("=== 配置错误友好提示验证通过 ===")


if __name__ == "__main__":
    main()
