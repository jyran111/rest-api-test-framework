"""接口性能基线采集器：按端点聚合耗时分位数（P50 / P95 / P99）与非 2xx 占比。

通过 ApiClient.observers 零侵入挂载，不干扰用例逻辑；会话结束时可输出终端摘要或
Markdown 基线表，用来发现单接口回归性变慢。
"""

from __future__ import annotations

import math
import re
import threading
from collections import defaultdict
from dataclasses import dataclass
from urllib.parse import urlparse

from core.models import ApiResponse

_NUMERIC_SEGMENT = re.compile(r"/\d+(?=/|$)")


@dataclass(frozen=True)
class EndpointStats:
    method: str
    path: str
    count: int
    errors: int
    min_ms: float
    avg_ms: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float

    @property
    def error_rate(self) -> float:
        return round((self.errors / self.count) * 100, 1) if self.count else 0.0


def normalize_path(url: str) -> str:
    """把具体资源 ID 归一化为 {id}，如 /posts/12/comments → /posts/{id}/comments。"""
    path = urlparse(url).path or "/"
    return _NUMERIC_SEGMENT.sub("/{id}", path)


def percentile(values: list[float], pct: float) -> float:
    """计算指定百分位（0~100），采用线性插值，空列表返回 0.0。"""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 1)
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return round(ordered[low], 1)
    weight = rank - low
    return round(ordered[low] * (1 - weight) + ordered[high] * weight, 1)


class MetricsCollector:
    """线程安全的请求耗时统计器。"""

    def __init__(self, *, ignore_prefixes: tuple[str, ...] = ("/__admin/",)) -> None:
        self._lock = threading.Lock()
        self._ignore_prefixes = ignore_prefixes
        self._samples: dict[tuple[str, str], list[tuple[float, int]]] = defaultdict(list)

    def record(self, response: ApiResponse) -> None:
        path = normalize_path(response.url)
        if any(path.startswith(prefix) for prefix in self._ignore_prefixes):
            return
        with self._lock:
            self._samples[(response.method.upper(), path)].append((float(response.elapsed_ms), response.status_code))

    def total_requests(self) -> int:
        with self._lock:
            return sum(len(items) for items in self._samples.values())

    def summary(self) -> list[EndpointStats]:
        with self._lock:
            snapshot = {key: list(items) for key, items in self._samples.items()}
        rows: list[EndpointStats] = []
        for (method, path), items in snapshot.items():
            latencies = [ms for ms, _ in items]
            errors = sum(1 for _, code in items if code >= 400)
            rows.append(
                EndpointStats(
                    method=method,
                    path=path,
                    count=len(items),
                    errors=errors,
                    min_ms=round(min(latencies), 1),
                    avg_ms=round(sum(latencies) / len(latencies), 1),
                    p50_ms=percentile(latencies, 50),
                    p95_ms=percentile(latencies, 95),
                    p99_ms=percentile(latencies, 99),
                    max_ms=round(max(latencies), 1),
                )
            )
        return sorted(rows, key=lambda item: (-item.p95_ms, -item.count, item.path))

    def to_markdown(self, *, top_n: int | None = None) -> str:
        rows = self.summary()
        if top_n is not None:
            rows = rows[:top_n]
        if not rows:
            return "### 接口性能基线\n\n本次会话未采集到业务接口请求。\n"
        lines = [
            "### 接口性能基线（按 P95 降序）",
            "",
            "| 方法 | 端点 | 次数 | 4xx/5xx | Avg(ms) | P50(ms) | P95(ms) | P99(ms) | Max(ms) |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for row in rows:
            lines.append(
                f"| {row.method} | `{row.path}` | {row.count} | {row.errors} ({row.error_rate:.1f}%) "
                f"| {row.avg_ms:.1f} | {row.p50_ms:.1f} | {row.p95_ms:.1f} | {row.p99_ms:.1f} | {row.max_ms:.1f} |"
            )
        return "\n".join(lines) + "\n"

    def format_terminal(self, *, top_n: int = 8) -> list[str]:
        rows = self.summary()[:top_n]
        if not rows:
            return []
        header = f"  {'方法':<6} {'端点':<28} {'次数':>4} {'P50':>7} {'P95':>7} {'Max':>7} {'非2xx':>6}"
        lines = [header, "  " + "-" * 72]
        for row in rows:
            lines.append(
                f"  {row.method:<6} {row.path:<28} {row.count:>4} "
                f"{row.p50_ms:>6.1f}ms {row.p95_ms:>6.1f}ms {row.max_ms:>6.1f}ms {row.errors:>5}"
            )
        return lines
