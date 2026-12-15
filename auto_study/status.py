"""GUI 状态文件：学习进程写，桌面窗口读（CLI 默认不启用，不影响现有测试）。

启用方式：环境变量 DAKA_STATUS_FILE 指向 JSON 路径（desktop 启动 worker 时自动设置）。
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

ENV_STATUS_FILE = "DAKA_STATUS_FILE"

DEFAULT_STATUS: dict[str, Any] = {
    "state": "checking",       # checking / learning / waiting_login / done / error
    "message": "正在检查登录态…",
    "course": "",
    "category": "",
    "segment": "",
    "pct": 0,
    "remaining": "",
    "categories": [],          # [{name, status}] status: done / learning / pending
    "session_courses": [],     # [{name, category, seconds, done}] 本次运行学习过的课程与累计时长
    "login_deadline": 0,       # unix 秒；waiting_login 时用于倒计时
    "updated_at": 0,
}


def status_path() -> Path | None:
    raw = os.environ.get(ENV_STATUS_FILE, "").strip()
    return Path(raw) if raw else None


class StatusStore:
    """轻量状态写入器：未设置 DAKA_STATUS_FILE 时全部方法为空操作。"""

    def __init__(self, path: Path | None = None):
        self.path = path if path is not None else status_path()

    @property
    def enabled(self) -> bool:
        return self.path is not None

    def _target(self) -> Path | None:
        """path 未显式指定时，每次读取环境变量（避免单例在 import 时锁定旧路径）。"""
        return self.path if self.path is not None else status_path()

    def read(self) -> dict[str, Any]:
        target = self._target()
        if target is None:
            return dict(DEFAULT_STATUS)
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {**DEFAULT_STATUS, **data}
        except Exception:
            pass
        return dict(DEFAULT_STATUS)

    def update(self, **fields: Any) -> None:
        target = self._target()
        if target is None:
            return
        data = self.read()
        data.update(fields)
        data["updated_at"] = time.time()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            # 原子写：避免 GUI 读到半截 JSON
            fd, tmp = tempfile.mkstemp(prefix=".status-", suffix=".json", dir=str(target.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
                os.replace(tmp, target)
            except Exception:
                try:
                    os.unlink(tmp)
                except Exception:
                    pass
                raise
        except Exception:
            pass  # 状态写入失败绝不会影响学习主流程


def read_status(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {**DEFAULT_STATUS, **data} if isinstance(data, dict) else dict(DEFAULT_STATUS)
    except Exception:
        return dict(DEFAULT_STATUS)


_default_store = StatusStore()


def update_status(**fields: Any) -> None:
    """全局状态埋点（未启用 DAKA_STATUS_FILE 时无任何副作用）。"""
    _default_store.update(**fields)


def record_course_time(name: str, category: str, delta_seconds: int, done: bool = False) -> None:
    """累加某门课在本次运行中的学习时长（秒）；GUI 用它显示课程清单与累计学时。"""
    store = _default_store
    if store._target() is None:
        return
    data = store.read()
    items = list(data.get("session_courses") or [])
    hit = None
    for it in items:
        if it.get("name") == name:
            hit = it
            break
    if hit is None:
        hit = {"name": name, "category": category or "", "seconds": 0, "done": False}
        items.append(hit)
    if category:
        hit["category"] = category
    hit["seconds"] = int(hit.get("seconds") or 0) + int(delta_seconds)
    if done:
        hit["done"] = True
    store.update(session_courses=items)
