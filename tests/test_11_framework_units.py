"""框架内核单元测试：一个 HTTP 请求都不发，验的是"断言机器"本身。

接口用例全绿只能证明被测系统符合预期，证明不了断言函数在拿到畸形输入时也会正确失败。
`type: integer` 拼成别的写法、`count` 写成列表、`read_back` 忘了注入 ctx——
这些内核如果不报错，用例就会"绿色地什么也没验"。本文件把这些分支逐个钉死：
既要求不匹配时抛错，也要求匹配时保持沉默，还要求错误信息指得到具体字段。

不发请求的代价是自己造 ApiResponse；换来的是与网络可用性、Mock 数据量无关的稳定与毫秒级。
"""

from __future__ import annotations

import json
import logging

import allure
import pytest
import yaml

from core import assertions as a
from core import config_loader, verify
from core.client import ApiClient, redact_headers, redact_payload
from core.data_loader import _ALLOWED_EXPECT, CASE_DIR, Case, load_cases, parametrize_source
from core.exceptions import CaseDataError, ConfigError, ResponseNotJson, SchemaNotFound
from core.logger import MemoryLogHandler
from core.metrics import MetricsCollector, normalize_path, percentile
from core.models import ApiResponse
from core.verify import VerifyContext

POST = {"id": 1, "userId": 1, "title": "自动化创建", "body": "由框架写入"}
POST_LIST = [{"id": i, "userId": 1, "title": f"文章 {i}", "body": "正文"} for i in (1, 2, 3)]
#: 一条"什么都不用改就能通过收集期校验"的基线用例，下面的反例都在它身上做手脚
VALID_CASE = {"id": "K-001", "title": "一条合格用例", "expect": {"status": 200, "schema": "post"}}


@pytest.fixture(autouse=True)
def recycle_created_resources():
    """屏蔽根 conftest 的自动回收 fixture：它依赖 client，会把 Mock 拉起来。

    内核单测不需要被测服务，屏蔽掉才名副其实地"不发请求"，也不占 Mock 端口。
    """
    yield


def _resp(body=None, *, status=200, method="GET", text=None, elapsed=12.0, headers=None, url="http://127.0.0.1:9/posts/1") -> ApiResponse:
    """造一个"看起来刚从网络回来"的响应对象，省掉真实请求。"""
    if text is None:
        text = json.dumps(body, ensure_ascii=False) if body is not None else ""
    return ApiResponse(
        method=method,
        url=url,
        status_code=status,
        elapsed_ms=elapsed,
        headers=headers or {},
        body=body,
        raw_text=text,
    )


def _record(msg: str, args=None) -> logging.LogRecord:
    return logging.LogRecord("apitest.client", logging.INFO, __file__, 1, msg, args, None)


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestJsonPathShorthand:
    """YAML 里允许写 `userId`、`address.city`、`[*].userId`，由内核补成合法 JSONPath。"""

    @pytest.mark.parametrize(
        ("shorthand", "expected"),
        [
            ("id", "$.id"),
            ("address.city", "$.address.city"),
            ("[*].userId", "$[*].userId"),
            ("[0].title", "$[0].title"),
            ("$.data.total", "$.data.total"),
        ],
    )
    @allure.story("路径简写")
    def test_shorthand_is_normalized_to_jsonpath(self, shorthand, expected):
        assert a._to_jsonpath(shorthand) == expected

    @allure.story("路径简写")
    def test_nested_and_list_paths_reach_values(self):
        source = {"data": {"total": 3}, "items": [{"title": "甲"}, {"title": "乙"}]}
        a.assert_field(source, "data.total", equals=3)
        a.assert_field(source["items"], "[0].title", equals="甲")
        a.assert_field(source["items"], "[*].title", one_of=["甲", "乙"])

    @allure.story("路径简写")
    def test_missing_path_reports_actual_structure_not_just_a_name(self):
        with pytest.raises(AssertionError, match="字段取不到值") as exc:
            a.assert_field(POST, "address.city", equals="北京")
        assert "实际结构 keys=" in str(exc.value)

    @allure.story("路径简写")
    def test_exists_false_passes_when_field_is_absent(self):
        a.assert_field(POST, "address", exists=False)
        with pytest.raises(AssertionError, match="不应存在"):
            a.assert_field(POST, "title", exists=False)


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestFieldAssertions:
    @pytest.mark.parametrize(
        ("path", "spec"),
        [
            ("title", {"equals": "自动化创建"}),
            ("title", {"not_equals": "别人的标题"}),
            ("title", {"regex": r"^自动"}),
            ("userId", {"one_of": [1, 2]}),
            ("userId", {"type_name": "integer"}),
            ("title", {"contains": "创建"}),
            ("body", {"exists": True}),
        ],
    )
    @allure.story("字段断言")
    def test_matching_assertions_stay_silent(self, path, spec):
        a.assert_field(POST, path, **spec)

    @pytest.mark.parametrize(
        ("path", "spec", "fragment"),
        [
            ("id", {"equals": 2}, "取值不符"),
            ("id", {"not_equals": 1}, "不应等于"),
            ("title", {"regex": r"^\d+$"}, "不匹配正则"),
            ("userId", {"one_of": [2, 3]}, "不在允许集合内"),
            ("id", {"type_name": "string"}, "类型不符"),
            ("title", {"type_name": "integer"}, "类型不符"),
            ("title", {"contains": "线上"}, "应包含"),
            ("ghost", {"equals": 1}, "字段取不到值"),
        ],
    )
    @allure.story("字段断言")
    def test_mismatched_assertions_fail_with_the_operator_name(self, path, spec, fragment):
        with pytest.raises(AssertionError, match=fragment):
            a.assert_field(POST, path, **spec)

    @allure.story("字段断言")
    def test_failure_message_carries_expected_and_actual(self):
        with pytest.raises(AssertionError) as exc:
            a.assert_field(POST, "title", equals="另一个标题")
        assert "自动化创建" in str(exc.value) and "另一个标题" in str(exc.value)

    @allure.story("字段断言")
    def test_non_string_value_fails_regex_instead_of_crashing(self):
        with pytest.raises(AssertionError, match="不匹配正则"):
            a.assert_field(POST, "id", regex=r"^\d")

    @allure.story("字段断言")
    def test_unknown_type_name_lists_the_supported_ones(self):
        with pytest.raises(AssertionError, match="未知的类型名") as exc:
            a.assert_field(POST, "id", type_name="int64")
        assert "integer" in str(exc.value)

    @allure.story("字段断言")
    def test_yaml_field_shape_is_accepted_and_label_is_dropped(self):
        # YAML 里写 type 而不是 type_name、label 只给人看，这两种写法内核都得消化掉
        a.assert_fields(
            POST,
            [
                {"path": "title", "equals": "自动化创建"},
                {"path": "userId", "type": "integer"},
                {"path": "body", "label": "正文", "contains": "框架"},
            ],
        )

    @allure.story("字段断言")
    def test_field_spec_without_path_is_refused(self):
        with pytest.raises(AssertionError, match="缺少 path"):
            a.assert_fields(POST, [{"equals": 1}])

    @allure.story("字段断言")
    def test_typo_in_operator_becomes_a_type_error_not_a_silent_pass(self):
        # 数据加载阶段会先拦住拼错的键；这里是第二道闸：拼错绝不会变成"通过"
        with pytest.raises(TypeError, match="unexpected keyword argument"):
            a.assert_field(POST, "id", op="eq")


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestCountAssertions:
    @pytest.mark.parametrize(
        ("payload", "spec"),
        [
            (POST_LIST, {"equals": 3}),
            (POST_LIST, {"min": 1, "max": 5}),
            (POST_LIST, {"unique_by": "id", "sorted_by": "id"}),
        ],
    )
    @allure.story("列表口径")
    def test_matching_count_spec_stays_silent(self, payload, spec):
        a.assert_count(payload, **spec)

    @pytest.mark.parametrize(
        ("payload", "spec", "fragment"),
        [
            (POST_LIST, {"equals": 5}, "元素数量不符"),
            (POST_LIST, {"min": 5}, "元素数量过少"),
            (POST_LIST, {"max": 2}, "元素数量过多"),
            ([{"id": 1}, {"id": 2}, {"id": 1}], {"unique_by": "id"}, "存在重复值"),
            ([{"id": 3}, {"id": 1}], {"sorted_by": "id"}, "未按升序"),
        ],
    )
    @allure.story("列表口径")
    def test_violated_count_spec_fails(self, payload, spec, fragment):
        with pytest.raises(AssertionError, match=fragment):
            a.assert_count(payload, **spec)

    @allure.story("列表口径")
    def test_count_on_non_list_is_called_out(self):
        with pytest.raises(AssertionError, match="count 断言要求 JSON 数组"):
            a.assert_count({"id": 1}, equals=1)

    @allure.story("列表口径")
    def test_over_sized_list_is_suspected_as_a_broken_filter(self):
        with pytest.raises(AssertionError, match="过滤条件可能未生效") as exc:
            a.assert_count(POST_LIST, max=2)
        assert "实际 3" in str(exc.value)

    @allure.story("列表口径")
    def test_subset_flags_values_outside_the_allowed_set(self):
        a.assert_subset([{"userId": 1}, {"userId": 2}], "userId", {1, 2})
        with pytest.raises(AssertionError, match="出现非法取值") as exc:
            a.assert_subset([{"userId": 1}, {"userId": 99}], "userId", {1, 2})
        assert "99" in str(exc.value)


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestSchemaContract:
    @allure.story("结构契约")
    def test_conforming_payload_has_no_errors(self):
        assert a.SchemaValidator("post").errors(POST) == []

    @allure.story("结构契约")
    def test_errors_are_located_by_json_path(self):
        problems = a.SchemaValidator("post").errors({"id": 1, "userId": "1", "title": "", "body": "正文"})
        assert any(problem.startswith("$.userId") for problem in problems)
        assert any("title" in problem for problem in problems)

    @allure.story("结构契约")
    def test_unknown_contract_lists_what_is_available(self):
        with pytest.raises(SchemaNotFound, match="未找到结构契约") as exc:
            a.SchemaValidator("posts")
        assert "post" in str(exc.value)

    @allure.story("结构契约")
    def test_item_contract_pinpoints_the_bad_element(self):
        broken = [*POST_LIST, {**POST, "id": 4, "userId": "one"}]
        with pytest.raises(AssertionError, match=r"1/4 项不符合契约") as exc:
            a.assert_schema_items(broken, "post")
        assert "第 3 项(id=4)" in str(exc.value)

    @allure.story("结构契约")
    def test_item_contract_requires_an_array(self):
        with pytest.raises(AssertionError, match="期望 JSON 数组"):
            a.assert_schema_items(POST, "post")

    @allure.story("结构契约")
    def test_error_contract_refuses_a_leaky_body(self):
        # 错误体里出现 traceback / sql 键，本身就是契约违例
        with pytest.raises(AssertionError, match="结构契约校验失败"):
            a.assert_schema({"error": "参数缺失", "traceback": "File app.py, line 9"}, "error")
        a.assert_schema({"error": "userId 必填"}, "error")

    @allure.story("结构契约")
    def test_health_contract_accepts_the_documented_statuses(self):
        a.assert_schema({"status": "ok"}, "health")
        with pytest.raises(AssertionError):
            a.assert_schema({"status": "degraded"}, "health")

    @allure.story("结构契约")
    def test_status_and_elapsed_failures_quote_the_request(self):
        with pytest.raises(AssertionError, match="状态码不符") as exc:
            a.assert_status(_resp(POST, status=500), 200)
        assert "GET http://127.0.0.1:9/posts/1" in str(exc.value)
        with pytest.raises(AssertionError, match="阈值 800ms"):
            a.assert_elapsed(_resp(POST, elapsed=1200), 800)


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestResponseValueObject:
    @pytest.mark.parametrize(
        ("status", "expected"), [(200, True), (201, True), (204, True), (302, False), (404, False)]
    )
    @allure.story("响应对象")
    def test_ok_covers_only_2xx(self, status, expected):
        assert _resp(None, status=status).ok is expected

    @allure.story("响应对象")
    def test_json_refuses_to_masquerade_html_as_empty_data(self):
        response = _resp(None, status=200, text="<html>502 Bad Gateway</html>")
        with pytest.raises(ResponseNotJson, match="返回的不是 JSON"):
            response.json()
        assert _resp(None, status=204, text="").json() is None

    @allure.story("响应对象")
    def test_preview_clips_long_bodies_and_marks_empty_ones(self):
        assert _resp(None, text="x" * 1000).preview(100).endswith("...(截断)")
        assert _resp(None, text="").preview() == "<空响应体>"

    @allure.story("响应对象")
    def test_str_carries_status_elapsed_and_target(self):
        assert str(_resp(POST, status=201, elapsed=42.0)) == "<201 42ms GET http://127.0.0.1:9/posts/1>"


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestEvidenceBuffer:
    """失败取证靠这块环形缓冲，它自己不能是坏的。"""

    @allure.story("日志缓冲")
    def test_tail_returns_only_the_requested_number_of_lines(self):
        handler = MemoryLogHandler(capacity=10)
        for index in range(10):
            handler.emit(_record(f"第 {index} 行"))
        assert handler.tail(3) == "第 7 行\n第 8 行\n第 9 行"

    @allure.story("日志缓冲")
    def test_capacity_drops_the_oldest_lines(self):
        handler = MemoryLogHandler(capacity=3)
        for index in range(5):
            handler.emit(_record(f"第 {index} 行"))
        assert handler.tail() == "第 2 行\n第 3 行\n第 4 行"

    @allure.story("日志缓冲")
    def test_clear_isolates_the_next_case(self):
        handler = MemoryLogHandler()
        handler.emit(_record("上一条用例的日志"))
        handler.clear()
        assert handler.tail() == ""

    @allure.story("日志缓冲")
    def test_a_broken_record_never_breaks_the_capture(self, monkeypatch):
        # 取证不能反过来搞挂测试：格式化失败的记录被丢弃，而不是抛出
        monkeypatch.setattr(logging, "raiseExceptions", False)
        handler = MemoryLogHandler()
        handler.emit(_record("格式化失败 %(missing)s", ("无关参数",)))
        assert handler.tail() == ""


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestConfigLoading:
    @allure.story("环境选择")
    def test_explicit_env_beats_the_environment_variable(self, monkeypatch):
        monkeypatch.setenv("TEST_ENV", "online")
        assert config_loader.load("mock")["env"] == "mock"

    @allure.story("环境选择")
    def test_env_var_beats_the_current_key_in_yaml(self, monkeypatch):
        monkeypatch.setenv("TEST_ENV", "online")
        assert config_loader.load()["env"] == "online"

    @allure.story("环境选择")
    def test_available_envs_are_the_yaml_keys(self):
        assert set(config_loader.available_envs()) >= {"mock", "online", "staging"}

    @allure.story("环境选择")
    def test_unknown_env_names_the_choices(self, monkeypatch):
        monkeypatch.delenv("TEST_ENV", raising=False)
        with pytest.raises(ConfigError, match="未知环境") as exc:
            config_loader.load("stagin")
        assert "staging" in str(exc.value)

    @allure.story("环境选择")
    def test_defaults_are_inherited_by_every_env(self):
        settings = config_loader.load("mock")
        assert settings["timeout"] == 10 and settings["retries"] == 2

    @allure.story("地址覆盖")
    def test_base_url_env_override_is_normalized(self, monkeypatch):
        monkeypatch.setenv("API_BASE_URL", "http://127.0.0.1:9999/api/")
        settings = config_loader.load("mock")
        assert settings["base_url"] == "http://127.0.0.1:9999/api"
        assert "API_BASE_URL" in config_loader.describe(settings)

    @allure.story("地址覆盖")
    def test_missing_base_url_is_an_error_not_an_empty_client(self, monkeypatch, tmp_path):
        monkeypatch.setattr(config_loader, "CONFIG_DIR", tmp_path)
        (tmp_path / "settings.yaml").write_text(
            yaml.safe_dump({"environments": {"halfbaked": {}}}, allow_unicode=True), encoding="utf-8"
        )
        (tmp_path / "headers.yaml").write_text("headers: {}", encoding="utf-8")
        with pytest.raises(ConfigError, match="缺少 base_url"):
            config_loader.load("halfbaked")

    @allure.story("凭据注入")
    def test_token_only_comes_from_the_environment(self, monkeypatch):
        monkeypatch.delenv("JP_ADMIN_TOKEN", raising=False)
        monkeypatch.delenv("ADMIN_TOKEN_HEADER", raising=False)
        assert "X-Api-Token" not in config_loader.load("online")["headers"]

        monkeypatch.setenv("JP_ADMIN_TOKEN", "只在测试进程里存在的假值")
        assert config_loader.load("online")["headers"]["X-Api-Token"] == "只在测试进程里存在的假值"

        monkeypatch.setenv("ADMIN_TOKEN_HEADER", "X-Custom-Token")
        assert "X-Custom-Token" in config_loader.load("online")["headers"]

    @allure.story("凭据注入")
    def test_env_without_admin_token_never_carries_one(self, monkeypatch):
        # mock 环境把 admin_token_env 显式设为 null，即使机器上有 token 也不该带上
        monkeypatch.setenv("JP_ADMIN_TOKEN", "假的")
        assert not [key for key in config_loader.load("mock")["headers"] if key.lower() in ("x-api-token",)]

    @allure.story("凭据注入")
    def test_public_headers_never_carry_a_secret(self):
        headers = config_loader.load("mock")["headers"]
        assert headers["Accept"] == "application/json"
        assert not [key for key in headers if key.lower() in ("authorization", "x-api-token")]


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestCollectTimeDataValidation:
    """数据驱动的用例在收集阶段就要验收——绿色但没验东西的用例比红灯更危险。"""

    @staticmethod
    def _file(tmp_path, *cases, name="cases.yaml") -> str:
        path = tmp_path / name
        path.write_text(yaml.safe_dump(list(cases), allow_unicode=True), encoding="utf-8")
        return str(path)

    @allure.story("用例数据")
    def test_a_valid_case_loads_into_a_case_object(self, tmp_path):
        case = load_cases(self._file(tmp_path, VALID_CASE))[0]
        assert (case.id, case.severity, case.status) == ("K-001", "normal", 200)
        assert case.source.endswith("cases.yaml"), "报错要指回具体数据文件"
        assert case.located("提示") == f"[{case.source}] 用例 K-001：提示"

    @pytest.mark.parametrize(
        ("patch", "fragment"),
        [
            ({"expect": {"status": 200}}, "只断言了状态码"),
            ({"expect": {"status": 200, "shcema": "post"}}, "未知断言键"),
            ({"expect": {"status": 200, "fields": {"path": "id"}}}, "fields 必须是列表"),
            ({"expect": {"status": 200, "fields": [{"equals": 1}]}}, "必须有 path"),
            ({"expect": {"status": 200, "fields": [{"path": "id", "equal": 1}]}}, "字段断言含未知键"),
            ({"expect": {"status": 200, "count": [1, 2]}}, "count 必须是映射"),
            ({"expect": {"status": 200, "headers": {}}}, "headers 必须是非空映射"),
            ({"expect": {"status": 200, "headers": {"Content-Type": {"match": "json"}}}}, "含未知断言键"),
            ({"expect": {"status": 200, "max_bytes": -10}}, "max_bytes 必须是正整数"),
            ({"expect": {"status": 200, "max_bytes": True}}, "max_bytes 必须是正整数"),
            ({"severity": "urgent"}, "severity="),
            ({"owner": "qa"}, "未知字段"),
            ({"title": ""}, "缺少必填字段"),
            ({"id": ""}, "缺少必填字段"),
        ],
    )
    @allure.story("用例数据")
    def test_bad_case_data_is_rejected_before_any_request(self, tmp_path, patch, fragment):
        with pytest.raises(CaseDataError, match=fragment):
            load_cases(self._file(tmp_path, {**VALID_CASE, **patch}))

    @allure.story("用例数据")
    def test_business_assertion_can_be_waived_only_explicitly(self, tmp_path):
        waived = {**VALID_CASE, "expect": {"status": 200, "allow_status_only": True}}
        assert load_cases(self._file(tmp_path, waived))[0].expect["allow_status_only"] is True
        with pytest.raises(CaseDataError, match="只断言了状态码"):
            load_cases(self._file(tmp_path, {**VALID_CASE, "expect": {"status": 200}}))

    @allure.story("用例数据")
    def test_duplicate_ids_across_files_are_rejected(self, tmp_path):
        first = self._file(tmp_path, VALID_CASE, name="a.yaml")
        second = self._file(tmp_path, VALID_CASE, name="b.yaml")
        with pytest.raises(CaseDataError, match="用例 id 重复"):
            load_cases(first, second)

    @allure.story("用例数据")
    def test_missing_data_file_is_reported(self, tmp_path):
        with pytest.raises(CaseDataError, match="用例数据文件不存在"):
            load_cases(str(tmp_path / "ghost.yaml"))

    @pytest.mark.parametrize("body", ["[]\n", "- 顶层不是映射\n", "expect: {status: 200}\n"])
    @allure.story("用例数据")
    def test_data_file_shape_is_enforced(self, tmp_path, body):
        path = tmp_path / "shape.yaml"
        path.write_text(body, encoding="utf-8")
        with pytest.raises(CaseDataError):
            load_cases(str(path))


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestExpectDsl:
    """expect DSL：数据里允许的键必须被 verify 实现，否则写了等于没写。"""

    @pytest.mark.parametrize("key", sorted(_ALLOWED_EXPECT))
    @allure.story("DSL 一致性")
    def test_every_allowed_key_is_actually_implemented(self, key):
        verify.unknown_check({key: 1})

    @allure.story("DSL 一致性")
    def test_unimplemented_key_is_refused(self):
        with pytest.raises(CaseDataError, match="未被 verify 实现"):
            verify.unknown_check({"readback": {"path": "/posts/{id}"}})

    @allure.story("DSL 执行")
    def test_business_assertions_run_without_http(self):
        case = Case(
            id="V-001",
            title="字段校验",
            expect={"status": 201, "schema": "post", "fields": [{"path": "title", "equals": "自动化创建"}]},
        )
        verify.verify(case, _resp(POST, status=201, method="POST"))
        with pytest.raises(AssertionError, match="取值不符"):
            verify.verify(case, _resp({**POST, "title": "写错了"}, status=201, method="POST"))

    @allure.story("DSL 执行")
    def test_matching_status_alone_does_not_make_a_case_pass(self):
        case = Case(id="V-002", title="结构校验", expect={"status": 200, "schema_item": "post"})
        with pytest.raises(AssertionError, match="项不符合契约"):
            verify.verify(case, _resp([POST, {**POST, "id": 2, "body": ""}]))

    @allure.story("DSL 执行")
    def test_count_failure_is_attributed_to_the_case(self):
        case = Case(id="V-003", title="列表口径", expect={"status": 200, "count": {"equals": 99}})
        with pytest.raises(AssertionError, match="用例 V-003") as exc:
            verify.verify(case, _resp(POST_LIST))
        assert "元素数量不符" in str(exc.value)

    @allure.story("DSL 执行")
    def test_error_semantics_are_read_from_the_body(self):
        case = Case(id="V-004", title="错误语义", expect={"status": 422, "error_contains": "userId"})
        verify.verify(case, _resp({"error": "userId 必填"}, status=422))
        with pytest.raises(AssertionError, match="缺少关键字段"):
            verify.verify(case, _resp({"error": "标题必填"}, status=422))

    @allure.story("DSL 执行")
    def test_leak_check_runs_on_the_raw_body(self):
        case = Case(id="V-005", title="不泄露堆栈", expect={"status": 500, "no_leak": True})
        with pytest.raises(AssertionError, match="泄露") as exc:
            verify.verify(case, _resp(None, status=500, text="Traceback (most recent call last): app.py"))
        assert "traceback" in str(exc.value)

    @allure.story("DSL 执行")
    def test_environment_budget_applies_when_the_case_is_silent_about_time(self):
        ctx = VerifyContext(client=ApiClient("http://127.0.0.1:9"), max_elapsed_ms=100)
        case = Case(id="V-006", title="耗时兜底", expect={"status": 200, "fields": [{"path": "id", "type": "integer"}]})
        with pytest.raises(AssertionError, match="响应超时风险"):
            verify.verify(case, _resp(POST, elapsed=800), ctx)
        verify.verify(case, _resp(POST, elapsed=80), ctx)

    @allure.story("DSL 执行")
    def test_read_back_without_context_is_a_framework_error(self):
        # 缺 ctx 属于"框架用错了"，必须报 CaseDataError，不能被当成接口缺陷
        case = Case(id="V-007", title="写完要回读", params={}, expect={"status": 201, "read_back": {"path": "/posts/{id}"}})
        with pytest.raises(CaseDataError, match="需要 VerifyContext"):
            verify.verify(case, _resp(POST, status=201, method="POST"))

    @pytest.mark.parametrize(("body", "expected"), [({"id": 3}, 3), ([{"id": 4}], 4), ([], None), ("不是 JSON", None)])
    @allure.story("DSL 执行")
    def test_created_id_is_found_in_object_or_list_payloads(self, body, expected):
        assert verify._extract_id(body) == expected

    @allure.story("用例可读性")
    def test_parametrize_source_renders_input_and_expectation(self):
        case = Case(id="V-008", title="报告可读", params={"resource": "posts"}, expect={"status": 200, "schema": "post"})
        rendered = json.loads(parametrize_source(case))
        assert rendered["用例号"] == "V-008" and rendered["请求"]["resource"] == "posts"
        assert rendered["期望"]["schema"] == "post"


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestShippedData:
    """随仓的 46 条 YAML 必须通过内核校验——这是"用例即数据"的地基。"""

    @staticmethod
    def _all_cases() -> list[Case]:
        return load_cases(*sorted(str(path) for path in CASE_DIR.glob("*.yaml")))

    @allure.story("随仓数据")
    def test_every_shipped_case_carries_a_business_assertion(self):
        cases = self._all_cases()
        assert len(cases) >= 46
        assert len({case.id for case in cases}) == len(cases), "用例号必须全局唯一"
        assert all(set(case.expect) - {"status", "allow_status_only"} for case in cases), "存在只断状态码的用例"

    @allure.story("随仓数据")
    def test_severity_and_source_are_recorded_for_reporting(self):
        cases = self._all_cases()
        assert all(case.severity in ("blocker", "critical", "normal", "minor", "trivial") for case in cases)
        assert all(case.source.endswith("yaml") for case in cases)


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestHeadersAndSizeBudget:
    @allure.story("响应头契约")
    def test_headers_assertion_matches_case_insensitively(self):
        resp = _resp(POST, headers={"Content-Type": "application/json; charset=utf-8", "X-Request-Id": "abc123456789"})
        a.assert_headers(
            resp,
            {
                "content-type": "application/json",
                "X-Request-Id": {"regex": r"^[a-z0-9]{12}$", "exists": True},
                "X-Debug-Stack": {"exists": False},
            },
        )

    @allure.story("响应头契约")
    def test_headers_assertion_reports_missing_and_mismatched_values(self):
        resp = _resp(POST, headers={"Content-Type": "text/plain", "X-Secret": "leak"})
        with pytest.raises(AssertionError, match="响应头缺失"):
            a.assert_headers(resp, {"WWW-Authenticate": "Bearer"})
        with pytest.raises(AssertionError, match="应包含"):
            a.assert_headers(resp, {"Content-Type": "application/json"})
        with pytest.raises(AssertionError, match="取值不符"):
            a.assert_headers(resp, {"Content-Type": {"equals": "application/json"}})
        with pytest.raises(AssertionError, match="不应存在"):
            a.assert_headers(resp, {"X-Secret": {"exists": False}})

    @allure.story("响应体积")
    def test_max_bytes_blocks_oversized_payload_via_case_or_context(self):
        big = _resp({"blob": "a" * 200})
        with pytest.raises(AssertionError, match="响应体超限"):
            a.assert_max_bytes(big, 100)
        ctx = VerifyContext(client=ApiClient("http://127.0.0.1:9"), max_response_bytes=100)
        case = Case(id="V-009", title="体积兜底", expect={"status": 200, "fields": [{"path": "blob", "exists": True}]})
        with pytest.raises(AssertionError, match="响应体超限"):
            verify.verify(case, big, ctx)


@allure.epic("REST 接口自动化")
@allure.feature("框架内核")
class TestRedactionAndMetrics:
    @allure.story("敏感信息脱敏")
    def test_sensitive_headers_and_fields_are_masked(self):
        masked_headers = redact_headers(
            {
                "Authorization": "Bearer super-secret-token",
                "X-Api-Token": "raw-api-key",
                "Accept": "application/json",
            }
        )
        assert masked_headers["Authorization"] == "Bearer ***"
        assert masked_headers["X-Api-Token"] == "***"
        assert masked_headers["Accept"] == "application/json"

        masked_body = redact_payload(
            {
                "username": "admin",
                "password": "my-password",
                "nested": {"access_token": "tok_123", "ok": True},
            }
        )
        assert masked_body["username"] == "admin"
        assert masked_body["password"] == "***"
        assert masked_body["nested"]["access_token"] == "***"
        assert masked_body["nested"]["ok"] is True

    @allure.story("性能基线")
    def test_metrics_collector_normalizes_ids_and_computes_percentiles(self):
        assert normalize_path("http://127.0.0.1:8765/posts/42/comments") == "/posts/{id}/comments"
        assert percentile([10.0, 20.0, 30.0, 40.0, 100.0], 50) == 30.0
        assert percentile([10.0, 20.0, 30.0, 40.0, 100.0], 95) == 88.0

        collector = MetricsCollector()
        collector.record(_resp(POST, elapsed=10.0, url="http://127.0.0.1:8765/posts/1"))
        collector.record(_resp(POST, elapsed=50.0, status=500, url="http://127.0.0.1:8765/posts/2"))
        collector.record(_resp({"status": "ok"}, elapsed=5.0, url="http://127.0.0.1:8765/__admin/reset"))

        assert collector.total_requests() == 2
        rows = collector.summary()
        assert len(rows) == 1
        assert rows[0].path == "/posts/{id}"
        assert rows[0].errors == 1 and rows[0].error_rate == 50.0
        assert rows[0].max_ms == 50.0
        md = collector.to_markdown()
        assert "`/posts/{id}`" in md and "P95(ms)" in md
        assert collector.format_terminal()

