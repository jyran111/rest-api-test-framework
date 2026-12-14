"""鉴权与 RBAC 接口对象：封装登录、登出、当前身份与管理员审计端点。"""

from __future__ import annotations

from typing import Any

import allure

from core.client import ApiClient
from core.models import ApiResponse


class AuthApi:
    def __init__(self, client: ApiClient) -> None:
        self.client = client

    @staticmethod
    def bearer(token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def login(self, username: str, password: str, *, ttl_seconds: float | None = None) -> ApiResponse:
        payload: dict[str, Any] = {"username": username, "password": password}
        if ttl_seconds is not None:
            payload["ttl_seconds"] = ttl_seconds
        with allure.step(f"账号 {username} 登录获取 Token"):
            return self.client.post("/__auth/login", json=payload)

    def logout(self, token: str) -> ApiResponse:
        with allure.step("注销当前 Token"):
            return self.client.post("/__auth/logout", headers=self.bearer(token))

    def me(self, token: str | None = None) -> ApiResponse:
        headers = self.bearer(token) if token is not None else None
        with allure.step("查询当前登录身份"):
            return self.client.get("/__auth/me", headers=headers)

    def admin_audit(self, token: str | None = None) -> ApiResponse:
        headers = self.bearer(token) if token is not None else None
        with allure.step("访问管理员审计接口"):
            return self.client.get("/__auth/admin/audit", headers=headers)
