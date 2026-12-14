from typing import Any

from apis.base import ResourceApi
from core.models import ApiResponse


class CommentApi(ResourceApi):
    collection = "comments"
    schema = "comment"
    label = "评论"

    def list_of_post(self, post_id: Any) -> ApiResponse:
        return self.list(postId=post_id)

    def valid_payload(self, **overrides: Any) -> dict[str, Any]:
        payload = {"postId": 1, "name": "默认评论", "email": "someone@example.com", "body": "默认评论内容"}
        payload.update(overrides)
        return payload
