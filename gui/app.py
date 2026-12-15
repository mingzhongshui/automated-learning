"""桌面窗口壳：pywebview 显示状态/日志，学习任务跑在独立子进程。"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

import webview

from auto_study.config import Config, PROJECT_ROOT
from auto_study.logger import logger
from auto_study.status import DEFAULT_STATUS, StatusStore

STATUS_FILE = PROJECT_ROOT / "state" / "status.json"
LOG_FILE = PROJECT_ROOT / "logs" / "study.log"
HTML_FILE = PROJECT_ROOT / "gui" / "index.html"
LOCK_HOST = "127.0.0.1"
LOCK_PORT = 47621

_lock_socket: socket.socket | None = None
_worker: subprocess.Popen | None = None
_worker_lock = threading.Lock()


def acquire_lock() -> bool:
    """单实例锁：同一台机器只允许一个桌面窗口/学习进程。"""
    global _lock_socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((LOCK_HOST, LOCK_PORT))
        s.listen(1)
        _lock_socket = s
        return True
    except OSError:
        s.close()
        return False


def worker_cmd() -> list[str]:
    """开发态跑 main.py；打包态用同一个 exe 的 --worker 参数。"""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--worker"]
    return [sys.executable, str(PROJECT_ROOT / "main.py")]


def start_worker() -> None:
    global _worker
    if os.environ.get("DAKA_NO_WORKER") == "1":
        return  # 冒烟测试用：只验窗口，不启动学习进程
    with _worker_lock:
        if _worker is not None and _worker.poll() is None:
            return
        STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        StatusStore(STATUS_FILE).update(**{**DEFAULT_STATUS, "state": "checking", "message": "正在检查登录态…"})
        env = os.environ.copy()
        env["DAKA_STATUS_FILE"] = str(STATUS_FILE)
        try:
            _worker = subprocess.Popen(worker_cmd(), cwd=str(PROJECT_ROOT), env=env)
        except Exception as e:
            logger.error("启动后台学习进程失败: %s", e)
            StatusStore(STATUS_FILE).update(state="error", message=f"启动学习进程失败：{e}")
            return


def stop_worker() -> None:
    global _worker
    with _worker_lock:
        if _worker is not None and _worker.poll() is None:
            _worker.terminate()
        _worker = None
    StatusStore(STATUS_FILE).update(state="done", message="已停止学习")


class Api:
    def get_status(self) -> dict[str, Any]:
        try:
            data = StatusStore(STATUS_FILE).read()
        except Exception:
            data = dict(DEFAULT_STATUS)
        try:
            data["updated_at"] = int(data.get("updated_at") or 0)
        except Exception:
            pass
        return data

    def get_logs(self, offset: int) -> dict[str, Any]:
        """首次（offset=0）只返回最近 40 行，避免把整个历史日志灌进界面。"""
        try:
            offset = max(0, int(offset))
        except Exception:
            offset = 0
        try:
            if not LOG_FILE.exists():
                return {"text": "", "offset": 0}
            with LOG_FILE.open("rb") as f:
                raw = f.read()
            size = len(raw)
            if offset == 0 or offset > size:
                lines = raw.splitlines(keepends=True)
                tail = b"".join(lines[-40:])
                return {"text": tail.decode("utf-8", errors="replace"), "offset": size}
            return {"text": raw[offset:].decode("utf-8", errors="replace"), "offset": size}
        except Exception:
            return {"text": "", "offset": offset}

    def stop(self) -> None:
        stop_worker()

    def open_login(self) -> None:
        try:
            cfg = Config.load("config.yaml")
            webbrowser.open(cfg.login_url or cfg.entry_url)
        except Exception:
            pass


def on_closing() -> None:
    stop_worker()


def bring_existing_to_front() -> None:
    """重复启动时把已打开的主窗口切到前台（Windows）。"""
    try:
        import ctypes
        u = ctypes.windll.user32
        hwnd = u.FindWindowW(None, "daka · 继续教育学习助手")
        if hwnd:
            u.ShowWindow(hwnd, 9)  # SW_RESTORE
            u.SetForegroundWindow(hwnd)
    except Exception:
        pass


def run() -> None:
    if not acquire_lock():
        # 不弹第二个窗口：把已有窗口切到前台后静默退出
        bring_existing_to_front()
        return

    api = Api()
    window = webview.create_window(
        "daka · 继续教育学习助手",
        url=str(HTML_FILE),
        js_api=api,
        width=960, height=680,
        min_size=(820, 560),
        resizable=True,
    )
    window.events.closing += on_closing
    webview.start(func=start_worker)
