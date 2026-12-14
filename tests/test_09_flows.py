"""业务流程用例：多接口串联，验证的是"链路"而不是"单点"。

流程逻辑收敛在 flows/api_flows.py，用例只负责给出业务输入和验收标准，
读起来接近测试用例文档。
"""

from __future__ import annotations

import allure
import pytest

from core import assertions as a
from flows.api_flows import PostFlow, TodoFlow
from mocks.store import seed

SEED = seed()


@allure.epic("REST 接口自动化")
@allure.feature("业务流程")
@pytest.mark.env("mock")
class TestPostLifecycle:
    @allure.story("文章生命周期")
    @allure.title("新建文章后立即可查，且内容与提交值逐字段一致")
    @pytest.mark.smoke
    @pytest.mark.e2e
    def test_create_then_read_back(self, posts, fresh_data):
        payload = {"userId": 5, "title": "流程用例文章", "body": "创建后必须能原样读回"}
        lifecycle = PostFlow(posts).create_and_read(**payload)

        with allure.step("提交内容与回读内容应完全一致（忽略服务端生成的 id）"):
            read_back = {**payload, "id": lifecycle.snapshots[-1]["id"]}
            assert lifecycle.snapshots[-1] == read_back, f"回读结果 {lifecycle.snapshots[-1]} ≠ 期望 {read_back}"

        with allure.step("新文章必须出现在作者自己的文章列表中，否则列表侧的关联查询有缺陷"):
            author_posts = posts.list_of_user(payload["userId"]).json()
            assert lifecycle.post_id in {item["id"] for item in author_posts}

    @allure.story("文章生命周期")
    @allure.title("发布→修订→下线：每一步的状态都可验证")
    @pytest.mark.e2e
    def test_publish_revise_retire(self, posts, fresh_data):
        flow = PostFlow(posts)
        result = flow.publish_revise_retire(9, "修订后的标题")

        with allure.step("修订只应改动 title 一个字段"):
            assert result["patched_fields"] == ["title"], f"意外改动了其他字段：{result['patched_fields']}"
        with allure.step("下线返回 200 后再查应 404"):
            assert result["delete_status"] == 200
            a.assert_status(posts.get(9), 404)
        with allure.step("原对象的值在修订前后有明确对照"):
            assert result["before"]["title"] == "title-u5-p1"
            assert result["after_patch"]["title"] == "修订后的标题"

    @allure.story("跨资源汇总")
    @allure.title("用户维度统计：文章数与评论数口径一致")
    @pytest.mark.e2e
    def test_user_summary_counts(self, posts, fresh_data):
        expected_posts = [post for post in SEED["posts"] if post["userId"] == 1]
        expected_comments = len(expected_posts) * 2

        summary = PostFlow(posts).summarize_user(1)
        with allure.step(f"user1 期望 {len(expected_posts)} 篇文章 / {expected_comments} 条评论"):
            assert summary == {"user_id": 1, "post_count": len(expected_posts), "comment_count": expected_comments}, summary


@allure.epic("REST 接口自动化")
@allure.feature("业务流程")
@pytest.mark.env("mock")
class TestTodoFlow:
    @allure.story("待办流转")
    @allure.title("新建→标记完成→回读，状态与标题同时正确")
    @pytest.mark.smoke
    @pytest.mark.e2e
    def test_create_and_complete(self, todos, fresh_data):
        result = TodoFlow(todos).create_and_complete(userId=4, title="买牛奶")

        with allure.step("创建时未完成"):
            assert result["created"]["completed"] is False
        with allure.step("PATCH 之后响应体与库内数据都应为已完成"):
            assert result["patched"]["completed"] is True
            assert result["read_back"]["completed"] is True
        with allure.step("标题在整个链路中不被改写"):
            assert result["read_back"]["title"] == "买牛奶"

    @allure.story("幂等性")
    @allure.title("重复删除同一待办：第二次必须返回 404")
    @pytest.mark.negative
    @pytest.mark.e2e
    def test_delete_is_not_silently_repeatable(self, todos, fresh_data):
        first = todos.remove(14)
        second = todos.remove(14)
        with allure.step("首次删除成功、重复删除可判定"):
            a.assert_status(first, 200)
            a.assert_status(second, 404)
        with allure.step("删除不影响其他待办数量"):
            remaining = todos.list().json()
            assert len(remaining) == len(SEED["todos"]) - 1, f"剩余 {len(remaining)} 条"
