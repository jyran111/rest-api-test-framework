"""鉴权、RBAC 越权拦截与敏感凭据脱敏用例（Mock 环境）。

覆盖真实业务测试中最常被问到的一组安全与稳定性场景：
1. YAML 数据驱动的 401/422 认证边界 + 响应头契约（WWW-Authenticate / X-Request-Id）；
2. 普通用户携带合法 Token 越权访问管理员接口 → 必须被 403 拦截；
3. 管理员正常访问审计接口 → 200 且数据快照一致；
4. Token 注销（logout）与过期（ttl_seconds < 0）后立即失效 → 401；
5. 日志缓冲自动脱敏：明文密码与 Bearer Token 绝不落入日志取证流。
"""

from __future__ import annotations

import allure
import pytest

from core import assertions as a
from core import logger
from tests.support import ids, load_shape, run

FILE = "auth.yaml"


@allure.epic("REST 接口自动化")
@allure.feature("鉴权与权限")
class TestAuthDataDriven:
    @pytest.mark.security
    @pytest.mark.parametrize("case", load_shape(FILE, "raw"), ids=ids)
    def test_auth_boundary_case(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx)


@allure.epic("REST 接口自动化")
@allure.feature("鉴权与权限")
class TestRbacAndTokenLifecycle:
    @allure.story("RBAC 越权拦截")
    @allure.title("普通用户可查询自身身份，但越权访问管理员接口返回 403")
    @pytest.mark.smoke
    @pytest.mark.security
    @pytest.mark.env("mock")
    def test_user_cannot_escalate_to_admin_endpoint(self, auth, fresh_data):
        login_resp = auth.login("user01", "user123")
        a.assert_status(login_resp, 200)
        a.assert_schema(login_resp.json(), "auth_token")
        token = login_resp.json()["access_token"]

        me_resp = auth.me(token)
        a.assert_status(me_resp, 200)
        a.assert_schema(me_resp.json(), "auth_me")
        a.assert_field(me_resp.json(), "role", equals="user")

        audit_resp = auth.admin_audit(token)
        a.assert_status(audit_resp, 403)
        a.assert_schema(audit_resp.json(), "error")
        a.assert_field(audit_resp.json(), "error", contains="权限不足")

    @allure.story("RBAC 越权拦截")
    @allure.title("管理员凭证可正常访问审计接口并返回各集合基线计数")
    @pytest.mark.smoke
    @pytest.mark.security
    @pytest.mark.env("mock")
    def test_admin_can_access_audit_endpoint(self, auth, fresh_data):
        token = auth.login("admin", "admin123").json()["access_token"]
        audit_resp = auth.admin_audit(token)
        a.assert_status(audit_resp, 200)
        a.assert_headers(audit_resp, {"Content-Type": "application/json", "X-Request-Id": {"exists": True}})
        a.assert_fields(
            audit_resp.json(),
            [
                {"path": "auditor", "equals": "admin"},
                {"path": "role", "equals": "admin"},
                {"path": "counts.users", "equals": 10},
                {"path": "counts.posts", "equals": 12},
            ],
        )

    @allure.story("令牌生命周期")
    @allure.title("注销 Token 后立刻失效，再次访问受保护接口返回 401")
    @pytest.mark.security
    @pytest.mark.env("mock")
    def test_revoked_token_is_immediately_rejected(self, auth, fresh_data):
        token = auth.login("user01", "user123").json()["access_token"]
        a.assert_status(auth.me(token), 200)

        logout_resp = auth.logout(token)
        a.assert_status(logout_resp, 200)
        a.assert_field(logout_resp.json(), "status", equals="revoked")

        after = auth.me(token)
        a.assert_status(after, 401)
        a.assert_schema(after.json(), "error")

    @allure.story("令牌生命周期")
    @allure.title("已过期的 Token 被拒绝并返回明确过期语义")
    @pytest.mark.security
    @pytest.mark.env("mock")
    def test_expired_token_is_rejected(self, auth, fresh_data):
        token = auth.login("user01", "user123", ttl_seconds=-1).json()["access_token"]
        resp = auth.me(token)
        a.assert_status(resp, 401)
        a.assert_schema(resp.json(), "error")
        a.assert_field(resp.json(), "error", contains="过期")

    @allure.story("日志安全脱敏")
    @allure.title("登录密码与签发 Token 绝不以明文落入失败取证日志")
    @pytest.mark.security
    @pytest.mark.env("mock")
    def test_credentials_are_redacted_in_log_buffer(self, auth, fresh_data):
        if logger.buffer:
            logger.buffer.clear()
        login_resp = auth.login("admin", "admin123")
        token = login_resp.json()["access_token"]
        a.assert_status(auth.me(token), 200)

        captured = logger.buffer.tail(60) if logger.buffer else ""
        assert "/__auth/login" in captured
        assert "admin123" not in captured, f"明文密码泄露进日志：{captured}"
        assert token not in captured, f"明文 Token 泄露进日志：{captured}"
        assert "***" in captured
