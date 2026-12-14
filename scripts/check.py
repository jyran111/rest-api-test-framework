#!/usr/bin/env python
"""提交前自检：秒级发现数据格式、配置和 Mock 实现的问题，不依赖外网。

    python scripts/check.py

检查项
1. 框架各层模块可导入（语法错误、循环依赖、typo）
2. 全部用例数据通过静态校验（id 唯一、必填字段、断言键合法、禁止只断状态码）
3. 数据里引用的 JSON Schema 文件都存在，且能被 jsonschema 正常加载
4. expect 用到的断言键都已实现（防止"数据写了、断言没跑"的静默失效）
5. env 标注的环境在 settings.yaml 中真实存在
6. Mock 服务可启动，并抽查 CRUD / 404 / 405 / 422 / 重试 的实现行为
7. 输出用例规模与断言覆盖度量

退出码 0 表示全部通过；CI 的 static-check job 就是跑这个脚本。
"""

from __future__ import annotations

import argparse
import importlib
import os
import sys
import traceback
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.logger import setup, utf8_stdout  # noqa: E402  放在 sys.path 修正之后

utf8_stdout()
# 自检只关心结论，接口日志降噪到 WARNING（内存缓冲仍留全量，失败时能翻）
setup(level="WARNING")

_COLOR = sys.stdout.isatty() and not os.getenv("NO_COLOR")
_BOLD, _GREEN, _RED, _RESET = ("\033[1m", "\033[32m", "\033[31m", "\033[0m") if _COLOR else ("", "", "", "")

MODULES = [
    "core.assertions",
    "core.allure_meta",
    "core.client",
    "core.config_loader",
    "core.data_loader",
    "core.exceptions",
    "core.logger",
    "core.metrics",
    "core.models",
    "core.verify",
    "apis.auth_api",
    "apis.base",
    "apis.post_api",
    "apis.user_api",
    "apis.todo_api",
    "apis.comment_api",
    "flows.api_flows",
    "mocks.store",
    "mocks.app",
    "mocks.launcher",
]

FAILURES: list[str] = []


def step(title: str) -> None:
    print(f"\n{_BOLD}▸ {title}{_RESET}")


def fail(message: str) -> None:
    FAILURES.append(message)
    print(f"  {_RED}✗{_RESET} {message}")


def ok(message: str) -> None:
    print(f"  {_GREEN}✓{_RESET} {message}")


def check_imports() -> None:
    step("1. 模块导入")
    for name in MODULES:
        try:
            importlib.import_module(name)
        except Exception as exc:
            fail(f"{name} 导入失败：{type(exc).__name__}: {exc}")
    ok(f"{len(MODULES)} 个模块可导入")


def check_data():
    step("2. 用例数据静态校验")
    from core.config_loader import available_envs
    from core.data_loader import CASE_DIR, load_cases

    files = sorted(CASE_DIR.glob("*.yaml"))
    if not files:
        fail(f"{CASE_DIR} 下没有任何用例数据文件")
        return []
    try:
        cases = load_cases(*(str(path) for path in files))
    except Exception as exc:
        fail(f"数据校验未通过：{exc}")
        return []
    ok(f"{len(files)} 个文件、{len(cases)} 条用例：id 唯一、断言键合法、无'只断状态码'")

    known_envs = set(available_envs())
    for case in cases:
        if case.env and case.env not in known_envs:
            fail(f"[{case.source}] {case.id}：env={case.env} 未在 settings.yaml 中定义")
    return cases


def check_schemas(cases) -> None:
    step("3. 结构契约文件")
    from core.assertions import SchemaValidator
    from core.config_loader import SCHEMA_DIR
    from core.exceptions import SchemaNotFound

    referenced: set[str] = set()
    for case in cases:
        referenced.update({case.expect[key] for key in ("schema", "schema_item") if key in case.expect})
        read_back = case.expect.get("read_back") or {}
        if read_back.get("schema"):
            referenced.add(read_back["schema"])
    for name in sorted(referenced):
        try:
            SchemaValidator(name)
        except SchemaNotFound as exc:
            fail(str(exc))
    on_disk = {path.name.replace(".schema.json", "") for path in SCHEMA_DIR.glob("*.schema.json")}
    extra = sorted(on_disk - referenced)
    ok(
        f"被数据引用的契约 {len(referenced)} 个均可加载；落盘契约共 {len(on_disk)} 个"
        + (f"，{extra} 只在代码断言中使用" if extra else "")
    )


def check_expect_keys(cases) -> None:
    step("4. 断言键实现情况")
    from core.exceptions import CaseDataError
    from core.verify import unknown_check

    used = {key for case in cases for key in case.expect}
    try:
        unknown_check({key: None for key in used})
    except CaseDataError as exc:
        fail(str(exc))
    ok(f"数据中出现的 {len(used)} 种断言键全部有实现：{sorted(used)}")


def check_mock() -> None:
    step("5. Mock 服务行为抽查")
    from apis.post_api import PostApi
    from core.client import ApiClient
    from mocks.launcher import MockServer, _free_port

    host = "127.0.0.1"
    server = MockServer(host=host, port=_free_port(host))
    try:
        base_url = server.start()
        server.wait_ready()
        client = ApiClient(base_url, timeout=5, retries=2)
        posts = PostApi(client)

        checks = [
            ("列表可读", lambda: posts.list().status_code == 200),
            ("详情字段正确", lambda: posts.get(1).json()["userId"] == 1),
            ("按作者过滤生效", lambda: {p["userId"] for p in posts.list_of_user(1).json()} == {1}),
            ("新建返回 201", lambda: posts.create(posts.valid_payload()).status_code == 201),
            ("新建后可回读", lambda: _read_back_works(client, posts)),
            ("未知 id 返回 404", lambda: posts.get(999999).status_code == 404),
            ("不支持的方法返回 405", lambda: client.put("/comments", json={}).status_code == 405),
            ("非法入参返回 422", lambda: posts.create({"userId": 1}).status_code == 422),
            ("非数字 ID 返回 404", lambda: client.get("/posts/abc").status_code == 404),
            ("5xx 被重试吸收", lambda: _retry_works(client, server)),
            ("RBAC 鉴权与越权拦截（401/403/200）", lambda: _rbac_works(client)),
        ]
        for label, probe in checks:
            server.store.reset()
            try:
                passed = bool(probe())
            except Exception as exc:
                passed = False
                label += f"（异常：{exc}）"
            (ok if passed else fail)(f"Mock：{label}")
        client.close()
    except Exception:
        fail("Mock 启动/抽查过程异常：\n" + traceback.format_exc())
    finally:
        server.stop()


def _read_back_works(client, posts) -> bool:
    created = posts.create(posts.valid_payload(title="自检文章", body="check.py")).json()
    read_back = client.get(f"/posts/{created['id']}").json()
    return read_back.get("title") == "自检文章"


def _retry_works(client, server) -> bool:
    server.store.reset()
    response = client.get("/__mock/flaky", params={"fails": 2}, attach=False)
    return response.status_code == 200 and response.attempts == 3


def _rbac_works(client) -> bool:
    from apis.auth_api import AuthApi

    auth = AuthApi(client)
    unauth = auth.me().status_code == 401
    user_token = auth.login("user01", "user123").json()["access_token"]
    forbidden = auth.admin_audit(user_token).status_code == 403
    admin_token = auth.login("admin", "admin123").json()["access_token"]
    allowed = auth.admin_audit(admin_token).status_code == 200
    return unauth and forbidden and allowed


def report_metrics(cases) -> str:
    step("6. 用例度量")
    features = Counter(case.feature or "(未归类)" for case in cases)
    severities = Counter(case.severity for case in cases)
    envs = Counter(case.env or "双环境" for case in cases)
    with_schema = sum(1 for c in cases if "schema" in c.expect or "schema_item" in c.expect)
    with_fields = sum(1 for c in cases if "fields" in c.expect)
    with_read_back = sum(1 for c in cases if "read_back" in c.expect)
    with_count = sum(1 for c in cases if "count" in c.expect)
    total = len(cases) or 1

    def line(title: str, value: str) -> None:
        # 中日韩字符在终端占两列，按字符数补空格会歪，这里按显示宽度算
        width = sum(2 if ord(ch) > 0x2E80 else 1 for ch in title)
        print(f"  {title}{' ' * max(1, 17 - width)}{value}")

    line("数据驱动用例", f"{len(cases)} 条")
    line("业务模块", "、".join(f"{name}×{num}" for name, num in features.most_common()))
    line("环境分布", "、".join(f"{name}×{num}" for name, num in envs.most_common()))
    line("等级分布", "、".join(f"{name}×{num}" for name, num in severities.most_common()))

    coverage = {
        "结构契约": with_schema,
        "业务字段": with_fields,
        "回读校验": with_read_back,
        "列表口径": with_count,
    }
    for name, value in coverage.items():
        line(f"{name}覆盖", f"{value}/{total}（{value * 100 // total}%）")

    lines = ["### 用例度量", "", "| 断言维度 | 覆盖用例 | 占比 |", "| --- | --- | --- |"]
    lines += [f"| {name} | {value}/{total} | {value * 100 // total}% |" for name, value in coverage.items()]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="框架与用例数据自检（不访问外网）")
    parser.add_argument(
        "--summary",
        action="store_true",
        help="把用例度量以 Markdown 追加到 $GITHUB_STEP_SUMMARY，供 CI 概览页展示",
    )
    args = parser.parse_args()

    check_imports()
    cases = check_data()
    metrics = ""
    if cases:
        check_schemas(cases)
        check_expect_keys(cases)
    check_mock()
    if cases:
        metrics = report_metrics(cases)

    if args.summary and (summary_file := os.getenv("GITHUB_STEP_SUMMARY")):
        with open(summary_file, "a", encoding="utf-8") as handle:
            handle.write(f"\n{metrics}\n")

    print()
    if FAILURES:
        print(f"{_RED}自检未通过：{len(FAILURES)} 项问题{_RESET}")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print(f"{_GREEN}自检全部通过{_RESET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
