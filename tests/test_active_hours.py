"""离线验证：不在允许时段时不启动浏览器、状态写明等待到几点。

用假 Config + 临时状态文件，直接调 Humanizer.wait_until_active（用短轮询后手动放行）。
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study.config import ActiveHours, Config  # noqa: E402
from auto_study.humanize import Humanizer  # noqa: E402
from auto_study.status import read_status  # noqa: E402


def main() -> None:
    now = datetime.now()
    # 构造一个"当前不在时段内"的配置：起始时间 = 现在 + 2 分钟
    soon = (now + timedelta(minutes=2)).strftime("%H:%M")
    cfg = Config()
    cfg.active_hours = [ActiveHours(start=soon, end=(now + timedelta(hours=1)).strftime("%H:%M"))]

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "status.json"
        os.environ["DAKA_STATUS_FILE"] = str(p)
        h = Humanizer(cfg)

        assert h.is_active_time() is False
        at = h.next_active_at()
        assert at == soon, f"next_active_at={at} 应={soon}"
        print(f"下一个允许时段: {at}")

        # 等一个很短周期（check_interval=0.1），期间状态应写入 waiting + 等待原因
        import threading
        t = threading.Thread(target=lambda: h.wait_until_active(check_interval=0.1), daemon=True)
        t.start()
        t.join(timeout=1.0)
        d = read_status(p)
        assert d["state"] == "waiting", d
        assert "休眠等待" in d["message"] and at in d["message"], d
        print("状态写入:", d["state"], "/", d["message"])
        print("=== 时段休眠状态验证通过 ===")

        del os.environ["DAKA_STATUS_FILE"]


if __name__ == "__main__":
    main()
