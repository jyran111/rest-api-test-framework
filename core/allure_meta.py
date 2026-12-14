"""Allure 元数据：把 YAML 里的中文语义映射成报告的层级、标题与附件。

报告层级（自上而下）：
Epic = 项目 → Feature = 业务模块 → Story = 场景 → 用例标题 = [用例号] 用例名
"""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path
from typing import Any

import allure

from core.data_loader import Case, parametrize_source

EPIC = "REST 接口自动化"


def apply(case: Case) -> Case:
    """在用例函数开头调用，让报告标题/描述/等级来自用例数据。"""
    allure.dynamic.title(f"[{case.id}] {case.title}")
    if case.description:
        allure.dynamic.description(case.description)
    if case.feature:
        allure.dynamic.feature(case.feature)
    if case.story:
        allure.dynamic.story(case.story)
    allure.dynamic.severity(case.severity)
    if case.tags:
        allure.dynamic.tag(*case.tags)
    allure.attach(parametrize_source(case), name="用例数据（YAML 原文）", attachment_type=allure.attachment_type.JSON)
    return case


def write_environment(alluredir: str | Path, settings: dict[str, Any], extra: dict[str, str] | None = None) -> None:
    """生成 environment.properties / executor.json，报告里能看到跑的是哪个环境。"""
    target = Path(alluredir)
    target.mkdir(parents=True, exist_ok=True)

    props = {
        "环境": settings.get("env"),
        "接口地址": settings.get("base_url"),
        "说明": settings.get("description"),
        "超时(秒)": settings.get("timeout"),
        "重试次数": settings.get("retries"),
        "响应时间预算(ms)": settings.get("max_elapsed_ms"),
        "base_url来源": settings.get("base_url_overridden", "config/settings.yaml"),
        "Python": platform.python_version(),
    }
    props.update(extra or {})
    with (target / "environment.properties").open("w", encoding="utf-8") as fh:
        fh.write("\n".join(f"{k}={v}" for k, v in props.items() if v is not None) + "\n")

    in_ci = os.getenv("GITHUB_ACTIONS") == "true"
    executor = {
        "name": "GitHub Actions" if in_ci else "本地执行",
        "type": "github" if in_ci else "local",
        "buildName": f"#{os.environ['GITHUB_RUN_NUMBER']}" if in_ci and "GITHUB_RUN_NUMBER" in os.environ else "本地",
        "buildUrl": (
            f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}"
            f"/actions/runs/{os.environ['GITHUB_RUN_ID']}"
            if in_ci and {"GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"} <= os.environ.keys()
            else None
        ),
        "reportUrl": os.getenv("ALLURE_REPORT_URL"),
    }
    with (target / "executor.json").open("w", encoding="utf-8") as fh:
        json.dump({k: v for k, v in executor.items() if v}, fh, ensure_ascii=False)
