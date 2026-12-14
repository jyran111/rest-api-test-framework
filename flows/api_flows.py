"""业务流程层：把多个接口调用编排成一个有业务含义的动作。

用例层读到 `flow.publish_then_read_back()` 就能明白在验证什么，
而不是一串 get/post/put 调用。流程内部产生的数据由自己负责清理（或登记给框架）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import allure

from apis.post_api import PostApi
from apis.todo_api import TodoApi


@dataclass
class PostLifecycle:
    """一篇文章从创建到删除的完整状态轨迹。"""

    post_id: Any = None
    created: dict[str, Any] = field(default_factory=dict)
    snapshots: list[dict[str, Any]] = field(default_factory=list)


class PostFlow:
    def __init__(self, posts: PostApi) -> None:
        self.posts = posts

    @allure.step("流程：新建文章并回读")
    def create_and_read(self, **overrides: Any) -> PostLifecycle:
        payload = self.posts.valid_payload(**overrides)
        response = self.posts.create(payload)
        post_id = response.json()["id"]
        read_back = self.posts.get(post_id)
        return PostLifecycle(
            post_id=post_id,
            created=payload,
            snapshots=[payload, read_back.json()],
        )

    @allure.step("流程：文章发布→修订→下线")
    def publish_revise_retire(self, post_id: Any, new_title: str) -> dict[str, Any]:
        current = self.posts.get(post_id).json()
        revised = self.posts.update(post_id, {"title": new_title}).json()
        retired = self.posts.remove(post_id)
        return {
            "before": current,
            "after_patch": revised,
            "delete_status": retired.status_code,
            "patched_fields": [k for k, v in revised.items() if current.get(k) != v],
        }

    @allure.step("流程：用户维度汇总（用户→文章→评论）")
    def summarize_user(self, user_id: Any) -> dict[str, Any]:
        posts = self.posts.list_of_user(user_id).json()
        comment_total = 0
        for post in posts:
            comment_total += len(self.posts.comments(post["id"]).json())
        return {"user_id": user_id, "post_count": len(posts), "comment_count": comment_total}


class TodoFlow:
    def __init__(self, todos: TodoApi) -> None:
        self.todos = todos

    @allure.step("流程：新建待办→标记完成→校验状态")
    def create_and_complete(self, **overrides: Any) -> dict[str, Any]:
        created = self.todos.create(self.todos.valid_payload(**overrides)).json()
        todo_id = created["id"]
        patched = self.todos.update(todo_id, {"completed": True}).json()
        read_back = self.todos.get(todo_id).json()
        return {"created": created, "patched": patched, "read_back": read_back}
