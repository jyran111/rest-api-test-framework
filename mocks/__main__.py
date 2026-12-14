"""python -m mocks —— 把 Mock 单独起在前台，供手工调接口或容器内使用。

    python -m mocks                                    # http://127.0.0.1:8765
    MOCK_HOST=0.0.0.0 MOCK_PORT=9000 python -m mocks   # 暴露给局域网/容器

与 pytest 内嵌启动的区别：这里数据只在启动时播种一次，改坏了可以用
POST /__admin/reset 复位，GET /__admin/state 查看当前条数。
"""

from __future__ import annotations

import os

import uvicorn

from mocks.app import create_app
from mocks.store import MockStore


def main() -> None:
    host = os.getenv("MOCK_HOST", "127.0.0.1")
    port = int(os.getenv("MOCK_PORT", "8765"))
    uvicorn.run(create_app(MockStore()), host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
