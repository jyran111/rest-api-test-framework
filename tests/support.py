"""用例层公共工具：加载指定形态的用例数据，并把用例描述成一次真实调用。

保持用例文件极薄：读数据 → 发请求 → 按 expect 断言，三步。
新增一种调用形态（shape）在这里加一个分支，所有资源文件立即复用。
"""

from __future__ import annotations

from collections.abc import Mapping

from apis.base import ResourceApi
from core.client import ApiClient
from core.data_loader import Case, load_cases
from core.exceptions import CaseDataError
from core.models import ApiResponse

#: 已注册的接口对象名，数据文件里的 params.resource 必须落在这里面
KNOWN_RESOURCES = ("posts", "users", "todos", "comments")


def load_shape(filename: str, shape: str) -> list[Case]:
    """从数据文件里挑出某个调用形态的用例集合。

    会先加载整个文件，因此数据格式错误在任何一条用例被收集时就会暴露，
    而不是等到跑某个具体用例才发现 YAML 写错了。
    """
    everything = load_cases(filename)
    picked = [case for case in everything if case.params.get("shape") == shape]
    if not picked:
        raise CaseDataError(f"{filename} 里没有 shape={shape} 的用例")
    unknown = [
        case.id
        for case in everything
        if case.params.get("resource") and case.params["resource"] not in KNOWN_RESOURCES
    ]
    if unknown:
        raise CaseDataError(f"以下用例声明了未注册的接口对象：{unknown}，可用：{KNOWN_RESOURCES}")
    return picked


def ids(case: Case) -> str:
    """pytest parametrize 的 ids 回调：报告与 -k 过滤都用用例号，可读且稳定。"""
    return case.id


def run(
    case: Case,
    client: ApiClient,
    registry: Mapping[str, ResourceApi],
    ctx,
    *,
    resource: str | None = None,
):
    """数据驱动用例的统一执行体：写报告元数据 → 发请求 → 按 expect 断言。"""
    from core.allure_meta import apply as write_case_meta
    from core.verify import verify

    write_case_meta(case)
    response = invoke(case, client, registry, default_resource=resource)
    return verify(case, response, ctx)


def invoke(
    case: Case,
    client: ApiClient,
    registry: Mapping[str, ResourceApi],
    *,
    default_resource: str | None = None,
) -> ApiResponse:
    shape = case.params.get("shape", "raw")
    if shape == "raw":
        request = case.params.get("request")
        if not request:
            raise CaseDataError(f"[{case.source}] 用例 {case.id}：shape=raw 需要 params.request")
        return client.request(**request)

    name = case.params.get("resource") or default_resource
    api = registry.get(name or "")
    if api is None:
        raise CaseDataError(f"[{case.source}] 用例 {case.id}：未知资源 {name!r}")

    if shape == "list":
        return api.list(**(case.query or {}))
    if shape == "detail":
        return api.get(_target(case))
    if shape == "create":
        return api.create(case.payload)
    if shape == "replace":
        return api.replace(_target(case), case.payload)
    if shape == "patch":
        return api.update(_target(case), case.payload)
    if shape == "delete":
        return api.remove(_target(case))
    raise CaseDataError(f"[{case.source}] 用例 {case.id}：未知 shape={shape!r}")


def _target(case: Case):
    if "target_id" not in case.params:
        raise CaseDataError(f"[{case.source}] 用例 {case.id}：该形态需要 params.target_id")
    return case.params["target_id"]
