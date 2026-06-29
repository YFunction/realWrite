"""
log_manager.py - 全局日志管理器

记录所有操作：发送/接收的字符串、操作步骤、错误信息。
支持信号通知 UI 更新，同时写入日志文件。
"""

import os
import time
import threading
from datetime import datetime
from typing import Callable, Optional, List


class LogEntry:
    """单条日志"""
    LEVEL_INFO = "INFO"
    LEVEL_SEND = "SEND"
    LEVEL_RECV = "RECV"
    LEVEL_ERROR = "ERROR"
    LEVEL_WARN = "WARN"

    def __init__(self, level: str, message: str, detail: str = ""):
        self.timestamp = datetime.now()
        self.level = level
        self.message = message
        self.detail = detail  # 附加详情（如完整 GCode 行）

    def format_terminal(self) -> str:
        """终端输出格式"""
        ts = self.timestamp.strftime("%H:%M:%S.%f")[:-3]
        tag = f"[{self.level:5s}]"
        line = f"{ts} {tag} {self.message}"
        if self.detail:
            line += f"  |  {self.detail}"
        return line

    def format_ui(self) -> str:
        """UI 显示格式（HTML 富文本）"""
        ts = self.timestamp.strftime("%H:%M:%S.%f")[:-3]
        colors = {
            self.LEVEL_SEND: "#2196F3",
            self.LEVEL_RECV: "#4CAF50",
            self.LEVEL_ERROR: "#F44336",
            self.LEVEL_WARN: "#FF9800",
            self.LEVEL_INFO: "#666666",
        }
        color = colors.get(self.level, "#666")
        tag = f'<span style="color:{color};font-weight:bold">[{self.level:5s}]</span>'
        line = f'<span style="color:#999">{ts}</span> {tag} {self.message}'
        if self.detail:
            line += (
                f' <span style="color:{color};font-family:Consolas;'
                f'font-size:11px">{self.detail}</span>'
            )
        return line


class LogManager:
    """线程安全的日志管理器（单例）"""

    _instance: Optional["LogManager"] = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        self.entries: List[LogEntry] = []
        self._lock = threading.Lock()
        self._callbacks: List[Callable[[LogEntry], None]] = []
        self._log_file: Optional[str] = None
        self._max_entries = 2000

    # ---- 文件 ----

    def set_log_file(self, path: str):
        """设置日志文件路径"""
        self._log_file = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"=== RealWrite Log ===\n")
            f.write(f"Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"{'='*60}\n\n")

    # ---- 订阅 ----

    def subscribe(self, callback: Callable[[LogEntry], None]):
        """订阅日志更新（供 UI 使用）"""
        self._callbacks.append(callback)

    def unsubscribe(self, callback: Callable[[LogEntry], None]):
        """取消订阅"""
        if callback in self._callbacks:
            self._callbacks.remove(callback)

    # ---- 记录 ----

    def _add(self, entry: LogEntry):
        with self._lock:
            self.entries.append(entry)
            if len(self.entries) > self._max_entries:
                self.entries = self.entries[-self._max_entries:]

        # 写文件
        if self._log_file:
            try:
                with open(self._log_file, "a", encoding="utf-8") as f:
                    f.write(entry.format_terminal() + "\n")
            except Exception:
                pass

        # 通知 UI
        for cb in self._callbacks:
            try:
                cb(entry)
            except Exception:
                pass

    def info(self, message: str, detail: str = ""):
        self._add(LogEntry(LogEntry.LEVEL_INFO, message, detail))

    def send(self, message: str, detail: str = ""):
        self._add(LogEntry(LogEntry.LEVEL_SEND, message, detail))

    def recv(self, message: str, detail: str = ""):
        self._add(LogEntry(LogEntry.LEVEL_RECV, message, detail))

    def error(self, message: str, detail: str = ""):
        self._add(LogEntry(LogEntry.LEVEL_ERROR, message, detail))

    def warn(self, message: str, detail: str = ""):
        self._add(LogEntry(LogEntry.LEVEL_WARN, message, detail))

    # ---- 查询 ----

    def get_recent(self, n: int = 50) -> List[LogEntry]:
        with self._lock:
            return list(self.entries[-n:])

    def get_all(self) -> List[LogEntry]:
        with self._lock:
            return list(self.entries)

    def clear(self):
        with self._lock:
            self.entries.clear()


# 全局便捷函数
def log():
    return LogManager()
