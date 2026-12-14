"""pytest 全局装配：环境选择、Mock 生命周期、fixture 注入、失败取证。

约定：
- 用例层不自己造 HTTP 客户端，一律用 client / posts / users / todos / comments fixture；
- 环境由 --env（或 TEST_ENV）决定，写入类用例靠 YAML 里的 env 字段自动跳过不匹配环境；
- 用例结束后框架自动回收该用例 POST 出来的资源，避免脏数据堆积。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import allure
import pytest

from apis.auth_api import AuthApi
from apis.comment_api import CommentApi
from apis.post_api import PostApi
from apis.todo_api import TodoApi
from apis.user_api import UserApi
from core import allure_meta, config_loader, logger
from core.client import ApiClient
from core.data_loader import Case
from core.metrics import MetricsCollector
from core.verify import VerifyContext
from mocks.launcher import MockServer, parse_base_url

SETTINGS_ATTR = "apitest_settings"
METRICS_ATTR = "apitest_metrics"


# --------------------------------------------------------------------- 命令行
def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("接口自动化", "api test framework options")
    group.addoption("--env", dest="api_env", default=None, help="环境名，默认取 TEST_ENV 或 settings.yaml 的 current")
    group.addoption("--base-url", dest="api_base_url", default=None, help="临时覆盖接口地址（不修改配置文件）")
    group.addoption("--feature", dest="api_feature", default=None, help="只跑指定 Feature 的用例，如 文章")
    group.addoption(
        "--keep-data",
        dest="api_keep_data",
        action="store_true",
        help="跳过用例前的数据复位，用于复现脏数据/顺序依赖问题",
    )
    group.addoption(
        "--selftest-failure",
        dest="api_selftest_failure",
        action="store_true",
        help="额外执行一条故意失败的用例，用来验证失败留痕与 CI 告警链路是否完好",
    )
    group.addoption(
        "--perf-report",
        dest="api_perf_report",
        default=None,
        help="将本次会话的接口耗时基线表（P50/P95/P99）保存为 Markdown 文件",
    )


def pytest_configure(config: pytest.Config) -> None:
    setattr(config, SETTINGS_ATTR, _resolve_settings(config))
    setattr(config, METRICS_ATTR, MetricsCollector())
    allure_dir = getattr(config.option, "allure_report_dir", None)
    if allure_dir:
        allure_meta.write_environment(allure_dir, getattr(config, SETTINGS_ATTR))


def pytest_report_header(config: pytest.Config) -> str:
    settings = _resolve_settings(config)
    return f"[接口自动化] {config_loader.describe(settings)}"


def _resolve_settings(config: pytest.Config) -> dict[str, Any]:
    existing = getattr(config, SETTINGS_ATTR, None)
    if existing:
        return existing
    settings = config_loader.load(config.getoption("api_env"))
    override = config.getoption("api_base_url")
    if override:
        settings["base_url"] = override.rstrip("/")
        settings["base_url_overridden"] = "--base-url"
    return settings


# ------------------------------------------------------------------ 收集期控制
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    settings = _resolve_settings(config)
    current_env = settings["env"]
    feature_filter = config.getoption("api_feature")

    for item in items:
        required_env = _required_env(item)
        if required_env and required_env != current_env:
            item.add_marker(
                pytest.mark.skip(reason=f"该用例依赖 {required_env} 环境的数据可控性，当前环境为 {current_env}")
            )
        if feature_filter:
            features = _features(item)
            if features and feature_filter not in " ".join(sorted(features)):
                item.add_marker(pytest.mark.skip(reason=f"Feature={sorted(features)} 不匹配 --feature={feature_filter}"))


def _features(item: pytest.Item) -> set[str]:
    features = {str(arg) for mark in item.iter_markers("feature") for arg in mark.args}
    case = _case_of(item)
    if case and case.feature:
        features.add(case.feature)
    return features


def _required_env(item: pytest.Item) -> str | None:
    marker = item.get_closest_marker("env")
    if marker and marker.args:
        return str(marker.args[0])
    case = _case_of(item)
    return case.env if case else None


def _case_of(item: pytest.Item) -> Case | None:
    callspec = getattr(item, "callspec", None)
    if not callspec:
        return None
    for value in callspec.params.values():
        if isinstance(value, Case):
            return value
    return None


# -------------------------------------------------------------------- 失败取证
@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    outcome = yield
    report = outcome.get_result()
    if report.when == "call" and report.failed:
        tail = logger.buffer.tail(60) if logger.buffer else "<日志缓冲未初始化>"
        allure.attach(tail, name="失败前 60 行接口日志", attachment_type=allure.attachment_type.TEXT)
        report.sections.append(("接口日志（失败前 60 行）", tail))


def pytest_terminal_summary(terminalreporter, exitstatus: int, config: pytest.Config) -> None:
    collector: MetricsCollector | None = getattr(config, METRICS_ATTR, None)
    if collector is None or collector.total_requests() == 0:
        return
    lines = collector.format_terminal(top_n=8)
    if lines:
        terminalreporter.section("接口性能基线（Top 8 by P95）", sep="-")
        for line in lines:
            terminalreporter.write_line(line)
    report_path = config.getoption("api_perf_report")
    if report_path:
        target = Path(report_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(collector.to_markdown(), encoding="utf-8")


# --------------------------------------------------------------------- fixtures
@pytest.fixture(scope="session")
def settings(pytestconfig: pytest.Config) -> dict[str, Any]:
    return _resolve_settings(pytestconfig)


@pytest.fixture(scope="session")
def mock_server(settings: dict[str, Any]):
    """内嵌启动 Mock；已有人起的实例则直接复用。"""
    if not settings.get("start_local_mock"):
        yield None
        return
    host, port = parse_base_url(settings["base_url"])
    server = MockServer(host=host, port=port)
    base_url = server.start()
    server.wait_ready()
    settings["base_url"] = base_url
    settings["mock_in_process"] = not server.reused
    logger.get("mock").info("Mock Server 就绪：%s（复用已有实例=%s）", base_url, server.reused)
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture(scope="session")
def client(pytestconfig: pytest.Config, settings: dict[str, Any], mock_server) -> ApiClient:
    api = ApiClient(
        settings["base_url"],
        headers=settings.get("headers"),
        timeout=float(settings.get("timeout", 10)),
        retries=int(settings.get("retries", 2)),
        backoff_factor=float(settings.get("backoff_factor", 0.3)),
    )
    collector: MetricsCollector | None = getattr(pytestconfig, METRICS_ATTR, None)
    if collector is not None:
        api.observers.append(collector.record)
    budget = os.getenv("MAX_HTTP_REQUESTS")
    if budget:
        api.max_requests = int(budget)
    yield api
    api.close()


@pytest.fixture(scope="session")
def ctx(client: ApiClient, settings: dict[str, Any]) -> VerifyContext:
    return VerifyContext(
        client=client,
        max_elapsed_ms=settings.get("max_elapsed_ms"),
        max_response_bytes=settings.get("max_response_bytes"),
    )


@pytest.fixture
def auth(client: ApiClient) -> AuthApi:
    return AuthApi(client)


@pytest.fixture
def posts(client: ApiClient) -> PostApi:
    return PostApi(client)


@pytest.fixture
def users(client: ApiClient) -> UserApi:
    return UserApi(client)


@pytest.fixture
def todos(client: ApiClient) -> TodoApi:
    return TodoApi(client)


@pytest.fixture
def comments(client: ApiClient) -> CommentApi:
    return CommentApi(client)


@pytest.fixture
def registry(posts: PostApi, users: UserApi, todos: TodoApi, comments: CommentApi) -> dict[str, Any]:
    """接口对象登记表，用例据此把 params.resource 解析成真实调用。"""
    return {"posts": posts, "users": users, "todos": todos, "comments": comments}


@pytest.fixture
def fresh_data(request: pytest.FixtureRequest, settings: dict[str, Any], client: ApiClient, mock_server) -> bool:
    """把 Mock 数据复位到种子状态。

    写入类用例必须显式声明它——不声明就会踩到"上一条用例留下的脏数据"，
    tests/test_08 用这个机制现场演示了数据隔离的价值。
    """
    if not settings.get("manage_state"):
        return False
    if request.config.getoption("api_keep_data"):
        logger.get("state").warning("--keep-data 生效，跳过数据复位")
        return False
    if mock_server is not None and settings.get("mock_in_process"):
        mock_server.store.reset()
    else:
        client.post("/__admin/reset", attach=False)
    return True


@pytest.fixture(autouse=True)
def recycle_created_resources(request: pytest.FixtureRequest, client: ApiClient):
    """自动回收用例新建的资源，防止测试数据只增不减。

    标记 @pytest.mark.no_autocleanup 的用例除外——tests/test_08 用它来演示脏数据后果。
    """
    client.created.clear()
    client.request_count = 0  # 请求预算按"单条用例"计，不能跨用例累计
    yield
    if not client.created:
        return
    if request.node.get_closest_marker("no_autocleanup"):
        logger.get("state").warning(
            "本用例声明了 no_autocleanup，%d 条新建资源将保留：%s", len(client.created), client.created
        )
        return
    budget, client.max_requests = client.max_requests, None
    try:
        for collection, resource_id in reversed(client.created):
            client.delete(f"/{collection}/{resource_id}", attach=False)
    finally:
        client.max_requests = budget
        client.created.clear()
