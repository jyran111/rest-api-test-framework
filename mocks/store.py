"""内存数据仓库：种子数据固定，可整体复位。

用例里的期望数量（如 user1 有 3 篇文章、20 条待办里有 6 条已完成）都以这份种子为准，
改种子请同步改 tests/data/*.yaml，否则用例会红——这是有意的耦合，避免"数据漂移没人发现"。
"""

from __future__ import annotations

import copy
import secrets
import threading
import time
from collections.abc import Iterable
from typing import Any

USER_COUNT = 10
#: (userId, 文章数) —— user4/6/7/9 故意没有文章，用于验证空结果集
POST_PLAN: list[tuple[int, int]] = [(1, 3), (2, 2), (3, 3), (5, 2), (8, 1), (10, 1)]
TODO_COUNT = 20
COMMENTS_PER_POST = 2
#: 内置演示账号，用于鉴权与 RBAC 越权测试（只在 Mock 进程内存生效）
DEMO_ACCOUNTS: dict[str, dict[str, Any]] = {
    "user01": {"password": "user123", "role": "user", "userId": 1},
    "admin": {"password": "admin123", "role": "admin", "userId": 0},
}


def _users() -> list[dict[str, Any]]:
    users = []
    for index in range(1, USER_COUNT + 1):
        username = f"user{index:02d}"
        users.append(
            {
                "id": index,
                "name": f"用户{index:02d}",
                "username": username,
                "email": f"{username}@example.com",
                "phone": f"1-77-0{index:02d}-2616-991",
                "website": f"{username}.example.com",
                "address": {
                    "street": f"{username} 街 {index} 号",
                    "city": "上海",
                    "zipcode": f"2000{index:02d}",
                    "geo": {"lat": f"{31.0 + index / 100:.4f}", "lng": f"121.{index:04d}"},
                },
                "company": {
                    "name": f"{username} 有限公司",
                    "catchPhrase": "让接口测试更稳定",
                    "bs": f"empower user{index:02d}",
                },
            }
        )
    return users


def _posts() -> list[dict[str, Any]]:
    posts: list[dict[str, Any]] = []
    post_id = 0
    for user_id, count in POST_PLAN:
        for seq in range(1, count + 1):
            post_id += 1
            posts.append(
                {
                    "id": post_id,
                    "userId": user_id,
                    "title": f"title-u{user_id}-p{seq}",
                    "body": f"body-u{user_id}-p{seq}",
                }
            )
    return posts


def _comments(posts: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    comments: list[dict[str, Any]] = []
    comment_id = 0
    for post in posts:
        for seq in range(1, COMMENTS_PER_POST + 1):
            comment_id += 1
            comments.append(
                {
                    "id": comment_id,
                    "postId": post["id"],
                    "name": f"comment-p{post['id']}-{seq}",
                    "email": f"reader{comment_id}@example.com",
                    "body": f"reply body {comment_id}",
                }
            )
    return comments


def _todos() -> list[dict[str, Any]]:
    todos = []
    for todo_id in range(1, TODO_COUNT + 1):
        todos.append(
            {
                "id": todo_id,
                "userId": (todo_id - 1) % USER_COUNT + 1,
                "title": f"todo-{todo_id:02d}",
                "completed": todo_id % 3 == 0,
            }
        )
    return todos


def seed() -> dict[str, list[dict[str, Any]]]:
    posts = _posts()
    return {"users": _users(), "posts": posts, "comments": _comments(posts), "todos": _todos()}


class MockStore:
    """线程安全的极简文档仓库，只支持测试需要的操作。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._data: dict[str, list[dict[str, Any]]] = {}
        self._sequences: dict[str, int] = {}
        self._tokens: dict[str, dict[str, Any]] = {}
        #: /__mock/flaky 的调用计数，用于断言"客户端重试真的发生了"
        self.flaky_hits = 0
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._data = seed()
            self._sequences = {name: max((item["id"] for item in rows), default=0) for name, rows in self._data.items()}
            self._tokens.clear()
            self.flaky_hits = 0

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "counts": {name: len(rows) for name, rows in self._data.items()},
                "next_id": dict(self._sequences),
                "flaky_hits": self.flaky_hits,
            }

    def collections(self) -> list[str]:
        return sorted(self._data)

    def find(self, name: str, **filters: Any) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._data.get(name, [])
        matched = [copy.deepcopy(row) for row in rows]
        for key, value in filters.items():
            if value is None:
                continue
            matched = [row for row in matched if _coerce(row.get(key)) == _coerce(value)]
        return matched

    def search(self, name: str, keyword: str) -> list[dict[str, Any]]:
        needle = keyword.lower()
        with self._lock:
            rows = self._data.get(name, [])
        return [
            copy.deepcopy(row)
            for row in rows
            if any(isinstance(value, str) and needle in value.lower() for value in row.values())
        ]

    def get(self, name: str, item_id: Any) -> dict[str, Any] | None:
        with self._lock:
            for row in self._data.get(name, []):
                if row["id"] == _coerce(item_id):
                    return copy.deepcopy(row)
        return None

    def insert(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._sequences[name] = self._sequences.get(name, 0) + 1
            row = {"id": self._sequences[name], **payload}
            self._data.setdefault(name, []).append(row)
            return copy.deepcopy(row)

    def apply_patch(self, name: str, item_id: Any, payload: dict[str, Any], *, replace: bool) -> dict[str, Any] | None:
        with self._lock:
            for index, row in enumerate(self._data.get(name, [])):
                if row["id"] == _coerce(item_id):
                    merged = dict(payload) if replace else {**row, **payload}
                    merged["id"] = row["id"]
                    self._data[name][index] = merged
                    return copy.deepcopy(merged)
        return None

    def delete(self, name: str, item_id: Any) -> bool:
        with self._lock:
            rows = self._data.get(name, [])
            remaining = [row for row in rows if row["id"] != _coerce(item_id)]
            if len(remaining) == len(rows):
                return False
            self._data[name] = remaining
            return True

    def bump_flaky(self) -> int:
        with self._lock:
            self.flaky_hits += 1
            return self.flaky_hits

    def issue_token(self, username: str, password: str, *, ttl_seconds: float = 3600.0) -> dict[str, Any] | None:
        account = DEMO_ACCOUNTS.get(username)
        if account is None or account["password"] != password:
            return None
        token = f"mock_{secrets.token_hex(12)}"
        expires_at = time.time() + float(ttl_seconds)
        principal = {"username": username, "role": account["role"], "userId": account["userId"]}
        with self._lock:
            self._tokens[token] = {**principal, "expires_at": expires_at}
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": max(0, int(ttl_seconds)),
            "user": principal,
        }

    def authenticate(self, token: str) -> tuple[str, dict[str, Any] | None]:
        with self._lock:
            record = self._tokens.get(token)
        if record is None:
            return "invalid", None
        if time.time() > record["expires_at"]:
            return "expired", None
        return "ok", {"username": record["username"], "role": record["role"], "userId": record["userId"]}

    def revoke_token(self, token: str) -> bool:
        with self._lock:
            return self._tokens.pop(token, None) is not None


def _coerce(value: Any) -> Any:
    """把 query string 里的值转换成数据里的类型，便于等值过滤。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.lower() in ("true", "false"):
            return text.lower() == "true"
        try:
            return int(text)
        except ValueError:
            return value
    return value
