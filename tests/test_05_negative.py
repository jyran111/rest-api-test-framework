"""负向用例：非法入参、错误方法、不存在资源。

结论性设计：线上 JSONPlaceholder 完全不校验输入（POST 任意垃圾都返回 201），
这类用例只能在 Mock 环境跑，所以 YAML 里统一标了 env: mock。
"""

from __future__ import annotations

import allure
import pytest

from tests.support import ids, load_shape, run

FILE = "negative.yaml"


@allure.epic("REST 接口自动化")
@allure.feature("参数校验")
class TestValidation:
    @pytest.mark.negative
    @pytest.mark.parametrize("case", load_shape(FILE, "create"), ids=ids)
    def test_invalid_payload_rejected(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="posts")


@allure.epic("REST 接口自动化")
@allure.feature("异常处理")
class TestRoutingErrors:
    @pytest.mark.negative
    @pytest.mark.parametrize("case", load_shape(FILE, "raw"), ids=ids)
    def test_unsupported_method_or_route(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="posts")

    @allure.story("方法与路由")
    @allure.title("405 响应带 Allow 头，告知调用方可用的方法")
    @pytest.mark.negative
    @pytest.mark.env("mock")
    def test_405_advertises_allowed_methods(self, client):
        from core import assertions as a

        response = client.put("/comments", json={"any": "payload"})
        a.assert_status(response, 405)
        allowed = response.headers.get("Allow", "")
        with allure.step("Allow 头应列出该路由真实支持的方法"):
            assert "GET" in allowed and "POST" in allowed, f"Allow 头缺失或错误：{allowed!r}"
        with allure.step("错误体必须是统一 JSON 结构，便于前端展示"):
            a.assert_schema(response.json(), "error")
