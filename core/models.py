"""响应对象：把状态码、耗时、响应头、解析后的 body 打包成一个可断言的值对象。

单独定义而不是直接返回 requests.Response，是为了：
1. 用例层不依赖 requests 的具体类型（换成 httpx 也不影响用例）；
2. 统一耗时统计与 JSON 解析失败的报错信息。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from core.exceptions import ResponseNotJson


@dataclass
class ApiResponse:
    method: str
    url: str
    status_code: int
    elapsed_ms: float
    #: 大小写不敏感，headers.get("Allow") 与 headers.get("allow") 都能取到
    headers: Mapping[str, str] = field(default_factory=dict)
    body: Any = None
    raw_text: str = ""
    attempts: int = 1

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    def json(self) -> Any:
        if self.body is None and self.raw_text:
            raise ResponseNotJson(f"{self.method} {self.url} 返回的不是 JSON：{self.preview(200)}")
        return self.body

    def preview(self, limit: int = 500) -> str:
        text = self.raw_text if len(self.raw_text or "") <= limit else (self.raw_text[:limit] + " ...(截断)")
        return text or "<空响应体>"

    def __str__(self) -> str:
        return f"<{self.status_code} {self.elapsed_ms:.0f}ms {self.method} {self.url}>"
