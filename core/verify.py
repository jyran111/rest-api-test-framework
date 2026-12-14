"""把 YAML 的 expect 描述执行成真实断言（关键字驱动的校验器）。

用例层因此只需要三行：发请求 → verify(case, resp) → 完。
新增一种断言能力，只要在这里加一个分支 + 在 data_loader._ALLOWED_EXPECT 登记键名。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import allure

from core import assertions as a
from core.client import ApiClient
from core.data_loader import Case
from core.exceptions import CaseDataError
from core.models import ApiResponse

#: 默认禁止出现在响应体的内容（异常堆栈/SQL/内部字段泄露）
DEFAULT_LEAK_WORDS = ["traceback", "stack trace", "SELECT ", "jdbc:", "password", "secret"]


@dataclass
class VerifyContext:
    client: ApiClient
    #: 环境级响应时间预算（毫秒），来自 settings.yaml 的 max_elapsed_ms
    max_elapsed_ms: float | None = None
    #: 环境级响应体体积上限（字节），来自 settings.yaml 的 max_response_bytes
    max_response_bytes: int | None = None


@allure.step("按用例期望校验响应")
def verify(case: Case, response: ApiResponse, ctx: VerifyContext | None = None) -> ApiResponse:
    expect = case.expect
    with allure.step(f"执行 {case.id} 的 {len(expect)} 组断言"):
        a.assert_status(response, expect.get("status", 200))

        budget = expect.get("elapsed_ms") or (ctx.max_elapsed_ms if ctx else None)
        if budget:
            a.assert_elapsed(response, float(budget))

        max_bytes = expect.get("max_bytes") or (ctx.max_response_bytes if ctx else None)
        if max_bytes:
            a.assert_max_bytes(response, int(max_bytes))

        if "headers" in expect:
            a.assert_headers(response, expect["headers"])
        if "schema" in expect:
            a.assert_schema(response.json(), expect["schema"])
        if "schema_item" in expect:
            a.assert_schema_items(response.json(), expect["schema_item"])
        if "fields" in expect:
            a.assert_fields(response.json(), expect["fields"])
        if "count" in expect:
            _assert_count(response.json(), expect["count"], case)
        if "error_contains" in expect:
            _assert_error_contains(response, expect["error_contains"], case)
        if "no_leak" in expect:
            words = expect["no_leak"] if isinstance(expect["no_leak"], list) else DEFAULT_LEAK_WORDS
            a.assert_not_contains(response.raw_text, words)
        if "read_back" in expect:
            _read_back(case, response, expect["read_back"], ctx)
    return response


def unknown_check(expect: dict[str, Any]) -> None:
    """供自检脚本使用：确认所有断言键都已实现。"""
    implemented = {
        "status",
        "schema",
        "schema_item",
        "fields",
        "count",
        "headers",
        "max_bytes",
        "error_contains",
        "no_leak",
        "read_back",
        "elapsed_ms",
        "allow_status_only",
    }
    missing = set(expect) - implemented
    if missing:
        raise CaseDataError(f"expect 中的断言键未被 verify 实现：{sorted(missing)}")


# ---------------------------------------------------------------------- 内部
def _assert_count(payload: Any, spec: dict[str, Any], case: Case) -> None:
    try:
        a.assert_count(
            payload,
            equals=spec.get("equals"),
            min=spec.get("min"),
            max=spec.get("max"),
            unique_by=spec.get("unique_by"),
            sorted_by=spec.get("sorted_by"),
        )
    except AssertionError as exc:
        raise AssertionError(case.located(str(exc))) from None


def _assert_error_contains(response: ApiResponse, expected: Any, case: Case) -> None:
    words = expected if isinstance(expected, list) else [expected]
    text = response.raw_text.lower()
    missing = [word for word in words if str(word).lower() not in text]
    with allure.step(f"错误信息应包含 {words}"):
        if missing:
            raise AssertionError(
                case.located(f"错误响应缺少关键字段 {missing}，实际 {response.status_code}：{response.preview(300)}")
            )


def _read_back(case: Case, response: ApiResponse, spec: dict[str, Any], ctx: VerifyContext | None) -> None:
    """回读校验：写操作完成后重新 GET，确认服务端真的持久化了。

    这是区分"接口回了个 201"和"数据确实落库"的关键一步。
    """
    if ctx is None:
        raise CaseDataError(case.located("expect.read_back 需要 VerifyContext（用例要注入 ctx fixture）"))
    body = response.json()
    resource_id = _extract_id(body)
    if resource_id is None:
        # DELETE 一类不回填对象的接口，用用例声明的目标 id 回读
        resource_id = case.params.get("target_id")
    if resource_id is None:
        raise AssertionError(case.located(f"响应体里没有 id、用例也没给 target_id，无法回读：{response.preview(200)}"))

    path = spec["path"].format(id=resource_id)
    read_back = ctx.client.get(path)
    a.assert_status(read_back, spec.get("status", 200))
    if spec.get("schema"):
        a.assert_schema(read_back.json(), spec["schema"])
    if spec.get("fields"):
        a.assert_fields(read_back.json(), spec["fields"])
    if spec.get("equals_response"):
        a.assert_json_equals(read_back.json(), body, ignore=spec.get("ignore", ["id"]))


def _extract_id(body: Any) -> Any:
    if isinstance(body, dict):
        return body.get("id")
    if isinstance(body, list) and body and isinstance(body[0], dict):
        return body[0].get("id")
    return None
