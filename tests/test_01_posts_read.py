"""文章读查询：数据驱动用例，测试逻辑只有三行，变化全在 YAML。"""

from __future__ import annotations

import allure
import pytest

from tests.support import ids, load_shape, run

FILE = "posts_read.yaml"
LIST_CASES = load_shape(FILE, "list")
DETAIL_CASES = load_shape(FILE, "detail")
RAW_CASES = load_shape(FILE, "raw")


@allure.epic("REST 接口自动化")
@allure.feature("文章 Post")
class TestPostsQuery:
    @pytest.mark.smoke
    @pytest.mark.regression
    @pytest.mark.parametrize("case", LIST_CASES, ids=ids)
    def test_filter_post_list(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="posts")

    @pytest.mark.smoke
    @pytest.mark.parametrize("case", DETAIL_CASES, ids=ids)
    def test_get_post_detail(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="posts")

    @pytest.mark.regression
    @pytest.mark.parametrize("case", RAW_CASES, ids=ids)
    def test_nested_post_route(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="posts")
