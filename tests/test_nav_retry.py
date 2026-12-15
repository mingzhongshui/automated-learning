"""离线单测：_goto_retry 在"导航被页面自身跳转打断"时重试，不直接抛错。"""
import logging
from pathlib import Path

from auto_study.config import Config
from auto_study.logger import logger
from auto_study.navigate import Navigator

ROOT = Path(__file__).resolve().parent.parent
for h in list(logger.handlers):
    if isinstance(h, logging.FileHandler):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
logger.addHandler(logging.FileHandler(str(ROOT / "tests" / "_test.log"), encoding="utf-8"))

ENTRY = "https://www.ttcdw.cn/p/uc/myClassroom/1135035564787998720/center/1135036092828549120?orgId=1"
INTERRUPTED = (
    'Page.goto: Navigation to "' + ENTRY + '" is interrupted by another navigation to '
    '"https://www.ttcdw.cn/h/spec/jxjszhpt/"\nCall log:\n  - navigating...'
)


class FakePage:
    def __init__(self, fails=0, ok_url=None):
        self.fails = fails
        self.calls = 0
        self.url = "https://www.ttcdw.cn/p/uc/thirdLogin/casLogin?x=1"
        self.ok_url = ok_url

    def goto(self, url, wait_until=None, timeout=None):
        self.calls += 1
        if self.calls <= self.fails:
            raise RuntimeError(INTERRUPTED)
        self.url = url

    def wait_for_load_state(self, *a, **k):
        pass

    def is_closed(self):
        return False


def main():
    cfg = Config.load("config.yaml")
    nav = Navigator(cfg)

    # 场景1：前两次被自身跳转打断，第三次成功
    pg = FakePage(fails=2)
    ok = nav._goto_retry(pg, ENTRY, ok_fragment="myClassroom")
    print(f"场景1 打断2次后成功: {ok} calls={pg.calls} (应 True 3)")
    assert ok is True and pg.calls == 3

    # 场景2：一直被自身跳转打断 → 重试耗尽返回 False（不抛异常）
    pg2 = FakePage(fails=99)
    ok2 = nav._goto_retry(pg2, ENTRY, ok_fragment="myClassroom")
    print(f"场景2 始终打断: {ok2} calls={pg2.calls} (应 False 3)")
    assert ok2 is False and pg2.calls == 3

    # 场景3：打断，但页面自己跳到了 myClassroom（无需重试，算成功）
    class SelfNavPage(FakePage):
        def goto(self, url, wait_until=None, timeout=None):
            self.calls += 1
            self.url = ENTRY  # 模拟页面自己最终到了课程列表
            raise RuntimeError(INTERRUPTED)

    pg3 = SelfNavPage()
    ok3 = nav._goto_retry(pg3, ENTRY, ok_fragment="myClassroom")
    print(f"场景3 打断但页面已到目标: {ok3} calls={pg3.calls} (应 True 1)")
    assert ok3 is True and pg3.calls == 1

    print("=== _goto_retry 验证通过 ===")


if __name__ == "__main__":
    main()
