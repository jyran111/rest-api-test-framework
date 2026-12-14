"""测试数据治理：现场演示"没有数据隔离会怎样"。

三个用例按顺序构成一组实验：
1. 关掉复位与自动回收，制造残留数据；
2. 在残留数据上对比"绝对数量断言"与"相对数量断言"的表现；
3. 恢复复位，证明基线回到种子状态。
这就是写入类用例必须显式声明 fresh_data 的原因。
"""

from __future__ import annotations

import allure
import pytest

from mocks.store import seed

SEED_POST_COUNT = len(seed()["posts"])


@allure.epic("REST 接口自动化")
@allure.feature("测试数据治理")
@pytest.mark.env("mock")
class TestStateIsolation:
    @allure.story("脏数据演示")
    @allure.title("不清理、不复位：用例之间会互相留垃圾")
    @pytest.mark.crud
    @pytest.mark.no_autocleanup
    def test_leave_dirty_data(self, posts, client, fresh_data):
        # 先建立干净基线，再故意不清理，这样"+2"才是本用例造成的
        for index in (1, 2):
            posts.create(posts.valid_payload(title=f"残留数据-{index}", body="本用例故意不请求 fresh_data，也不自动回收"))
        state = client.get("/__admin/state").json()
        with allure.step("文章总数已超过种子基线，残留确实产生了"):
            assert state["counts"]["posts"] == SEED_POST_COUNT + 2, state["counts"]

    @allure.story("脏数据演示")
    @allure.title("同一批数据上，绝对断言不可靠而相对断言仍然正确")
    @pytest.mark.crud
    @pytest.mark.no_autocleanup
    def test_relative_assertion_survives_dirty_data(self, posts, client):
        total_now = self._make_dirty(posts, client)
        with allure.step("先证明绝对断言此刻已经失真：它期望的是种子数量"):
            assert total_now != SEED_POST_COUNT, "脏数据未生效，本演示失效"

        before = len(posts.list().json())
        posts.create(posts.valid_payload(title="相对断言用例"))
        after = len(posts.list().json())
        with allure.step(f"新建一条后总数从 {before} 变成 {after}，相对断言与残留数据无关"):
            assert after == before + 1

    @allure.story("脏数据演示")
    @allure.title("声明 fresh_data 后，基线立刻恢复")
    @pytest.mark.crud
    def test_reset_restores_baseline(self, posts, fresh_data):
        assert fresh_data is True, "Mock 环境应执行数据复位"
        listing = posts.list().json()
        with allure.step(f"数量回到种子的 {SEED_POST_COUNT} 条，前面残留被清掉"):
            assert len(listing) == SEED_POST_COUNT, f"复位未生效，当前 {len(listing)} 条"

    @staticmethod
    def _make_dirty(posts, client) -> int:
        """单独运行本用例时（-k 过滤）自己补足残留数据，保证演示不依赖执行顺序。"""
        current = len(posts.list().json())
        if current == SEED_POST_COUNT:
            posts.create(posts.valid_payload(title="残留数据-自举", body="保证用例可单独运行"))
        return len(client.get("/posts", attach=False).json())
