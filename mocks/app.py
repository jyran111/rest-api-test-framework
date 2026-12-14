"""Mock 服务的路由与校验规则。

刻意比 JSONPlaceholder 线上环境更严格：
- 未注册的方法返回 405 + JSON 错误体（线上返回纯文本，没有统一错误契约）；
- 写入校验必填、类型、长度、未知字段与外键存在性（线上 POST 一律 201，什么都不校验）；
- 所有错误响应统一 {"error": "..."} 结构，方便断言错误契约。

这些差异本身就是结论之一：负向用例只能在可控环境跑，线上环境适合只读契约回归。
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.routing import Match

from mocks.store import MockStore

#: 每个资源的校验规则，与 data/schemas/*.schema.json 保持一致
SPECS: dict[str, dict[str, Any]] = {
    "posts": {
        "required": ["userId", "title", "body"],
        "types": {"userId": int, "title": str, "body": str},
        "max_len": {"title": 200, "body": 5000},
        "positive_int": ["userId"],
        "foreign_keys": {"userId": "users"},
    },
    "todos": {
        "required": ["userId", "title", "completed"],
        "types": {"userId": int, "title": str, "completed": bool},
        "max_len": {"title": 120},
        "positive_int": ["userId"],
        "foreign_keys": {"userId": "users"},
    },
    "comments": {
        "required": ["postId", "name", "email", "body"],
        "types": {"postId": int, "name": str, "email": str, "body": str},
        "max_len": {"name": 200, "body": 2000},
        "positive_int": ["postId"],
        "foreign_keys": {"postId": "posts"},
        "patterns": {"email": "@"},
    },
    "users": {
        "required": ["name", "username", "email"],
        "types": {"name": str, "username": str, "email": str},
        "max_len": {"username": 20},
        "patterns": {"email": "@"},
    },
}


def validate(collection: str, payload: Any, *, partial: bool = False) -> list[str]:
    spec = SPECS.get(collection)
    if spec is None:
        return []
    if not isinstance(payload, dict):
        return ["请求体必须是 JSON 对象"]

    required = [] if partial else spec["required"]
    errors: list[str] = [f"缺少必填字段 {name}" for name in required if payload.get(name) is None]
    errors += [f"未知字段 {name}（契约未定义）" for name in payload if name not in spec["types"] and name != "id"]

    for name, value in payload.items():
        expected_type = spec["types"].get(name)
        if expected_type is None or value is None:
            continue
        if expected_type is bool:
            if not isinstance(value, bool):
                errors.append(f"{name} 应为布尔值，实际类型 {type(value).__name__}")
        elif expected_type is int:
            if isinstance(value, bool) or not isinstance(value, int):
                errors.append(f"{name} 应为整数，实际 {value!r}")
            elif name in spec.get("positive_int", []) and value < 1:
                errors.append(f"{name} 应为正整数，实际 {value}")
        elif expected_type is str:
            if not isinstance(value, str):
                errors.append(f"{name} 应为字符串，实际 {value!r}")
                continue
            if value == "" and name in required:
                errors.append(f"{name} 不能为空字符串")
            max_len = spec.get("max_len", {}).get(name)
            if max_len and len(value) > max_len:
                errors.append(f"{name} 超长：{len(value)} > {max_len}")
            needle = spec.get("patterns", {}).get(name)
            if needle and needle not in value:
                errors.append(f"{name} 应包含 {needle!r}")
    return errors


def _reference_errors(store: MockStore, collection: str, payload: Any) -> list[str]:
    if not isinstance(payload, dict):
        return []
    errors = []
    for field, parent in (SPECS.get(collection, {}).get("foreign_keys") or {}).items():
        value = payload.get(field)
        if isinstance(value, int) and not isinstance(value, bool) and store.get(parent, value) is None:
            errors.append(f"{field}={value} 在 {parent} 中不存在")
    return errors


def _failed(errors: list[str]) -> JSONResponse:
    return JSONResponse({"error": "; ".join(errors), "details": errors}, status_code=422)


def create_app(store: MockStore | None = None) -> FastAPI:
    store = store or MockStore()
    app = FastAPI(title="JSONPlaceholder Mock", version="1.0", docs_url="/__docs", openapi_url=None)
    app.state.store = store

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Request-Id", uuid.uuid4().hex[:12])
        return response

    @app.exception_handler(404)
    def not_found(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"error": f"路由不存在：{request.method} {request.url.path}"}, status_code=404)

    @app.exception_handler(405)
    def method_not_allowed(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            {"error": f"{request.method} 不被 {request.url.path} 支持"},
            status_code=405,
            headers={"Allow": _allowed_methods(app, request)},
        )

    @app.exception_handler(RequestValidationError)
    def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        # 路径参数不合法（如 /posts/abc）按 REST 语义视为"资源不存在"，与线上行为对齐；
        # 请求体不合法才是 422。把两者混成一个 422 是常见的契约瑕疵。
        if errors and all(tuple(err.get("loc", ()))[:1] == ("path",) for err in errors):
            return JSONResponse({"error": f"路径参数非法：{request.method} {request.url.path}"}, status_code=404)
        return _failed([str(err.get("msg", err)) for err in errors] or ["请求体无法解析为 JSON"])

    @app.get("/")
    def index() -> dict[str, str]:
        return {
            "mock": "JSONPlaceholder Mock Server",
            "collections": ", ".join(store.collections()),
            "admin": "/__admin/health · /__admin/state · POST /__admin/reset",
        }

    def register(collection: str, filters: list[str]) -> None:
        @app.get(f"/{collection}")
        def list_all(request: Request) -> Any:
            query = dict(request.query_params)
            keyword = query.pop("q", None)
            if keyword:
                return store.search(collection, keyword)
            return store.find(collection, **{k: v for k, v in query.items() if k in filters})

        @app.get(f"/{collection}/{{item_id}}")
        def read_one(item_id: int) -> Any:
            row = store.get(collection, item_id)
            return row or JSONResponse({"error": f"{collection} {item_id} 不存在"}, status_code=404)

        @app.post(f"/{collection}")
        def create_item(payload: Any = Body(...)) -> Any:
            errors = validate(collection, payload) + _reference_errors(store, collection, payload)
            if errors:
                return _failed(errors)
            return JSONResponse(store.insert(collection, payload), status_code=201)

        @app.put(f"/{collection}/{{item_id}}")
        def replace_item(item_id: int, payload: Any = Body(...)) -> Any:
            if store.get(collection, item_id) is None:
                return JSONResponse({"error": f"{collection} {item_id} 不存在"}, status_code=404)
            errors = validate(collection, payload) + _reference_errors(store, collection, payload)
            if errors:
                return _failed(errors)
            return store.apply_patch(collection, item_id, payload, replace=True)

        @app.patch(f"/{collection}/{{item_id}}")
        def patch_item(item_id: int, payload: Any = Body(...)) -> Any:
            current = store.get(collection, item_id)
            if current is None:
                return JSONResponse({"error": f"{collection} {item_id} 不存在"}, status_code=404)
            errors = validate(collection, payload, partial=True) + _reference_errors(store, collection, payload)
            if errors:
                return _failed(errors)
            return store.apply_patch(collection, item_id, payload, replace=False)

        @app.delete(f"/{collection}/{{item_id}}")
        def remove_item(item_id: int) -> Any:
            if not store.delete(collection, item_id):
                return JSONResponse({"error": f"{collection} {item_id} 不存在"}, status_code=404)
            return {}

    register("posts", ["id", "userId"])
    register("comments", ["id", "postId", "email"])
    register("todos", ["id", "userId", "completed"])
    register("users", ["id"])

    def require(parent: str, parent_id: int) -> JSONResponse | None:
        if store.get(parent, parent_id) is None:
            return JSONResponse({"error": f"{parent} {parent_id} 不存在"}, status_code=404)
        return None

    @app.get("/posts/{post_id}/comments")
    def post_comments(post_id: int) -> Any:
        return require("posts", post_id) or store.find("comments", postId=post_id)

    @app.get("/users/{user_id}/posts")
    def user_posts(user_id: int) -> Any:
        return require("users", user_id) or store.find("posts", userId=user_id)

    @app.get("/users/{user_id}/todos")
    def user_todos(user_id: int) -> Any:
        return require("users", user_id) or store.find("todos", userId=user_id)

    @app.get("/users/{user_id}/comments")
    def user_comments(user_id: int) -> Any:
        missing = require("users", user_id)
        if missing is not None:
            return missing
        post_ids = {post["id"] for post in store.find("posts", userId=user_id)}
        return [row for row in store.find("comments") if row["postId"] in post_ids]

    @app.get("/__admin/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/__admin/state")
    def state() -> dict[str, Any]:
        return store.snapshot()

    @app.post("/__admin/reset")
    def reset_state() -> dict[str, Any]:
        store.reset()
        return {"status": "ok", **store.snapshot()}

    @app.get("/__mock/flaky")
    def flaky(fails: int = 2) -> Any:
        """前 fails 次返回 500，之后成功——用来证明客户端重试确实生效。"""
        hits = store.bump_flaky()
        if hits <= fails:
            return JSONResponse({"error": f"第 {hits} 次调用被注入为 500"}, status_code=500)
        return {"status": "ok", "hits": hits}

    # -------------------------------------------------------------- 鉴权与 RBAC
    def _extract_bearer(request: Request) -> str | None:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return None
        return token.strip()

    def _require_auth(request: Request, *, role: str | None = None) -> tuple[dict[str, Any] | None, JSONResponse | None]:
        token = _extract_bearer(request)
        if not token:
            return None, JSONResponse(
                {"error": "未提供有效 Bearer Token"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        status, principal = store.authenticate(token)
        if status == "expired":
            return None, JSONResponse(
                {"error": "Token 已过期，请重新登录"},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
            )
        if status != "ok" or principal is None:
            return None, JSONResponse(
                {"error": "Token 无效或已注销"},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
            )
        if role and principal["role"] != role:
            return None, JSONResponse(
                {"error": f"权限不足：需要 {role} 角色，当前角色为 {principal['role']}"},
                status_code=403,
            )
        return principal, None

    @app.post("/__auth/login")
    def auth_login(payload: Any = Body(...)) -> Any:
        if not isinstance(payload, dict):
            return _failed(["请求体必须是 JSON 对象"])
        username = payload.get("username")
        password = payload.get("password")
        if not isinstance(username, str) or not username or not isinstance(password, str) or not password:
            return _failed(["缺少必填字段 username 或 password"])
        ttl = payload.get("ttl_seconds", 3600)
        if isinstance(ttl, bool) or not isinstance(ttl, int | float):
            return _failed(["ttl_seconds 必须是数字"])
        issued = store.issue_token(username, password, ttl_seconds=float(ttl))
        if issued is None:
            return JSONResponse({"error": "用户名或密码错误"}, status_code=401)
        return issued

    @app.post("/__auth/logout")
    def auth_logout(request: Request) -> Any:
        token = _extract_bearer(request)
        if not token or not store.revoke_token(token):
            return JSONResponse({"error": "Token 无效或已注销"}, status_code=401)
        return {"status": "revoked"}

    @app.get("/__auth/me")
    def auth_me(request: Request) -> Any:
        principal, error = _require_auth(request)
        return error or principal

    @app.get("/__auth/admin/audit")
    def auth_admin_audit(request: Request) -> Any:
        principal, error = _require_auth(request, role="admin")
        if error is not None:
            return error
        assert principal is not None
        snap = store.snapshot()
        return {
            "auditor": principal["username"],
            "role": principal["role"],
            "collections": store.collections(),
            "counts": snap["counts"],
        }

    return app


def _allowed_methods(app: FastAPI, request: Request) -> str:
    methods: set[str] = set()
    for route in app.routes:
        if hasattr(route, "matches") and route.matches(request.scope)[0] == Match.PARTIAL:
            methods |= set(getattr(route, "methods", None) or ())
    return ", ".join(sorted(methods - {"HEAD"})) or "GET"
