"""HTTP 客户端：请求发送的唯一出口。

用例层不允许直接 import requests——这样超时、重试、日志、Allure 附件、
新建资源登记这些能力只需要在一处生效。

安全约束：base_url 只允许 http/https；重定向限制在同一 host，避免带凭据的请求被
重定向到外部主机（requests 默认会把 Authorization 头带到跨域重定向目标）。
"""

from __future__ import annotations

import json as jsonlib
from collections.abc import Callable
from typing import Any
from urllib.parse import urljoin, urlparse

import allure
import requests
from requests.adapters import HTTPAdapter
from requests.structures import CaseInsensitiveDict

try:  # urllib3 v2 用 allowed_methods，v1 用 method_whitelist
    from urllib3.util.retry import Retry
except ImportError:  # pragma: no cover
    from urllib3.util import Retry  # type: ignore

from core.exceptions import ConfigError
from core.logger import get_logger
from core.models import ApiResponse

LOG = get_logger("client")

DEFAULT_TIMEOUT = 10
RETRY_STATUS = (429, 500, 502, 503, 504)
RETRY_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE", "DELETE"})
#: Allure 附件里响应体的最大字符数，避免大列表把报告撑爆
ATTACH_LIMIT = 2000
#: 日志与 Allure 附件中必须脱敏的请求/响应头（全小写比对）
SENSITIVE_HEADERS = frozenset(
    {"authorization", "proxy-authorization", "x-api-token", "x-api-key", "cookie", "set-cookie"}
)
#: 日志与 Allure 附件中必须脱敏的 JSON 键名（全小写比对）
SENSITIVE_FIELDS = frozenset(
    {"password", "passwd", "secret", "token", "access_token", "refresh_token", "api_key", "apikey"}
)


class ApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        retries: int = 2,
        backoff_factor: float = 0.3,
    ) -> None:
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ConfigError(f"非法 base_url：{base_url!r}，必须是 http(s) 开头的完整地址")
        self._allowed_host = parsed.netloc
        self.base_url = base_url if base_url.endswith("/") else base_url + "/"
        self.timeout = timeout
        self.request_count = 0
        self.max_requests: int | None = None
        #: POST 成功返回的资源，供 conftest 在用例结束后回收
        self.created: list[tuple[str, Any]] = []
        #: 每次响应后的回调，用于指标采集与排障（见 conftest.py 与 tests/test_10_guardrails.py）
        self.observers: list[Callable[[ApiResponse], None]] = []

        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json", "User-Agent": "api-test-framework/1.0"})
        self.session.headers.update(headers or {})
        self.session.mount("http://", self._adapter(retries, backoff_factor))
        self.session.mount("https://", self._adapter(retries, backoff_factor))

    @staticmethod
    def _adapter(retries: int, backoff_factor: float) -> HTTPAdapter:
        retry_kwargs = dict(
            total=retries,
            connect=retries,
            read=retries,
            status=retries,
            backoff_factor=backoff_factor,
            status_forcelist=RETRY_STATUS,
        )
        try:
            retry = Retry(allowed_methods=RETRY_METHODS, raise_on_status=False, **retry_kwargs)
        except TypeError:  # pragma: no cover - urllib3 v1
            retry = Retry(method_whitelist=set(RETRY_METHODS), raise_on_status=False, **retry_kwargs)
        return HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10)

    # ------------------------------------------------------------------ 主入口
    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        data: Any = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        allow_redirects: bool = False,
        attach: bool = True,
    ) -> ApiResponse:
        method = method.upper()
        url = self._url(path)
        if self.max_requests is not None and self.request_count >= self.max_requests:
            self._fail_case(
                f"单条用例请求数已达上限 {self.max_requests}（MAX_HTTP_REQUESTS）："
                f"{method} {url} 未发出。请检查用例里是否有失控循环。"
            )
        self.request_count += 1

        safe_params = redact_payload(params)
        safe_json = redact_payload(json)
        safe_headers = redact_headers(headers) if headers else None
        payload_desc = f"params={_dumps(safe_params)} json={_dumps(safe_json)}"
        if attach:
            header_line = f"\n请求头：{_dumps(safe_headers)}" if safe_headers else ""
            allure.attach(
                f"{method} {url}{header_line}\n{payload_desc}",
                name=f"请求 #{self.request_count} · {method} {path}",
                attachment_type=allure.attachment_type.TEXT,
            )
        LOG.info("→ #%s %s %s %s", self.request_count, method, url, _clip(payload_desc, 300))

        raw = self.session.request(
            method,
            url,
            params=params,
            json=json,
            data=data,
            headers=headers,
            timeout=timeout or self.timeout,
            allow_redirects=allow_redirects,
        )
        response = self._to_result(raw, method, url)
        self._register_creation(method, path, response)

        safe_resp_preview = _safe_response_preview(response, 200)
        LOG.info("← %s %s %.0fms body=%s", response.status_code, url, response.elapsed_ms, _clip(safe_resp_preview, 200))
        LOG.debug("← 完整响应体 %s：%s", url, _safe_response_preview(response, 4000))
        if attach:
            safe_resp_headers = redact_headers(dict(list(response.headers.items())[:12]))
            allure.attach(
                f"{response}\n响应头：{_dumps(safe_resp_headers)}\n"
                f"重试记录：{response.attempts - 1} 次\n响应体：{_safe_response_preview(response, ATTACH_LIMIT)}",
                name=f"响应 #{self.request_count} · {response.status_code} / {response.elapsed_ms:.0f}ms",
                attachment_type=allure.attachment_type.TEXT,
            )
        for observer in self.observers:
            observer(response)
        return response

    def get(self, path: str, **kwargs: Any) -> ApiResponse:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, json: Any = None, **kwargs: Any) -> ApiResponse:
        return self.request("POST", path, json=json, **kwargs)

    def put(self, path: str, json: Any = None, **kwargs: Any) -> ApiResponse:
        return self.request("PUT", path, json=json, **kwargs)

    def patch(self, path: str, json: Any = None, **kwargs: Any) -> ApiResponse:
        return self.request("PATCH", path, json=json, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> ApiResponse:
        return self.request("DELETE", path, **kwargs)

    def head(self, path: str, **kwargs: Any) -> ApiResponse:
        return self.request("HEAD", path, **kwargs)

    def options(self, path: str, **kwargs: Any) -> ApiResponse:
        return self.request("OPTIONS", path, **kwargs)

    def close(self) -> None:
        self.session.close()

    # ------------------------------------------------------------------ 内部
    def _url(self, path: str) -> str:
        if urlparse(path).scheme in ("http", "https"):
            if urlparse(path).netloc != self._allowed_host:
                raise ConfigError(f"禁止请求非目标主机的绝对地址：{path}（白名单 host：{self._allowed_host}）")
            return path
        return urljoin(self.base_url, path.lstrip("/"))

    def _to_result(self, raw: requests.Response, method: str, url: str) -> ApiResponse:
        try:
            body = raw.json()
        except ValueError:
            body = None
        history = getattr(getattr(raw.raw, "retries", None), "history", None) or []
        return ApiResponse(
            method=method,
            url=url,
            status_code=raw.status_code,
            elapsed_ms=round(raw.elapsed.total_seconds() * 1000, 1),
            headers=CaseInsensitiveDict(raw.headers),
            body=body,
            raw_text=raw.text,
            attempts=len(history) + 1,
        )

    def _register_creation(self, method: str, path: str, response: ApiResponse) -> None:
        if method != "POST" or not response.ok or not isinstance(response.body, dict):
            return
        resource_id = response.body.get("id")
        collection = path.strip("/").split("/")[0] if path.strip("/") else ""
        if resource_id is not None and collection:
            self.created.append((collection, resource_id))

    @staticmethod
    def _fail_case(message: str) -> None:
        allure.attach(message, name="框架拦截", attachment_type=allure.attachment_type.TEXT)
        raise AssertionError(message)


def redact_headers(headers: dict[str, Any] | None) -> dict[str, Any]:
    """对敏感请求/响应头打码，保留认证方案前缀（如 Bearer ***），防止凭据落入日志与报告。"""
    if not headers:
        return {}
    masked: dict[str, Any] = {}
    for key, value in headers.items():
        if str(key).lower() in SENSITIVE_HEADERS:
            text = str(value)
            scheme, sep, _ = text.partition(" ")
            masked[key] = f"{scheme} ***" if sep and scheme else "***"
        else:
            masked[key] = value
    return masked


def redact_payload(value: Any) -> Any:
    """递归对请求/响应中的敏感字段打码，不影响原始请求体。"""
    if isinstance(value, dict):
        return {
            key: "***" if str(key).lower() in SENSITIVE_FIELDS else redact_payload(val)
            for key, val in value.items()
        }
    if isinstance(value, list):
        return [redact_payload(item) for item in value]
    return value


def _safe_response_preview(response: ApiResponse, limit: int) -> str:
    if isinstance(response.body, dict | list):
        return _clip(_dumps(redact_payload(response.body)), limit)
    return response.preview(limit)


def _dumps(value: Any) -> str:
    return jsonlib.dumps(value, ensure_ascii=False, default=str) if value is not None else "null"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + " …"
