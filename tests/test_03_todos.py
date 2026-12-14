"""待办 Todo：状态字段（completed）的读写与流转。"""

from __future__ import annotations

import allure
import pytest

from tests.support import ids, load_shape, run

FILE = "todos.yaml"


@allure.epic("REST 接口自动化")
@allure.feature("待办 Todo")
class TestTodos:
    @pytest.mark.smoke
    @pytest.mark.parametrize("case", load_shape(FILE, "list"), ids=ids)
    def test_filter_todos(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="todos")

    @pytest.mark.regression
    @pytest.mark.parametrize("case", load_shape(FILE, "raw"), ids=ids)
    def test_todo_nested_route(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="todos")

    @pytest.mark.crud
    @pytest.mark.parametrize("case", load_shape(FILE, "create"), ids=ids)
    def test_create_todo(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="todos")

    @pytest.mark.crud
    @pytest.mark.parametrize("case", load_shape(FILE, "patch"), ids=ids)
    def test_update_todo_state(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="todos")

    @pytest.mark.crud
    @pytest.mark.parametrize("case", load_shape(FILE, "delete"), ids=ids)
    def test_delete_todo(self, case, client, registry, ctx, fresh_data):
        run(case, client, registry, ctx, resource="todos")
