"""断言库：状态码只是最低要求，重点校验业务字段与响应契约。

所有断言失败都抛出带"上下文"的 AssertionError（期望/实际/路径/响应预览），
不依赖 pytest 的断言重写，因此在辅助模块里也能给出清晰信息。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import allure
from jsonpath_ng import parse as parse_jsonpath
from jsonschema import Draft7Validator

from core.exceptions import SchemaNotFound
from core.models import ApiResponse

_SCHEMA_DIR = Path(__file__).resolve().parent.parent / "data" / "schemas"
_SCHEMA_CACHE: dict[str, dict[str, Any]] = {}
_MISSING = object()

_TYPE_MAP: dict[str, tuple[type, ...]] = {
    "str": (str,),
    "string": (str,),
    "int": (int,),
    "integer": (int,),
    "float": (float,),
    "number": (int, float),
    "bool": (bool,),
    "boolean": (bool,),
    "list": (list,),
    "array": (list,),
    "dict": (dict,),
    "object": (dict,),
    "null": (type(None),),
}


class SchemaValidator:
    """按 data/schemas/*.schema.json 校验结构，并输出可读的错误摘要。"""

    def __init__(self, schema_name: str, schema_dir: Path | None = None) -> None:
        self.schema_name = schema_name
        self.schema = self._load(schema_name, schema_dir or _SCHEMA_DIR)

    @staticmethod
    def _load(schema_name: str, schema_dir: Path) -> dict[str, Any]:
        if schema_name in _SCHEMA_CACHE:
            return _SCHEMA_CACHE[schema_name]
        candidates = [schema_dir / f"{schema_name}.schema.json", schema_dir / f"{schema_name}.json"]
        path = next((c for c in candidates if c.exists()), None)
        if path is None:
            known = sorted(p.stem for p in schema_dir.glob("*.json"))
            raise SchemaNotFound(f"未找到结构契约 {schema_name!r}，已有：{known}")
        with path.open("r", encoding="utf-8") as fh:
            schema = json.load(fh)
        Draft7Validator.check_schema(schema)
        _SCHEMA_CACHE[schema_name] = schema
        return schema

    def errors(self, payload: Any) -> list[str]:
        validator = Draft7Validator(self.schema)
        messages = []
        for err in sorted(validator.iter_errors(payload), key=lambda e: list(e.path))[:8]:
            location = "$." + ".".join(str(p) for p in err.absolute_path) if err.absolute_path else "$"
            messages.append(f"{location}: {err.message}")
        return messages


def assert_status(response: ApiResponse, expected: int) -> None:
    with allure.step(f"状态码应为 {expected}"):
        if response.status_code != expected:
            raise AssertionError(
                f"状态码不符：期望 {expected}，实际 {response.status_code}"
                f"\n  请求：{response.method} {response.url}"
                f"\n  响应：{response.preview(400)}"
            )


def assert_elapsed(response: ApiResponse, max_ms: float) -> None:
    with allure.step(f"响应时间应 ≤ {max_ms}ms"):
        if response.elapsed_ms > max_ms:
            raise AssertionError(f"响应超时风险：{response.url} 实际 {response.elapsed_ms}ms，阈值 {max_ms}ms")


def assert_max_bytes(response: ApiResponse, max_bytes: int) -> None:
    size = len((response.raw_text or "").encode("utf-8"))
    with allure.step(f"响应体大小应 ≤ {max_bytes} B（实际 {size} B）"):
        if size > max_bytes:
            raise AssertionError(
                f"响应体超限：{response.method} {response.url} 实际 {size} B，预算 {max_bytes} B"
            )


def assert_headers(response: ApiResponse, expectations: Mapping[str, Any]) -> None:
    """校验响应头契约（大小写不敏感）。

    值可写字符串（简写，按大小写不敏感子串匹配）或映射（支持 equals/contains/regex/exists）。
    """
    normalized = {str(k).lower(): str(v) for k, v in (response.headers or {}).items()}
    for name, rule in (expectations or {}).items():
        actual = normalized.get(str(name).lower())
        with allure.step(f"响应头 {name} 校验"):
            if isinstance(rule, dict):
                exists = rule.get("exists")
                if exists is False:
                    if actual is not None:
                        raise AssertionError(f"响应头 {name} 不应存在，实际值 {actual!r}")
                    continue
                if actual is None:
                    raise AssertionError(f"响应头缺失：{name}，实际头 {sorted(response.headers)}")
                if "equals" in rule and actual != str(rule["equals"]):
                    raise AssertionError(f"响应头 {name} 取值不符：期望 {rule['equals']!r}，实际 {actual!r}")
                if "contains" in rule and str(rule["contains"]).lower() not in actual.lower():
                    raise AssertionError(f"响应头 {name} 应包含 {rule['contains']!r}，实际 {actual!r}")
                if "regex" in rule and not re.search(str(rule["regex"]), actual):
                    raise AssertionError(f"响应头 {name} 不匹配正则 {rule['regex']!r}，实际 {actual!r}")
            else:
                if actual is None:
                    raise AssertionError(f"响应头缺失：{name}，实际头 {sorted(response.headers)}")
                if str(rule).lower() not in actual.lower():
                    raise AssertionError(f"响应头 {name} 应包含 {rule!r}，实际 {actual!r}")


def assert_schema(payload: Any, schema_name: str) -> None:
    with allure.step(f"响应结构应符合契约 {schema_name}"):
        problems = SchemaValidator(schema_name).errors(payload)
        if problems:
            raise AssertionError(
                f"结构契约校验失败（{schema_name}），共 {len(problems)} 处：\n  - " + "\n  - ".join(problems)
            )


def assert_schema_items(payload: Any, schema_name: str) -> None:
    with allure.step(f"列表每个元素都应符合契约 {schema_name}"):
        if not isinstance(payload, list):
            raise AssertionError(f"期望 JSON 数组，实际是 {type(payload).__name__}")
        validator = SchemaValidator(schema_name)
        failures: list[str] = []
        for index, item in enumerate(payload):
            problems = validator.errors(item)
            if problems:
                failures.append(f"第 {index} 项(id={_id_of(item)}): " + "; ".join(problems))
        if failures:
            raise AssertionError(
                f"{len(failures)}/{len(payload)} 项不符合契约 {schema_name}：\n  - " + "\n  - ".join(failures[:5])
            )


def assert_field(
    source: Any,
    path: str,
    *,
    equals: Any = _MISSING,
    not_equals: Any = _MISSING,
    exists: bool | None = None,
    regex: str | None = None,
    one_of: list[Any] | None = None,
    type_name: str | None = None,
    contains: Any = _MISSING,
) -> None:
    """按 JSONPath 校验单个业务字段。

    path 支持 `$.data.id`、`data.id`、`[*].userId`（对列表每个元素生效）。
    """
    expression = _to_jsonpath(path)
    with allure.step(f"字段 {path} 校验"):
        matches = _query(source, expression)
        if exists is False:
            if matches:
                raise AssertionError(f"字段不应存在：{path}，实际取到 {matches[:3]!r}")
            return
        if not matches:
            raise AssertionError(
                f"字段取不到值：{path}\n  实际结构 keys={_keys_of(source)}\n  预览：{_preview(source)}"
            )
        for index, actual in enumerate(matches):
            label = path if len(matches) == 1 else f"{path}[{index}]"
            _check_one(label, actual, equals, not_equals, regex, one_of, type_name, contains)


def assert_fields(source: Any, expectations: list[dict[str, Any]]) -> None:
    for item in expectations or []:
        spec = dict(item)
        path = spec.pop("path", None)
        if path is None:
            raise AssertionError(f"字段断言缺少 path：{item}")
        spec["type_name"] = spec.pop("type", spec.get("type_name"))
        spec.pop("label", None)
        assert_field(source, path, **spec)


def assert_count(
    payload: Any,
    *,
    equals: int | None = None,
    min: int | None = None,
    max: int | None = None,
    unique_by: str | None = None,
    sorted_by: str | None = None,
) -> None:
    with allure.step("列表数量/唯一性/有序性校验"):
        if not isinstance(payload, list):
            raise AssertionError(f"count 断言要求 JSON 数组，实际是 {type(payload).__name__}")
        size = len(payload)
        if equals is not None and size != equals:
            raise AssertionError(f"元素数量不符：期望 {equals}，实际 {size}（ids={_ids(payload)}）")
        if min is not None and size < min:
            raise AssertionError(f"元素数量过少：期望 ≥{min}，实际 {size}")
        if max is not None and size > max:
            raise AssertionError(f"元素数量过多：期望 ≤{max}，实际 {size}（过滤条件可能未生效）")
        if unique_by:
            values = [_get(item, unique_by) for item in payload]
            dups = [v for v in set(values) if values.count(v) > 1]
            if dups:
                raise AssertionError(f"{unique_by} 存在重复值：{dups}，说明去重或过滤逻辑失效")
        if sorted_by:
            values = [_get(item, sorted_by) for item in payload]
            if any(values[i] > values[i + 1] for i in range(len(values) - 1)):
                raise AssertionError(f"{sorted_by} 未按升序排列，实际序列：{values}")


def assert_subset(items: list[Any], field: str, allowed: set[Any] | list[Any]) -> None:
    with allure.step(f"{field} 必须落在合法集合内"):
        actual = {getattr(i, field, None) if not isinstance(i, dict) else i.get(field) for i in items}
        illegal = actual - set(allowed)
        if illegal:
            raise AssertionError(f"出现非法取值：{sorted(map(str, illegal))}，合法集合：{sorted(map(str, allowed))}")


def assert_not_contains(text: str, forbidden: list[str]) -> None:
    with allure.step("响应体不得包含敏感信息或异常堆栈"):
        leaks = [word for word in forbidden if word.lower() in text.lower()]
        if leaks:
            raise AssertionError(f"响应体泄露了不该出现的内容：{leaks}")


def assert_json_equals(actual: Any, expected: Any, *, ignore: list[str] | None = None) -> None:
    """深度比较，默认忽略服务端生成的字段（id/createdAt 等）。"""
    from deepdiff import DeepDiff

    with allure.step("两次响应应保持一致"):
        diff = DeepDiff(expected, actual, exclude_paths=[f"root['{k}']" for k in (ignore or ["id"])], ignore_order=True)
        if diff:
            raise AssertionError(f"数据不一致：{diff}")


# ---------------------------------------------------------------------- 内部
def _to_jsonpath(path: str) -> str:
    """允许 YAML 里写简洁路径：id / data.id / [*].userId，统一补成合法 JSONPath。"""
    if path.startswith("$"):
        return path
    if path.startswith("["):
        return f"${path}"
    return f"$.{path}"


def _query(source: Any, expression: str) -> list[Any]:
    return [m.value for m in parse_jsonpath(expression).find(source)]


def _check_one(
    label: str,
    actual: Any,
    equals: Any,
    not_equals: Any,
    regex: str | None,
    one_of: list[Any] | None,
    type_name: str | None,
    contains: Any,
) -> None:
    if type_name:
        expected_types = _TYPE_MAP.get(type_name)
        if expected_types is None:
            raise AssertionError(f"未知的类型名 {type_name!r}，可用：{sorted(_TYPE_MAP)}")
        if type(actual) not in expected_types and not (type_name in ("int", "integer") and isinstance(actual, int)):
            raise AssertionError(f"{label} 类型不符：期望 {type_name}，实际 {type(actual).__name__}（值={actual!r}）")
    if equals is not _MISSING and actual != equals:
        raise AssertionError(f"{label} 取值不符：期望 {equals!r}，实际 {actual!r}")
    if not_equals is not _MISSING and actual == not_equals:
        raise AssertionError(f"{label} 不应等于 {not_equals!r}")
    if regex is not None and (not isinstance(actual, str) or not re.search(regex, actual)):
        raise AssertionError(f"{label} 不匹配正则 {regex!r}，实际值 {actual!r}")
    if one_of is not None and actual not in one_of:
        raise AssertionError(f"{label} 不在允许集合内：期望其一 {one_of!r}，实际 {actual!r}")
    if contains is not _MISSING:
        haystack = actual if isinstance(actual, list | tuple | set | dict | str) else str(actual)
        if contains not in haystack:
            raise AssertionError(f"{label} 应包含 {contains!r}，实际 {actual!r}")


def _get(item: Any, key: str) -> Any:
    return item.get(key) if isinstance(item, dict) else getattr(item, key, None)


def _id_of(item: Any) -> Any:
    return _get(item, "id") if isinstance(item, dict) else None


def _ids(payload: list[Any]) -> list[Any]:
    return [_id_of(item) for item in payload if isinstance(item, dict)]


def _keys_of(source: Any) -> list[str]:
    if isinstance(source, dict):
        return list(source)
    if isinstance(source, list) and source and isinstance(source[0], dict):
        return [f"<list:{len(source)}>", *list(source[0])]
    return [type(source).__name__]


def _preview(source: Any, limit: int = 300) -> str:
    text = json.dumps(source, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + " …"


def response_body(response: ApiResponse) -> Any:
    return response.json()
