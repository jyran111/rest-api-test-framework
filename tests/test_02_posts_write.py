"""文章写操作：创建/部分更新/整体替换/删除，全部带数据复位与回读校验。

只在 Mock 环境执行（YAML 里的 env: mock 会让线上环境自动 skip）。
"""

from __future__ import annotations

import allure
import pytest

from tests.support import ids, load_shape, run

FILE = "posts_write.yaml"


@allure.epic("REST 接口自动化")
@allure.feature("文章 Post")
class TestPostsWrite:
    @pytest.mark.smoke
    @pytest.mark.crud
    @pytest.mark.parametrize("case", load_shape(FILE, "create"), ids=ids)
    def test_create_post(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="posts")

    @pytest.mark.crud
    @pytest.mark.parametrize("case", load_shape(FILE, "patch"), ids=ids)
    def test_patch_post(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="posts")

    @pytest.mark.crud
    @pytest.mark.parametrize("case", load_shape(FILE, "replace"), ids=ids)
    def test_replace_post(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="posts")

    @pytest.mark.crud
    @pytest.mark.parametrize("case", load_shape(FILE, "delete"), ids=ids)
    def test_delete_post(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="posts")
