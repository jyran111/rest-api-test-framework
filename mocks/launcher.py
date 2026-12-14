"""在本进程内启动/复用 Mock Server。

用线程内嵌 uvicorn 而不是起子进程：省去端口抢占与进程清理问题，
pytest-xdist 并发时也能自动换端口，CI 里不会因为"端口被占用"偶发失败。
"""

from __future__ import annotations

import os
import socket
import threading
import time
from typing import Any

import requests
import uvicorn

from mocks.app import create_app
from mocks.store import MockStore

SIGNATURE = "JSONPlaceholder Mock"


class MockServerError(RuntimeError):
    pass


def _port_open(host: str, port: int, timeout: float = 0.3) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def _is_our_mock(base_url: str) -> bool:
    try:
        return SIGNATURE in requests.get(f"{base_url}/", timeout=1.0).text
    except requests.RequestException:
        return False


class MockServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.host = host
        self.port = port
        self.store = MockStore()
        self.base_url = f"http://{host}:{port}"
        self.reused = False
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    def start(self, *, startup_timeout: float = 20.0) -> str:
        self._plan_port()
        if self.reused:
            self.wait_ready(startup_timeout)
            return self.base_url

        # 端口可能刚被别人占走（bind 与 uvicorn 实际 listen 之间有窗口），失败就换端口重试
        error: BaseException | None = None
        for _ in range(3):
            error = self._spawn(startup_timeout)
            if error is None:
                return self.base_url
            self._use_port(_free_port(self.host))
        raise MockServerError(f"Mock Server 启动失败，最后一次错误：{error!r}")

    def _plan_port(self) -> None:
        """xdist 下每个 worker 必须独占一个 Mock。

        共用实例会让 gw0 的数据复位把 gw1 正在断言的数据一起清掉，
        表现为"串行全绿、并发随机红"——最难查的一类不稳定用例。
        """
        worker = os.getenv("PYTEST_XDIST_WORKER", "")
        if worker.startswith("gw") and worker[2:].isdigit():
            self._use_port(self.port + int(worker[2:]) + 1)
            return
        if _port_open(self.host, self.port) and _is_our_mock(self.base_url):
            self.reused = True

    def _use_port(self, port: int) -> None:
        self.port = port
        self.base_url = f"http://{self.host}:{port}"

    def _spawn(self, startup_timeout: float) -> BaseException | None:
        config = uvicorn.Config(
            create_app(self.store),
            host=self.host,
            port=self.port,
            log_level="error",
            access_log=False,
        )
        self._server = uvicorn.Server(config)
        failure: dict[str, BaseException] = {}

        def runner() -> None:
            try:
                self._server.run()
            except BaseException as exc:  # 线程内的启动错误必须冒泡给主线程，否则只能等到超时
                failure["error"] = exc

        self._thread = threading.Thread(target=runner, name=f"mock-{self.port}", daemon=True)
        self._thread.start()

        deadline = time.monotonic() + startup_timeout
        while time.monotonic() < deadline:
            if "error" in failure:
                return failure["error"]
            if self._server.started and _port_open(self.host, self.port):
                return None
            time.sleep(0.05)
        return MockServerError(f"{self.base_url} 在 {startup_timeout}s 内未就绪")

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        self._server = None

    def wait_ready(self, timeout: float = 10.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        last: Any = None
        while time.monotonic() < deadline:
            try:
                response = requests.get(f"{self.base_url}/__admin/health", timeout=1.0)
                if response.ok:
                    return response.json()
                last = response.text
            except requests.RequestException as exc:
                last = exc.__class__.__name__
            time.sleep(0.1)
        raise MockServerError(f"Mock Server 健康检查失败（{self.base_url}）：{last}")


def _free_port(host: str) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def parse_base_url(base_url: str) -> tuple[str, int]:
    from urllib.parse import urlparse

    parsed = urlparse(base_url)
    if parsed.hostname is None:
        raise MockServerError(f"无法从 base_url 解析主机：{base_url}")
    return parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
