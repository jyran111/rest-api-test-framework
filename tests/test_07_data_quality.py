"""数据质量与关联完整性：状态码全对的列表接口，仍可能返回一批脏数据。

这一层是最容易被忽略、也最容易被面试官追问的："你的接口测试只测连通性吗？"
期望值尽量从 mocks/store.py 的种子推导，避免把数字抄进用例后一改种子就全线飘红。
"""

from __future__ import annotations

from collections import Counter

import allure
import pytest

from core import assertions as a
from mocks.store import seed

SEED = seed()


@allure.epic("REST 接口自动化")
@allure.feature("数据质量")
class TestRelationIntegrity:
    @allure.story("外键一致性")
    @allure.title("每篇文章的作者都能在用户集合中找到")
    @pytest.mark.contract
    def test_post_authors_exist(self, client):
        user_ids = {user["id"] for user in client.get("/users").json()}
        posts = client.get("/posts").json()
        a.assert_subset(posts, "userId", user_ids)

    @allure.story("外键一致性")
    @allure.title("每条评论挂接的文章都真实存在")
    @pytest.mark.contract
    def test_comment_posts_exist(self, client):
        post_ids = {post["id"] for post in client.get("/posts").json()}
        comments = client.get("/comments").json()
        a.assert_subset(comments, "postId", post_ids)

    @allure.story("口径一致性")
    @allure.title("嵌套路由与过滤查询的结果集必须等价")
    @pytest.mark.contract
    def test_nested_route_matches_filter(self, client):
        from_id_filter = sorted(item["id"] for item in client.get("/posts", params={"userId": 3}).json())
        from_nested = sorted(item["id"] for item in client.get("/users/3/posts").json())
        with allure.step("两种取数口径给出同一批文章，否则说明有一侧的关联条件写错"):
            assert from_id_filter == from_nested, f"过滤口径 {from_id_filter} ≠ 嵌套口径 {from_nested}"

    @allure.story("数据规模")
    @allure.title("文章作者分布与种子定义一致（检测数据污染）")
    @pytest.mark.env("mock")
    def test_author_distribution_matches_seed(self, client, fresh_data):
        actual = Counter(post["userId"] for post in client.get("/posts").json())
        expected = Counter(post["userId"] for post in SEED["posts"])
        with allure.step(f"期望 {dict(sorted(expected.items()))}，实际 {dict(sorted(actual.items()))}"):
            assert actual == expected, "数据被污染或种子被修改但用例未同步"

    @allure.story("删除语义")
    @allure.title("已删除资源不再出现在列表接口中")
    @pytest.mark.env("mock")
    @pytest.mark.crud
    def test_deleted_resource_disappears_from_list(self, posts, fresh_data):
        baseline = posts.list().json()
        victim = baseline[0]["id"]
        assert posts.remove(victim).status_code == 200

        remaining = posts.list().json()
        with allure.step("列表长度 -1"):
            assert len(remaining) == len(baseline) - 1, f"删除后仍有 {len(remaining)} 条，原 {len(baseline)} 条"
        with allure.step("被删的 id 不再出现（软删除未过滤是高频缺陷）"):
            assert victim not in {item["id"] for item in remaining}, f"id={victim} 已被删除但仍出现在列表里"

    @allure.story("空结果契约")
    @allure.title("无匹配时列表接口返回空数组而非 null 或对象")
    @pytest.mark.env("mock")
    def test_no_match_returns_empty_array(self, posts, fresh_data):
        response = posts.list(q="一定搜不到的关键字")
        a.assert_status(response, 200)
        with allure.step("返回类型必须是 list，前端才能直接 map"):
            assert isinstance(response.body, list), f"空结果应为 []，实际 {type(response.body).__name__}: {response.body!r}"
            assert response.body == []
