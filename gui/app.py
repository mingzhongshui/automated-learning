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

import yaml

import webview

from auto_study.config import Config, PROJECT_ROOT
from auto_study.logger import logger
from auto_study.status import DEFAULT_STATUS, StatusStore
from auto_study.uilog import ui_log

APP_TITLE = "江西·互联网+教师培训课程自动学习助手"
STATUS_FILE = PROJECT_ROOT / "state" / "status.json"
LOG_FILE = PROJECT_ROOT / "logs" / "study.log"      # 开发者完整日志
UI_LOG_FILE = PROJECT_ROOT / "logs" / "ui.log"      # 普通用户人话日志
HTML_FILE = PROJECT_ROOT / "gui" / "index.html"

# 日志模式：user（默认，人话）/ all（开发者，完整）
# show_log_switch=false（分享版）：隐藏切换按钮并锁死 user 模式
try:
    _cfg = Config.load(str(PROJECT_ROOT / "config.yaml"))
    _log_mode = str(getattr(getattr(_cfg, "gui", None), "log_mode", "user")).lower()
    _show_log_switch = bool(getattr(getattr(_cfg, "gui", None), "show_log_switch", True))
except Exception:
    _log_mode = "user"
    _show_log_switch = True
if _log_mode not in ("user", "all"):
    _log_mode = "user"
if not _show_log_switch:
    _log_mode = "user"  # 分享版强制人话日志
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


def cleanup_orphan_workers() -> None:
    """清理上次 GUI 异常退出遗留的孤儿 worker（连同其浏览器/WebView2 子进程）。

    拿到单实例锁说明当前没有别的 GUI；此时若 .worker.pid 记录的进程还活着，
    必是上次崩溃遗留的孤儿，它可能干扰新窗口初始化（pywebview 偶发 KeyError: 'master'）。
    """
    pid_file = STATUS_FILE.parent / ".worker.pid"
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except Exception:
        return
    try:
        pid_file.unlink(missing_ok=True)
    except Exception:
        pass
    # 用 taskkill 探测并结束；进程不存在时返回非 0，属正常
    try:
        r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        if r.returncode == 0:
            logger.info("已清理上次遗留的孤儿学习进程 PID=%s", pid)
    except Exception:
        pass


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
            # 记录 worker PID 到独立文件，供下次启动时清理上次崩溃遗留的孤儿
            try:
                (STATUS_FILE.parent / ".worker.pid").write_text(str(_worker.pid), encoding="utf-8")
            except Exception:
                pass
        except Exception as e:
            logger.error("启动后台学习进程失败: %s", e)
            StatusStore(STATUS_FILE).update(state="error", message=f"启动学习进程失败：{e}")
            return


def stop_worker() -> None:
    """停止学习：连同 worker 启动的浏览器子进程一起结束（/T 杀进程树）。"""
    global _worker
    with _worker_lock:
        if _worker is not None and _worker.poll() is None:
            pid = _worker.pid
            try:
                # taskkill /T 连子进程（Playwright 启动的 msedge）一起杀，避免浏览器残留
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            except Exception:
                _worker.terminate()
            try:
                _worker.wait(timeout=5)
            except Exception:
                pass
        _worker = None
    try:
        (STATUS_FILE.parent / ".worker.pid").unlink(missing_ok=True)
    except Exception:
        pass
    # 用 idle 而非 done：done 语义是"全部学完"，idle 表示"已停止，可重新开始"
    StatusStore(STATUS_FILE).update(state="idle", message="已停止学习，可点击【继续学习】")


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
        """按日志模式读取：user=人话日志；all=完整开发日志。首次只读最近 40 行。"""
        try:
            offset = max(0, int(offset))
        except Exception:
            offset = 0
        path = UI_LOG_FILE if _log_mode == "user" else LOG_FILE
        try:
            if not path.exists():
                return {"text": "", "offset": 0}
            raw = path.read_bytes()
            size = len(raw)
            if offset == 0 or offset > size:
                tail = b"".join(raw.splitlines(keepends=True)[-40:])
                return {"text": tail.decode("utf-8", errors="replace"), "offset": size}
            return {"text": raw[offset:].decode("utf-8", errors="replace"), "offset": size}
        except Exception:
            return {"text": "", "offset": offset}

    def get_log_mode(self) -> str:
        return _log_mode

    def get_show_log_switch(self) -> bool:
        return _show_log_switch

    def set_log_mode(self, mode: str) -> str:
        global _log_mode
        if not _show_log_switch:
            return _log_mode  # 分享版：禁止切到开发者模式
        if str(mode).lower() in ("user", "all"):
            _log_mode = str(mode).lower()
        return _log_mode

    # ---------- 设置面板：用户可改的项 ----------
    def get_settings(self) -> dict[str, Any]:
        """读取可配置项目（常用 + 高级 URL），返回扁平 dict 供界面显示。"""
        try:
            cfg = Config.load(str(PROJECT_ROOT / "config.yaml"))
            data = yaml.safe_load((PROJECT_ROOT / "config.yaml").read_text(encoding="utf-8")) or {}
            gui = data.get("gui") or {}
            return {
                "active_hours": [{"start": h.start, "end": h.end} for h in cfg.active_hours],
                "video_timeout_min": cfg.video_timeout_min,
                "login_timeout_sec": cfg.login_timeout_sec,
                "browser_channel": cfg.browser.channel or "msedge",
                "log_mode": str(gui.get("log_mode", "user")),
                # 高级
                "entry_url": cfg.entry_url,
                "login_url": cfg.login_url,
                "home_url": cfg.home_url,
            }
        except Exception as e:
            logger.warning("读取设置失败: %s", e)
            return {}

    def save_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        """保存用户设置到 config.yaml（保留未知字段与注释风格：整篇 YAML 重写）。"""
        global _log_mode
        try:
            path = PROJECT_ROOT / "config.yaml"
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            hours = settings.get("active_hours")
            if isinstance(hours, list):
                clean = []
                for h in hours:
                    if isinstance(h, dict) and h.get("start") and h.get("end"):
                        clean.append({"start": str(h["start"]), "end": str(h["end"])})
                data["active_hours"] = clean
            for key, cast in (("video_timeout_min", int), ("login_timeout_sec", int)):
                if key in settings:
                    try:
                        data[key] = max(1, cast(settings[key]))
                    except Exception:
                        pass
            if "browser_channel" in settings:
                data.setdefault("browser", {})["channel"] = str(settings["browser_channel"] or "msedge")
            if "log_mode" in settings and _show_log_switch:
                mode = str(settings["log_mode"]).lower()
                if mode in ("user", "all"):
                    data.setdefault("gui", {})["log_mode"] = mode
                    _log_mode = mode
            # 高级 URL：只在用户提供非空值时更新
            for key in ("entry_url", "login_url", "home_url"):
                v = settings.get(key)
                if isinstance(v, str) and v.strip().startswith("http"):
                    data[key] = v.strip()
            # 保留注释的增量写：只替换顶层简单标量 / 已知段落，不整篇重写
            import json
            def scalar(v):
                return json.dumps(v, ensure_ascii=False)  # YAML 兼容：字符串带引号，数字不加
            lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
            out, i = [], 0
            scalar_keys = {"video_timeout_min", "login_timeout_sec", "entry_url", "login_url", "home_url"}
            block_keys = {
                "active_hours": data.get("active_hours"),
                "browser": {"channel": (data.get("browser") or {}).get("channel")},
                "gui": {
                    "log_mode": (data.get("gui") or {}).get("log_mode", "user"),
                    "show_log_switch": bool((data.get("gui") or {}).get("show_log_switch", True)),
                },
            }
            while i < len(lines):
                line = lines[i]
                stripped = line.strip()
                key = stripped.split(":", 1)[0].strip() if ":" in stripped else ""
                if key in scalar_keys and not stripped.startswith("#"):
                    out.append(f"{key}: {scalar(data[key])}\n")
                    i += 1
                    continue
                if key in block_keys and not stripped.startswith("#") and line and not line[0].isspace():
                    # 跳过整个原有块（直到下一个顶层 key）
                    block = block_keys[key]
                    if key == "active_hours":
                        if block:
                            out.append("active_hours:\n")
                            for h in block:
                                out.append(f'  - {{start: "{h["start"]}", end: "{h["end"]}"}}\n')
                        else:
                            out.append("active_hours: []\n")
                    else:
                        out.append(f"{key}:\n")
                        for k, v in block.items():
                            out.append(f"  {k}: {scalar(v)}\n")
                    i += 1
                    while i < len(lines) and lines[i].strip() and (lines[i][0].isspace()):
                        i += 1
                    continue
                out.append(line)
                i += 1
            import tempfile
            fd, tmp = tempfile.mkstemp(prefix=".cfg-", suffix=".yaml", dir=str(path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.writelines(out)
            os.replace(tmp, path)
            logger.info("设置已保存: %s", path)
            return {"ok": True, "message": "设置已保存，部分选项下次启动生效"}
        except Exception as e:
            logger.exception("保存设置失败")
            return {"ok": False, "message": f"保存失败：{e}"}

    def stop(self) -> None:
        stop_worker()

    def clear_user_data(self) -> dict[str, Any]:
        """清除本机保存的用户数据：登录态 + 学习状态 + 日志 + pywebview 浏览器缓存。

        用于把程序转交给他人时，避免带上前一个人的登录信息和学习痕迹。
        先停止正在运行的学习进程，避免清完后又被写回。
        """
        removed: list[str] = []
        try:
            stop_worker()  # 若在学习，先停，防止删完又被写回
        except Exception:
            pass
        # ① 登录态 / 状态 / 运行日志（程序目录）
        # 即使 config.yaml 损坏也要能清除，失败则退回默认的 state/auth_state.json
        try:
            cfg = Config.load(str(PROJECT_ROOT / "config.yaml"))
            auth_path = cfg.state_path
        except Exception:
            auth_path = PROJECT_ROOT / "state" / "auth_state.json"
        targets = [
            auth_path,                            # state/auth_state.json（最重要）
            PROJECT_ROOT / "logs" / "study.log",
            PROJECT_ROOT / "logs" / "ui.log",
            PROJECT_ROOT / "state" / ".worker.pid",
        ]
        for p in targets:
            try:
                if p.exists():
                    p.unlink()
                    removed.append(p.name)
            except Exception as e:
                logger.warning("清除失败 %s: %s", p, e)
        # ② pywebview 的 WebView2 缓存（可能残留站点 cookie，虽登录态主要靠 storage_state）
        try:
            import shutil
            cache = Path(os.environ.get("LOCALAPPDATA", "")) / "pywebview"
            if cache.exists():
                shutil.rmtree(cache, ignore_errors=True)
                removed.append("浏览器缓存")
        except Exception:
            pass
        # ③ 重置状态为就绪
        try:
            StatusStore(STATUS_FILE).update(**{**DEFAULT_STATUS, "state": "idle", "message": "已清除用户数据，可重新开始"})
        except Exception:
            pass
        # 不写 ui_log：否则清除后又留一条日志，转交时不干净
        logger.info("已清除用户数据: %s", ", ".join(removed))
        return {"ok": True, "removed": removed, "message": "已清除本机登录态、学习记录和日志，可以安全转交他人"}

    def start(self) -> dict[str, Any]:
        """用户点【开始学习】后才启动浏览器/学习进程。"""
        if _worker is not None and _worker.poll() is None:
            return {"ok": True, "message": "学习任务已在运行"}
        start_worker()
        if _worker is not None and _worker.poll() is None:
            ui_log("已启动学习任务")
            return {"ok": True, "message": "正在启动…"}
        return {"ok": False, "message": "启动失败，请查看日志"}

    def open_login(self) -> None:
        try:
            cfg = Config.load(str(PROJECT_ROOT / "config.yaml"))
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
        hwnd = u.FindWindowW(None, APP_TITLE)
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

    # 清理上次异常退出遗留的孤儿 worker（其父 GUI 已不在）——它们会残留 WebView2/浏览器进程，
    # 干扰新窗口初始化（pywebview 偶发 KeyError: 'master' 的常见诱因）。
    try:
        cleanup_orphan_workers()
    except Exception as e:
        logger.warning("清理孤儿进程失败（忽略）: %s", e)

    # 就绪态：只显示"等待开始"，不启动浏览器
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    StatusStore(STATUS_FILE).update(**{**DEFAULT_STATUS, "state": "idle", "message": "已就绪，请点击【开始学习】"})

    api = Api()
    window = webview.create_window(
        APP_TITLE,
        url=str(HTML_FILE),
        js_api=api,
        width=960, height=680,
        min_size=(820, 560),
        resizable=True,
    )
    window.events.closing += on_closing
    # 不再自动启动学习：窗口先显示就绪页，用户点【开始学习】才启动浏览器
    try:
        webview.start()
    except KeyError as e:
        # pywebview 已知竞态：窗口未完全注册就关闭时，内部 del BrowserView.instances['master'] 抛 KeyError。
        # 多因旧 WebView2 残留进程干扰初始化；不弹 Python 错误框，写日志后安静收尾（重启即恢复）。
        logger.warning("WebView 内部竞态异常（重启即可恢复）: %s", e)
        ui_log(f"窗口启动时遇到短暂冲突，已安全退出；请重新打开工具（{e}）")
    except Exception as e:
        logger.exception("窗口运行异常: %s", e)
        ui_log(f"窗口运行异常，请重新打开工具：{str(e)[:80]}")
