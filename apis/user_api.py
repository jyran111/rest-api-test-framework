from typing import Any

import allure

from apis.base import ResourceApi
from core.models import ApiResponse


class UserApi(ResourceApi):
    collection = "users"
    schema = "user"
    label = "用户"

    def posts(self, user_id: Any) -> ApiResponse:
        with allure.step(f"查询用户 {user_id} 名下的文章"):
            return self.client.get(f"{self.item_path(user_id)}/posts")

    def valid_payload(self, **overrides: Any) -> dict[str, Any]:
        payload = {
            "name": "张三",
            "username": "zhangsan",
            "email": "zhangsan@example.com",
            "address": {"street": "一号街", "city": "上海", "zipcode": "200000"},
            "phone": "1-77-056-2616-991",
            "website": "example.com",
            "company": {"name": "示例公司", "catchPhrase": "让测试更简单", "bs": "test"},
        }
        payload.update(overrides)
        return payload
