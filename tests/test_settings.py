"""离线验证：GUI 设置读写（时段/超时/浏览器/URL/日志模式）持久化到 config.yaml。"""
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import gui.app as appmod  # noqa: E402

# 把 gui.app 的配置路径指向临时副本，不碰真实 config.yaml
_tmp = tempfile.TemporaryDirectory()
_tcfg = Path(_tmp.name) / "config.yaml"
shutil.copy2(ROOT / "config.yaml", _tcfg)
appmod.PROJECT_ROOT = Path(_tmp.name)

from gui.app import Api  # noqa: E402


def main() -> None:
    api = Api()
    s = api.get_settings()
    print("初始:", s["log_mode"], "| 时段", len(s["active_hours"]), "| 超时", s["video_timeout_min"])
    assert s["log_mode"] == "user"

    r = api.save_settings({
        "active_hours": [{"start": "09:00", "end": "11:30"}],
        "video_timeout_min": 45,
        "login_timeout_sec": 120,
        "browser_channel": "chrome",
        "log_mode": "all",
        "entry_url": "https://example.com/new-course",
    })
    assert r["ok"], r
    assert api.get_log_mode() == "all"

    s2 = api.get_settings()
    print("保存后:", s2["log_mode"], "| 时段", s2["active_hours"], "| 超时", s2["video_timeout_min"])
    assert s2["active_hours"] == [{"start": "09:00", "end": "11:30"}], s2
    assert s2["video_timeout_min"] == 45 and s2["login_timeout_sec"] == 120
    assert s2["browser_channel"] == "chrome"
    assert s2["entry_url"] == "https://example.com/new-course"

    # 文件确实落盘（YAML 合法）
    data = yaml.safe_load(_tcfg.read_text(encoding="utf-8"))
    assert data["gui"]["log_mode"] == "all"
    assert data["active_hours"] == [{"start": "09:00", "end": "11:30"}]

    # 清空时段 = 不限制
    r2 = api.save_settings({"active_hours": []})
    assert r2["ok"] and api.get_settings()["active_hours"] == []
    print("清空时段=不限制 ✓")
    print("=== 设置读写验证通过 ===")


if __name__ == "__main__":
    main()
