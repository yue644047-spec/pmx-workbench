# -*- coding: utf-8 -*-
"""平台配置。

生产口径（见技术方案 2.4、3.3）：PostgreSQL 16 业务库、MinIO 对象存储、Redis 7 缓存与队列。
本地开发没有这些依赖，允许用 SQLite 跑通应用逻辑（dev adapter）——**仅限 DEV**；
TEST/VAL/PROD 一律用 PostgreSQL，且 VAL 与 PROD 同构（技术方案 2.5.2、PLT-01）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# 审计事件留存期限为部署期标定值（技术方案 9.1 占位符清单），此处不给默认承诺值
AUDIT_RETENTION_DAYS: int | None = None

_TRUE_WORDS = {"1", "true", "yes", "on"}


def allow_dev_identity() -> bool:
    """是否接受 `X-User-Id` 注入身份。

    显式开关 PMX_ALLOW_DEV_IDENTITY 优先；不设时按环境兜底：只有 DEV/TEST 开。
    VAL/PROD 收到该头必须 401，否则谁都能伪造成任何账号（P0-2）。
    """
    raw = os.getenv("PMX_ALLOW_DEV_IDENTITY")
    if raw is not None:
        return raw.strip().lower() in _TRUE_WORDS
    return os.getenv("PMX_ENV", "DEV").upper() in {"DEV", "TEST"}


def require_password() -> bool:
    """是否强制口令登录。

    显式开关 PMX_REQUIRE_PASSWORD 优先；不设时 VAL/PROD 强制、DEV/TEST 不强制。
    这样现有单机演示仍可无口令进入，但只要环境标成 VAL/PROD，
    没有口令的账号就无法登录——避免「开发方便」变成生产漏洞。
    """
    raw = os.getenv("PMX_REQUIRE_PASSWORD")
    if raw is not None:
        return raw.strip().lower() in _TRUE_WORDS
    return os.getenv("PMX_ENV", "DEV").upper() in {"VAL", "PROD"}


@dataclass(frozen=True)
class Settings:
    env: str = field(default_factory=lambda: os.getenv("PMX_ENV", "DEV"))
    db_url: str = field(default_factory=lambda: os.getenv(
        "PMX_DB_URL", "sqlite+pysqlite:///./.data/pmx-dev.db"))
    trace_header: str = "X-Trace-Id"
    # 网关是唯一入口（API-01 验收②）：服务默认只信任网关注入的 trace_id
    trust_gateway_only: bool = field(
        default_factory=lambda: os.getenv("PMX_TRUST_GATEWAY_ONLY", "1") == "1")
    allow_dev_identity: bool = field(default_factory=allow_dev_identity)
    require_password: bool = field(default_factory=require_password)

    @property
    def is_dev(self) -> bool:
        return self.env.upper() == "DEV"

    def ensure_dev_storage(self) -> None:
        """DEV + SQLite 时确保落盘目录存在。"""
        if self.db_url.startswith("sqlite") and "memory" not in self.db_url:
            path = self.db_url.split("///")[-1]
            Path(path).parent.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    return Settings()
