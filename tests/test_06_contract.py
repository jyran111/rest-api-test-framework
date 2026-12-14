"""契约与稳定性：双环境都跑的一批。

这批只断言"结构、类型、关联关系、可用性与耗时"，不断言具体条数，
因此公共接口的数据量变化不会让 CI 变红；同时它们也覆盖 Mock 环境的实现契约。
"""

from __future__ import annotations

import allure
import pytest

from core import assertions as a
from tests.support import ids, load_shape, run

FILE = "contract.yaml"


@allure.epic("REST 接口自动化")
@allure.feature("契约回归")
class TestContract:
    @pytest.mark.smoke
    @pytest.mark.contract
    @pytest.mark.parametrize("case", load_shape(FILE, "raw"), ids=ids)
    def test_endpoint_contract(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx)

    @pytest.mark.contract
    @pytest.mark.parametrize("case", load_shape(FILE, "list"), ids=ids)
    def test_list_contract(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx)


@allure.epic("REST 接口自动化")
@allure.feature("契约回归")
class TestStability:
    @allure.story("重试策略")
    @allure.title("瞬时 5xx 被客户端重试吸收，第 3 次拿到成功响应")
    @pytest.mark.smoke
    @pytest.mark.env("mock")
    def test_transient_failure_is_retried(self, client, fresh_data):
        response = client.get("/__mock/flaky", params={"fails": 2}, attach=False)
        a.assert_status(response, 200)
        with allure.step("attempts 应等于 1 次首请 + 2 次重试，证明重试真的发生了"):
            assert response.attempts == 3, f"实际发出 {response.attempts} 次请求，重试配置未生效"

    @allure.story("重试策略")
    @allure.title("持续失败时按预算停止重试并如实返回 5xx，不无限重试")
    @pytest.mark.env("mock")
    @pytest.mark.negative
    def test_retry_budget_is_bounded(self, client, fresh_data, settings):
        response = client.get("/__mock/flaky", params={"fails": 99}, attach=False)
        expected_attempts = 1 + int(settings.get("retries", 2))
        a.assert_status(response, 500)
        assert response.attempts == expected_attempts, (
            f"重试次数应为 {expected_attempts}，实际 {response.attempts}：过多会拖垮流水线，过少说明配置没生效"
        )

    @allure.story("响应体积")
    @allure.title("列表接口响应体不超过体积预算")
    @pytest.mark.contract
    def test_response_size_within_budget(self, client, settings):
        response = client.get("/posts")
        a.assert_status(response, 200)
        limit = int(settings.get("max_response_bytes", 524288))
        size = len(response.raw_text.encode("utf-8"))
        with allure.step(f"{response.url} 体积 {size} B，预算 {limit} B"):
            assert size <= limit, f"响应体 {size} B 超出预算 {limit} B，可能引入了全表返回"
