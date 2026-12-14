#!/usr/bin/env python
"""把 pytest 的 JUnit XML 转成 Markdown 表格，供 CI 的 Job Summary 展示。

    python scripts/junit_summary.py report/junit-mock.xml --title "mock 全量门禁"

GitHub Actions 里结果会自动追加到 $GITHUB_STEP_SUMMARY（run 页面顶部的概览）；
本地运行没有该变量时直接打印，方便确认表格格式。

之所以用 JUnit XML 而不是 Allure 结果：Allure 报告要等 report job 渲染完才有链接，
而"这次跑成红还是绿、红在哪几条"必须在测试 job 里当场看到。
"""

from __future__ import annotations

import argparse
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MAX_FAILURE_DETAILS = 10


def parse_junit(path: Path) -> dict[str, object]:
    root = ET.parse(path).getroot()
    suites = root.findall("testsuite") if root.tag == "testsuites" else [root]
    total = sum(int(suite.get("tests", 0)) for suite in suites)
    failed = sum(int(suite.get("failures", 0)) + int(suite.get("errors", 0)) for suite in suites)
    skipped = sum(int(suite.get("skipped", 0)) for suite in suites)
    seconds = sum(float(suite.get("time", 0)) for suite in suites)
    failures: list[tuple[str, str]] = []
    for suite in suites:
        for case in suite.findall("testcase"):
            for kind in ("failure", "error"):
                node = case.find(kind)
                if node is not None:
                    name = f"{case.get('classname', '')}::{case.get('name', '')}"
                    failures.append((name, " ".join((node.get("message") or node.text or "").split())[:200]))
    return {
        "total": total,
        "passed": total - failed - skipped,
        "failed": failed,
        "skipped": skipped,
        "seconds": seconds,
        "failures": failures,
    }


def render(title: str, results: list[tuple[str, dict[str, object] | None]]) -> str:
    lines = [f"## {title}", "", "| 分组 | 用例 | 通过 | 失败 | 跳过 | 通过率 | 耗时 |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for label, data in results:
        if data is None:
            lines.append(f"| {label} | — | — | — | — | — | 无 JUnit 结果，pytest 可能在收集前就异常退出 |")
            continue
        total = data["total"] or 1
        rate = int(data["passed"]) * 100 // total
        mark = "🟢" if data["failed"] == 0 else "🔴"
        lines.append(
            f"| {mark} {label} | {data['total']} | {data['passed']} | {data['failed']} | {data['skipped']} | "
            f"{rate}% | {data['seconds']:.1f}s |"
        )

    details = [(label, name, message) for label, data in results if data for name, message in data["failures"]]
    if details:
        lines += ["", f"<details><summary>失败明细（最多列 {MAX_FAILURE_DETAILS} 条）</summary>", ""]
        for label, name, message in details[:MAX_FAILURE_DETAILS]:
            lines.append(f"- **[{label}]** `{name}`")
            if message:
                lines.append(f"  - {message}")
        lines += ["", "</details>"]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="JUnit XML → Markdown 汇总表格")
    parser.add_argument("files", nargs="+", help="一个或多个 junit xml 文件路径")
    parser.add_argument("--title", default="接口自动化执行概览", help="概览标题")
    args = parser.parse_args()

    results: list[tuple[str, dict[str, object] | None]] = []
    for item in args.files:
        path = Path(item)
        label = path.stem.replace("junit-", "").replace(".xml", "") or str(path)
        if not path.exists():
            print(f"警告：{path} 不存在", file=sys.stderr)
            results.append((label, None))
            continue
        try:
            results.append((label, parse_junit(path)))
        except ET.ParseError as exc:
            print(f"警告：{path} 解析失败：{exc}", file=sys.stderr)
            results.append((label, None))

    markdown = render(args.title, results)
    summary_file = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as handle:
            handle.write(f"\n{markdown}")
    print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
