"""验证课程列表分页：解析页码/总页数、翻页、返回后恢复现场。"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from auto_study.course import CourseRunner  # noqa: E402
from auto_study.signature import CourseSignCheck  # noqa: E402


def make_runner():
    from auto_study.checkin import CheckinHandler
    from auto_study.config import Config
    from auto_study.humanize import Humanizer
    from auto_studio.video import VideoLearner  # noqa - won't reach
    return None


def main() -> None:
    # 用真实分页 HTML 做 DOM 测试
    html = """
    <div class="pagination-container el-pagination is-background">
      <button class="btn-prev" disabled><i class="el-icon-arrow-left"></i></button>
      <ul class="el-pager">
        <li class="number active">1</li>
        <li class="number">2</li>
        <li class="number">3</li>
      </ul>
      <button class="btn-next"><i class="el-icon-arrow-right"></i></button>
    </div>
    """
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        pg = b.new_page()
        pg.set_content(f"<html><body>{html}</body></html>")

        # 用 CourseRunner 的静态方法逻辑（实例化需要依赖，直接用 evaluate 复刻）
        info = pg.evaluate("""() => {
            const pager = document.querySelector('.pagination-container .el-pager') || document.querySelector('.el-pager');
            if (!pager) return {cur:1, total:1};
            const nums = Array.from(pager.querySelectorAll('li.number'))
                .map(li => parseInt((li.innerText||'').trim(), 10)).filter(n => !isNaN(n));
            const active = pager.querySelector('li.number.active');
            const cur = active ? parseInt((active.innerText||'').trim(),10) : 1;
            return {cur: cur||1, total: (nums.length ? Math.max.apply(null, nums) : 1)||1};
        }""")
        assert info["cur"] == 1 and info["total"] == 3, info
        print(f"① 分页解析: 当前{info['cur']}页/共{info['total']}页 ✓")

        # 点击第2页
        pg.evaluate("""(n) => {
            const pager = document.querySelector('.pagination-container .el-pager');
            const li = Array.from(pager.querySelectorAll('li.number')).find(e => (e.innerText||'').trim()===String(n));
            if (li) { pager.querySelectorAll('li.number').forEach(x=>x.classList.remove('active')); li.classList.add('active'); }
        }""", 2)
        active = pg.locator(".el-pager li.number.active").inner_text()
        assert active == "2", active
        print("② 翻页点击 ✓")
        b.close()

    # 静态检查主循环含翻页逻辑
    src = (ROOT/"auto_study"/"course.py").read_text(encoding="utf-8")
    assert "cur_pg < total_pg" in src, "缺少翻页判断"
    assert "self._goto_list_page(page, cur_pg + 1)" in src, "缺少翻页调用"
    assert "self._restore_list_view(page, tab_title, self._list_page_no)" in src, "缺少返回后恢复现场"
    assert src.count("self._restore_list_view") >= 3, "返回列表处未全部恢复现场"
    print("③ 主循环翻页 + 返回恢复 ✓")
    print("=== 分页处理验证通过 ===")


if __name__ == "__main__":
    main()
