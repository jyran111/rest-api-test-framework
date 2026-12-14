"""接口对象层（Page Object 的接口版）。

用例层只写业务动作（`posts.list_of_user(1)`），不写 URL、不写 method、不拼参数。
接口路径或参数改名时，只改这一层。
"""

from __future__ import annotations

from typing import Any

import allure

from core.client import ApiClient
from core.models import ApiResponse


class ResourceApi:
    collection: str = ""
    schema: str = ""
    label: str = "资源"

    def __init__(self, client: ApiClient) -> None:
        if not self.collection:
            raise ValueError(f"{type(self).__name__} 必须声明 collection")
        self.client = client

    @property
    def path(self) -> str:
        return f"/{self.collection}"

    def item_path(self, resource_id: Any) -> str:
        return f"{self.path}/{resource_id}"

    # ---- 读 ----
    def list(self, **filters: Any) -> ApiResponse:
        params = {k: v for k, v in filters.items() if v is not None}
        with allure.step(f"查询{self.label}列表 {params or ''}"):
            return self.client.get(self.path, params=params or None)

    def get(self, resource_id: Any) -> ApiResponse:
        with allure.step(f"查询{self.label}详情 id={resource_id}"):
            return self.client.get(self.item_path(resource_id))

    # ---- 写 ----
    def create(self, payload: Any) -> ApiResponse:
        with allure.step(f"新建{self.label}"):
            return self.client.post(self.path, json=payload)

    def replace(self, resource_id: Any, payload: Any) -> ApiResponse:
        with allure.step(f"整体更新{self.label} id={resource_id}"):
            return self.client.put(self.item_path(resource_id), json=payload)

    def update(self, resource_id: Any, payload: Any) -> ApiResponse:
        with allure.step(f"部分更新{self.label} id={resource_id} 字段={list(payload)}"):
            return self.client.patch(self.item_path(resource_id), json=payload)

    def remove(self, resource_id: Any) -> ApiResponse:
        with allure.step(f"删除{self.label} id={resource_id}"):
            return self.client.delete(self.item_path(resource_id))

    # ---- 常用取数（避免用例层反复写 body['id']）----
    def ids(self, response: ApiResponse) -> list[Any]:
        return [item["id"] for item in response.json()]

    def one(self, response: ApiResponse, resource_id: Any) -> dict[str, Any]:
        for item in response.json():
            if item.get("id") == resource_id:
                return item
        raise AssertionError(f"返回列表中不存在 id={resource_id}，实际 ids={self.ids(response)}")
