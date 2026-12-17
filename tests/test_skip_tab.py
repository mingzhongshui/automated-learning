"""验证：签名过期跳过后会恢复列表现场（分类+页码），否则漏掉其余课程。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> None:
    src = (ROOT/"auto_study"/"course.py").read_text(encoding="utf-8")

    # 签名过期分支：_back_to_list 后必须恢复现场
    key = "ui_log(f\"跳过课程【{skipped_name}】"
    idx = src.find(key)
    assert idx > 0, "未找到签名过期分支"
    chunk = src[idx:idx+700]
    assert "_back_to_list(page, learn_page)" in chunk
    assert "_restore_list_view(page, tab_title, self._list_page_no)" in chunk, \
        f"签名过期分支缺少恢复现场: {chunk}"
    print("① 签名过期分支含 _back_to_list + 恢复现场 ✓")

    # 顺序：先返回列表再恢复
    pos_back = chunk.find("_back_to_list")
    pos_restore = chunk.find("_restore_list_view")
    assert pos_back < pos_restore, "必须先返回列表再恢复现场"
    print("② 顺序正确：先返回列表再恢复现场 ✓")

    # 恢复函数本身：切分类 + 翻页
    restore_fn = src[src.find("def _restore_list_view"):src.find("def _close_old_lesson_pages")]
    assert "_switch_tab" in restore_fn and "_goto_list_page" in restore_fn, \
        "恢复现场应同时切分类和翻页"
    print("③ 恢复现场 = 切回分类 + 翻回原页码 ✓")

    # 三处返回列表都恢复现场
    assert src.count("self._restore_list_view(page, tab_title, self._list_page_no)") >= 3
    print("④ 签名跳过/异常恢复/正常学完 三处均恢复现场 ✓")

    assert "visited.discard(vkey)" not in chunk, "签名跳过不应重试同一门课"
    print("⑤ 跳过的课程不重复进入 ✓")
    print("=== 签名跳过现场恢复验证通过 ===")


if __name__ == "__main__":
    main()
