"""用户 User：深层结构（address/company）与关联资源。"""

from __future__ import annotations

import allure
import pytest

from tests.support import ids, load_shape, run

FILE = "users.yaml"


@allure.epic("REST 接口自动化")
@allure.feature("用户 User")
class TestUsers:
    @pytest.mark.smoke
    @pytest.mark.parametrize("case", load_shape(FILE, "list"), ids=ids)
    def test_list_users(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="users")

    @pytest.mark.regression
    @pytest.mark.parametrize("case", load_shape(FILE, "detail"), ids=ids)
    def test_get_user_detail(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="users")

    @pytest.mark.regression
    @pytest.mark.parametrize("case", load_shape(FILE, "raw"), ids=ids)
    def test_user_related_resources(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="users")
