"""多环境配置加载。

优先级：显式传参 env > 环境变量 TEST_ENV > config/settings.yaml 的 current。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

from core.exceptions import ConfigError

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
SCHEMA_DIR = DATA_DIR / "schemas"

DEFAULT_ENV_KEY = "TEST_ENV"
_URL_VARS = ("API_BASE_URL", "BASE_URL")


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"配置文件不存在：{path}")
    with path.open("r", encoding="utf-8") as fh:
        content = yaml.safe_load(fh) or {}
    if not isinstance(content, dict):
        raise ConfigError(f"配置文件顶层必须是映射：{path}")
    return content


def available_envs() -> list[str]:
    raw = _load_yaml(CONFIG_DIR / "settings.yaml")
    return sorted((raw.get("environments") or {}).keys())


def load(env: str | None = None) -> dict[str, Any]:
    """返回合并 defaults 之后的单环境配置字典。"""
    raw = _load_yaml(CONFIG_DIR / "settings.yaml")
    environments: dict[str, Any] = raw.get("environments") or {}
    if not environments:
        raise ConfigError("settings.yaml 缺少 environments 节点")

    env = env or os.getenv(DEFAULT_ENV_KEY) or raw.get("current")
    if not env:
        raise ConfigError("未指定环境：可用 --env、设置 TEST_ENV，或配置 settings.yaml 的 current")
    if env not in environments:
        raise ConfigError(f"未知环境 {env!r}，可选：{', '.join(sorted(environments))}")

    settings: dict[str, Any] = {**(raw.get("defaults") or {}), **dict(environments[env])}
    settings["env"] = env

    for var in _URL_VARS:
        override = os.getenv(var)
        if override:
            settings["base_url"] = override.rstrip("/")
            settings["base_url_overridden"] = var
            break
    settings["base_url"] = str(settings.get("base_url", "")).rstrip("/")
    if not settings["base_url"]:
        raise ConfigError(f"环境 {env} 缺少 base_url")

    settings.setdefault("headers", {}).update(_load_yaml(CONFIG_DIR / "headers.yaml").get("headers") or {})
    token_env = settings.get("admin_token_env")
    if token_env and os.getenv(token_env):
        settings.setdefault("headers", {})[os.getenv("ADMIN_TOKEN_HEADER", "X-Api-Token")] = os.environ[token_env]
    return settings


def describe(settings: dict[str, Any]) -> str:
    return (
        f"env={settings['env']} base_url={settings['base_url']} "
        f"timeout={settings.get('timeout')}s retries={settings.get('retries')} "
        f"(base_url 来源：{settings.get('base_url_overridden', 'settings.yaml')})"
    )
