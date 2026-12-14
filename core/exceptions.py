"""框架自定义异常。

区分"框架/数据用错了"（ConfigError、CaseDataError、SchemaNotFound）与
"被测系统不符合预期"（AssertionError，由 core.assertions 抛出）。
前者应当立刻失败并修框架，后者才是真正的测试结论。
"""

from __future__ import annotations


class FrameworkError(Exception):
    """框架层错误基类。"""


class ConfigError(FrameworkError):
    pass


class SchemaNotFound(FrameworkError):
    pass


class CaseDataError(FrameworkError):
    pass


class ResponseNotJson(FrameworkError):
    pass


class RequestBudgetExceeded(FrameworkError):
    """单条用例发起的 HTTP 请求数超过阈值——用例疑似写成了攻击脚本。"""
