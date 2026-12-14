from typing import Any

import allure

from apis.base import ResourceApi
from core.models import ApiResponse


class PostApi(ResourceApi):
    collection = "posts"
    schema = "post"
    label = "文章"

    def list_of_user(self, user_id: Any) -> ApiResponse:
        return self.list(userId=user_id)

    def comments(self, post_id: Any) -> ApiResponse:
        with allure.step(f"查询文章 {post_id} 的评论"):
            return self.client.get(f"{self.item_path(post_id)}/comments")

    def valid_payload(self, **overrides: Any) -> dict[str, Any]:
        payload = {"userId": 1, "title": "默认合法标题", "body": "默认合法正文"}
        payload.update(overrides)
        return payload
