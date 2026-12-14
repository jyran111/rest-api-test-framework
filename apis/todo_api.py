from typing import Any

from apis.base import ResourceApi
from core.models import ApiResponse


class TodoApi(ResourceApi):
    collection = "todos"
    schema = "todo"
    label = "待办"

    def list_of_user(self, user_id: Any, **filters: Any) -> ApiResponse:
        return self.list(userId=user_id, **filters)

    def valid_payload(self, **overrides: Any) -> dict[str, Any]:
        payload = {"userId": 1, "title": "默认待办", "completed": False}
        payload.update(overrides)
        return payload
