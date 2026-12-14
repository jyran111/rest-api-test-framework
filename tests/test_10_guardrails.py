"""框架护栏与排障能力：这些行为不验证，CI 就会给出误导性的结论。

包含：环境未就绪时的失败方式、单用例请求数上限、新建资源登记、
失败取证日志、以及配置系统的环境切换优先级。
"""

from __future__ import annotations

import allure
import pytest
import requests

from core import config_loader, logger
from core.client import ApiClient


@allure.epic("REST 接口自动化")
@allure.feature("框架护栏")
class TestFailureModes:
    @allure.story("环境未就绪")
    @allure.title("服务不可达时抛连接异常，而不是静默返回空结果")
    @pytest.mark.smoke
    def test_unreachable_service_fails_fast(self):
        dead = ApiClient("http://127.0.0.1:9", retries=0, timeout=1)
        with allure.step("必须是 ConnectionError，而不是 200/空列表——否则用例会假通过"), pytest.raises(
            requests.exceptions.ConnectionError
        ):
            dead.get("/posts")

    @allure.story("请求预算")
    @allure.title("单用例请求数超限立刻失败，防止用例变成攻击脚本")
    @pytest.mark.smoke
    def test_request_budget_is_enforced(self, client, posts, monkeypatch):
        monkeypatch.setattr(client, "max_requests", 2)
        posts.list()
        posts.list()
        with allure.step("第 3 次请求被框架拦下"), pytest.raises(AssertionError, match="请求数已达上限"):
            posts.list()

    @allure.story("资源回收")
    @allure.title("POST 成功的资源被登记，供用例结束后自动回收")
    @pytest.mark.env("mock")
    @pytest.mark.crud
    def test_created_resources_are_registered(self, client, posts, fresh_data):
        baseline = len(posts.list().json())
        created = posts.create(posts.valid_payload(title="待回收文章", body="框架应登记这条资源")).json()

        with allure.step("登记表里有这条新建记录"):
            assert ("posts", created["id"]) in client.created, client.created
        with allure.step("回收动作可用：删除后基线恢复"):
            posts.remove(created["id"])
            assert len(posts.list().json()) == baseline


@allure.epic("REST 接口自动化")
@allure.feature("排障能力")
class TestDiagnostics:
    @allure.story("失败取证")
    @allure.title("内存日志缓冲记录了最近的请求，失败时可直接附到报告")
    @pytest.mark.smoke
    def test_log_buffer_captures_requests(self, posts):
        posts.get(1)
        tail = logger.buffer.tail(30) if logger.buffer else ""
        with allure.step("能看到刚才那次请求的方法、URL 与状态码"):
            assert "/posts/1" in tail, f"日志缓冲未捕获请求：{tail!r}"
            assert "200" in tail, tail

    @allure.story("配置优先级")
    @allure.title("环境切换遵循 --env/TEST_ENV > settings.yaml 的优先级")
    @pytest.mark.smoke
    def test_env_resolution_priority(self, monkeypatch):
        with allure.step("默认读 settings.yaml 的 current"):
            assert config_loader.load()["env"] in config_loader.available_envs()
        with allure.step("显式指定优先"):
            assert config_loader.load("online")["base_url"].startswith("https://jsonplaceholder")
        with allure.step("环境变量 TEST_ENV 生效"):
            monkeypatch.setenv("TEST_ENV", "online")
            assert config_loader.load()["env"] == "online"
        with allure.step("API_BASE_URL 可临时改写地址而不改配置文件"):
            monkeypatch.setenv("API_BASE_URL", "http://127.0.0.1:9999")
            settings = config_loader.load("online")
            assert settings["base_url"] == "http://127.0.0.1:9999"
            assert settings["base_url_overridden"] == "API_BASE_URL"

    @allure.story("配置健壮性")
    @allure.title("未知环境名给出可选清单，而不是 KeyError")
    @pytest.mark.smoke
    def test_unknown_env_lists_options(self):
        with pytest.raises(config_loader.ConfigError, match="未知环境"):
            config_loader.load("not-exists")
