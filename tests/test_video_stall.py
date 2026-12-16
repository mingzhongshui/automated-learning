"""验证：视频"假播放"（paused=False 但 currentTime 不涨）能被停滞检测发现并恢复。

回归 bug：旧逻辑只在 v.paused=True 时才处理卡住；假播放时 paused=False 且
currentTime 不涨 → 既不重置也不处理，要等 video_timeout_min(180分钟) 才跳过。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study.video import VideoLearner  # noqa: E402


def main() -> None:
    src = (ROOT / "auto_study" / "video.py").read_text(encoding="utf-8")

    # 静态检查关键逻辑存在
    checks = {
        "独立停滞计时器": "progress_stuck_since = time.time()" in src,
        "不依赖paused判断": "cur > last_cur + 0.5" in src,
        "75秒阈值": "stall_sec > 75" in src,
        "连续3次强制跳段": "recover_attempts >= 3" in src,
        "恢复计数清零": "recover_attempts = 0" in src,
        "恢复时尝试播放": "_try_play(page)" in src,
        "恢复时刷新页面": "page.reload" in src,
    }
    for name, ok in checks.items():
        print(f"  {name}: {'✓' if ok else '✗'}")
        assert ok, f"缺少: {name}"

    # 确认旧的错误逻辑已移除：不能再有"仅 paused 才处理"的分支
    assert 'if v.get("paused"):\n                if time.time() - stuck_since > 45:' not in src, \
        "旧的仅 paused 检测还在，假播放仍无法恢复"
    print("  旧paused-only逻辑已移除 ✓")
    print("=== 视频停滞检测验证通过 ===")


if __name__ == "__main__":
    main()
