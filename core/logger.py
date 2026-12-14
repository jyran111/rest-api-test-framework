"""日志：控制台 + 可选文件 + 内存环形缓冲。

内存缓冲的意义：用例失败时把"这个用例最后发生了什么"（含所有 HTTP 往返）
自动附到 Allure，不用重跑就能定位是断言错了还是接口真的坏了。
"""

from __future__ import annotations

import contextlib
import logging
import os
import sys
from collections import deque

_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)-14s | %(message)s"
_DATEFMT = "%H:%M:%S"
_BUFFER_SIZE = 400


class MemoryLogHandler(logging.Handler):
    """保留最近的日志行，供失败用例取证。"""

    def __init__(self, capacity: int = _BUFFER_SIZE) -> None:
        super().__init__(level=logging.DEBUG)
        self.lines: deque[str] = deque(maxlen=capacity)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.lines.append(self.format(record))
        except Exception:  # 取证不能反过来搞挂测试
            self.handleError(record)

    def tail(self, count: int = 40) -> str:
        return "\n".join(list(self.lines)[-count:])

    def clear(self) -> None:
        self.lines.clear()


buffer: MemoryLogHandler | None = None


def utf8_stdout():
    """Windows 控制台默认不是 UTF-8，中文日志会变成乱码；CI 里统一按 UTF-8 输出。"""
    stream = sys.stdout
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        with contextlib.suppress(ValueError, OSError, AttributeError):
            reconfigure(encoding="utf-8", errors="replace")
    return stream


def setup(level: str | None = None, log_file: str | None = None) -> logging.Logger:
    global buffer
    root = logging.getLogger("apitest")
    if root.handlers:
        return root

    # logger 本身放到 DEBUG，靠 handler 分流：
    # 控制台按 LOG_LEVEL 保持安静，内存缓冲始终留全量细节供失败取证。
    root.setLevel(logging.DEBUG)
    root.propagate = False

    console = logging.StreamHandler(utf8_stdout())
    console.setLevel(getattr(logging, (level or os.getenv("LOG_LEVEL") or "INFO").upper(), logging.INFO))
    console.setFormatter(logging.Formatter(_FORMAT, _DATEFMT))
    root.addHandler(console)

    buffer = MemoryLogHandler()
    buffer.setLevel(logging.DEBUG)
    buffer.setFormatter(logging.Formatter(_FORMAT, _DATEFMT))
    root.addHandler(buffer)

    if log_file:
        handler = logging.FileHandler(log_file, encoding="utf-8")
        handler.setFormatter(logging.Formatter(_FORMAT, _DATEFMT))
        root.addHandler(handler)
    return root


def get(name: str = "apitest") -> logging.Logger:
    """取子 logger；内部调用幂等的 setup()，模块导入顺序不再敏感。"""
    setup()
    return logging.getLogger("apitest" if name == "apitest" else f"apitest.{name}")


get_logger = get
