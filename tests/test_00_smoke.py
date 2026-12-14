"""框架自检：先确认"尺子没坏"，再谈被测系统的结论。

这批用例失败意味着测试工具或环境有问题（配置错、Mock 起不来、护栏失效），
不应被当成产品缺陷。CI 里排在最前面。
"""

from __future__ import annotations

import allure
import pytest
import yaml

from core import assertions as a
from core.client import ApiClient
from core.data_loader import load_cases
from core.exceptions import CaseDataError, ConfigError
from mocks.store import seed


@allure.epic("REST 接口自动化")
@allure.feature("框架自检")
class TestConnectivity:
    @allure.story("环境可用性")
    @allure.title("文章列表接口可达且结构合法")
    @pytest.mark.smoke
    def test_posts_endpoint_reachable(self, posts, ctx):
        response = posts.list()
        a.assert_status(response, 200)
        a.assert_schema_items(response.json(), "post")
        a.assert_count(response.json(), min=1, unique_by="id", sorted_by="id")
        a.assert_elapsed(response, ctx.max_elapsed_ms or 5000)

    @allure.story("环境可用性")
    @allure.title("Mock 健康探针正常且种子数据与定义一致")
    @pytest.mark.smoke
    @pytest.mark.env("mock")
    def test_mock_matches_seed(self, client, fresh_data):
        # 需要 fresh_data：这条用例断言的是绝对基线，上一条用例留的脏数据会让它失真
        health = client.get("/__admin/health")
        a.assert_status(health, 200)
        a.assert_schema(health.json(), "health")

        state = client.get("/__admin/state").json()
        expected = {name: len(rows) for name, rows in seed().items()}
        with allure.step("数据规模应与种子定义一致（不一致说明有人改了 mock 没同步用例）"):
            assert state["counts"] == expected, f"种子期望 {expected}，实际 {state['counts']}"

    @allure.story("配置系统")
    @allure.title("环境配置能被正确解析且带请求头")
    @pytest.mark.smoke
    def test_settings_resolved(self, settings):
        with allure.step("必填项齐全"):
            for key in ("env", "base_url", "timeout", "retries"):
                assert key in settings, f"配置缺少 {key}"
        with allure.step("鉴权/公共请求头已合并"):
            assert settings["headers"].get("Accept") == "application/json"


@allure.epic("REST 接口自动化")
@allure.feature("框架自检")
class TestGuardrails:
    """框架自身的护栏必须被测试覆盖，否则"看起来严"其实形同虚设。"""

    @allure.story("客户端护栏")
    @allure.title("拒绝非 http(s) 的 base_url")
    @pytest.mark.smoke
    def test_rejects_non_http_base_url(self):
        for bad in ("ftp://example.com", "127.0.0.1:8765", ""):
            with pytest.raises(ConfigError):
                ApiClient(bad)

    @allure.story("客户端护栏")
    @allure.title("拒绝跳出目标主机的绝对地址请求")
    @pytest.mark.smoke
    def test_blocks_cross_host_request(self, client):
        with pytest.raises(ConfigError, match="非目标主机"):
            client.request("GET", "https://example.org/steal-credentials")

    @allure.story("数据校验护栏")
    @allure.title("只断言状态码的用例数据在收集阶段就被拒绝")
    @pytest.mark.smoke
    def test_status_only_case_is_rejected(self, tmp_path):
        path = tmp_path / "lazy.yaml"
        path.write_text(
            yaml.safe_dump([{"id": "X-1", "title": "偷懒用例", "params": {}, "expect": {"status": 200}}],
                           allow_unicode=True),
            encoding="utf-8",
        )
        with pytest.raises(CaseDataError, match="只断言了状态码"):
            load_cases(str(path))

    @allure.story("数据校验护栏")
    @allure.title("expect 拼错的断言键会被拒绝，避免假通过")
    @pytest.mark.smoke
    def test_typo_in_expect_is_rejected(self, tmp_path):
        path = tmp_path / "typo.yaml"
        path.write_text(
            yaml.safe_dump(
                [{"id": "X-2", "title": "拼错键名", "params": {}, "expect": {"field": [{"path": "id"}]}}],
                allow_unicode=True,
            ),
            encoding="utf-8",
        )
        with pytest.raises(CaseDataError, match="未知断言键"):
            load_cases(str(path))

    @allure.story("数据校验护栏")
    @allure.title("用例 id 重复会被拒绝")
    @pytest.mark.smoke
    def test_duplicate_case_id_is_rejected(self, tmp_path):
        path = tmp_path / "dup.yaml"
        path.write_text(
            yaml.safe_dump(
                [
                    {"id": "X-3", "title": "同名", "params": {}, "expect": {"count": {"min": 1}}},
                    {"id": "X-3", "title": "同名", "params": {}, "expect": {"count": {"min": 1}}},
                ],
                allow_unicode=True,
            ),
            encoding="utf-8",
        )
        with pytest.raises(CaseDataError, match="id 重复"):
            load_cases(str(path))

    @allure.story("断言质量")
    @allure.title("断言失败信息包含期望值、实际值与响应预览")
    @pytest.mark.smoke
    def test_failure_message_is_actionable(self, posts):
        from core.models import ApiResponse

        response = ApiResponse(
            method="GET",
            url="http://demo/posts/1",
            status_code=500,
            elapsed_ms=12.3,
            raw_text='{"error":"internal"}',
            body={"error": "internal"},
        )
        with pytest.raises(AssertionError) as excinfo:
            a.assert_status(response, 200)
        message = str(excinfo.value)
        assert "期望 200" in message and "实际 500" in message, message
        assert "http://demo/posts/1" in message, "失败信息必须能定位到具体请求"


@allure.epic("REST 接口自动化")
@allure.feature("框架自检")
class TestFailureTraceDemo:
    @allure.story("失败留痕")
    @allure.title("[自检] 故意失败：验证红灯、附件与告警链路完好")
    @pytest.mark.selfcheck
    def test_deliberate_failure_is_traceable(self, request, client):
        if not request.config.getoption("api_selftest_failure"):
            pytest.skip("只在 --selftest-failure 时执行，用于验证失败留痕链路（CI 演示工作流会开启）")
        response = client.get("/posts/1")
        a.assert_status(response, 200)
        raise AssertionError(
            "这是一条故意制造的失败：断言目标本身是正常的，"
            "用来确认 CI 会红、Allure 会留下请求日志与用例数据附件。"
        )
