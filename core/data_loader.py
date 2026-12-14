"""数据驱动：把 YAML 用例数据变成 pytest 参数，并在加载阶段做静态校验。

设计要点：
1. 用例数据与用例逻辑分离——新增一条校验只改 YAML，不动 Python；
2. 加载即校验：缺字段、id 重复、只断言状态码、写了未知断言键，都在收集阶段报错，
   而不是跑出一个"绿色但什么也没验"的用例。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from core.exceptions import CaseDataError

ROOT = Path(__file__).resolve().parent.parent
CASE_DIR = ROOT / "tests" / "data"

_SEVERITIES = ("blocker", "critical", "normal", "minor", "trivial")
_ALLOWED_EXPECT = {
    "status",
    "schema",
    "schema_item",
    "fields",
    "count",
    "headers",
    "max_bytes",
    "error_contains",
    "no_leak",
    "elapsed_ms",
    "read_back",
    "allow_status_only",
}


@dataclass
class Case:
    id: str
    title: str
    description: str = ""
    severity: str = "normal"
    feature: str | None = None
    story: str | None = None
    env: str | None = None
    tags: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)
    expect: dict[str, Any] = field(default_factory=dict)
    source: str = ""

    # ---- 便捷视图，避免用例层到处写 dict 取值 ----
    @property
    def status(self) -> int:
        return int(self.expect.get("status", 200))

    @property
    def query(self) -> dict[str, Any] | None:
        return self.params.get("query")

    @property
    def payload(self) -> Any:
        return self.params.get("payload")

    def located(self, message: str) -> str:
        return f"[{self.source}] 用例 {self.id}：{message}"


def load_cases(*names: str) -> list[Case]:
    """按文件名（tests/data 下相对路径）加载并合并用例数据。"""
    cases: list[Case] = []
    seen: dict[str, str] = {}
    for name in names:
        path = Path(name)
        if not path.is_absolute():
            path = CASE_DIR / name
        if not path.exists():
            raise CaseDataError(f"用例数据文件不存在：{path}")
        with path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh)
        if not isinstance(raw, list) or not raw:
            raise CaseDataError(f"{_rel(path)}：顶层必须是非空列表")
        for index, item in enumerate(raw):
            case = _build(item, index, _rel(path))
            if case.id in seen:
                raise CaseDataError(f"用例 id 重复：{case.id}（{seen[case.id]} 与 {_rel(path)}）")
            seen[case.id] = _rel(path)
            cases.append(case)
    return cases


def case_ids(cases: Iterable[Case]) -> list[str]:
    return [case.id for case in cases]


def parametrize_source(case: Case) -> str:
    """把用例数据渲染成可读文本，附到 Allure，便于报告里直接看输入输出。"""
    return json.dumps(
        {"用例号": case.id, "请求": case.params, "期望": case.expect},
        ensure_ascii=False,
        indent=2,
        default=str,
    )


# ---------------------------------------------------------------------- 校验
def _build(item: Any, index: int, source: str) -> Case:
    if not isinstance(item, dict):
        raise CaseDataError(f"{source} 第 {index} 条不是映射：{item!r}")
    unknown = set(item) - {
        "id", "title", "description", "severity", "feature", "story",
        "env", "tags", "params", "expect",
    }
    if unknown:
        raise CaseDataError(f"{source} 第 {index} 条含未知字段 {sorted(unknown)}")
    for required in ("id", "title"):
        if not item.get(required):
            raise CaseDataError(f"{source} 第 {index} 条缺少必填字段 {required}")

    severity = str(item.get("severity", "normal"))
    if severity not in _SEVERITIES:
        raise CaseDataError(f"{source} 用例 {item['id']}：severity={severity!r} 非法，可选 {_SEVERITIES}")

    case = Case(
        id=str(item["id"]),
        title=str(item["title"]),
        description=str(item.get("description", "")).strip(),
        severity=severity,
        feature=item.get("feature"),
        story=item.get("story"),
        env=item.get("env"),
        tags=list(item.get("tags") or []),
        params=dict(item.get("params") or {}),
        expect=dict(item.get("expect") or {}),
        source=source,
    )
    _validate_expect(case)
    return case


def _validate_expect(case: Case) -> None:
    unknown = set(case.expect) - _ALLOWED_EXPECT
    if unknown:
        raise CaseDataError(
            case.located(f"expect 含未知断言键 {sorted(unknown)}。可用：{sorted(_ALLOWED_EXPECT)}")
        )
    if "fields" in case.expect and not isinstance(case.expect["fields"], list):
        raise CaseDataError(case.located("expect.fields 必须是列表"))
    for spec in case.expect.get("fields") or []:
        if not isinstance(spec, dict) or "path" not in spec:
            raise CaseDataError(case.located(f"字段断言必须有 path：{spec!r}"))
        unknown_keys = set(spec) - {"path", "equals", "not_equals", "exists", "regex", "one_of", "type", "contains", "label"}
        if unknown_keys:
            raise CaseDataError(case.located(f"字段断言含未知键 {sorted(unknown_keys)}：{spec!r}"))
    if "count" in case.expect and not isinstance(case.expect["count"], dict):
        raise CaseDataError(case.located("expect.count 必须是映射，如 {min: 1, unique_by: id}"))
    if "headers" in case.expect:
        if not isinstance(case.expect["headers"], dict) or not case.expect["headers"]:
            raise CaseDataError(case.located("expect.headers 必须是非空映射，如 {Content-Type: application/json}"))
        for header_name, rule in case.expect["headers"].items():
            if isinstance(rule, dict):
                bad_keys = set(rule) - {"equals", "contains", "regex", "exists"}
                if bad_keys:
                    raise CaseDataError(case.located(f"响应头 {header_name} 含未知断言键 {sorted(bad_keys)}"))
    if "max_bytes" in case.expect:
        limit = case.expect["max_bytes"]
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise CaseDataError(case.located(f"expect.max_bytes 必须是正整数，实际 {limit!r}"))

    business = set(case.expect) - {"status", "allow_status_only"}
    if not business and not case.expect.get("allow_status_only"):
        raise CaseDataError(
            case.located(
                "只断言了状态码。框架要求至少一条业务断言"
                "（schema / schema_item / fields / count / read_back / no_leak）；"
                "确属健康检查可用 expect.allow_status_only: true 显式放行"
            )
        )


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)
