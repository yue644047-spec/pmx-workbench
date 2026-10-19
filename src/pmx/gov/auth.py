# -*- coding: utf-8 -*-
"""登录与令牌（DEV/VAL 可用的最小实现）。

为什么先做后端：
- 现在所有请求靠 `X-User-Id` 头自称身份，**谁都能自称任何人**，双签等于同一个人点两次；
- 令牌至少让"这个请求是谁发的"有一个服务端可控的凭据。

边界（写清楚，避免被当成生产级认证）：
- 令牌是**内存表 + 过期时间**，进程重启即失效；生产应换成签名令牌 + 统一身份源（网关/SSO）。
- 不存密码：本版只按 user_id 发令牌，用于把「同一台机器上多个人」区分开；
  真正的口令/证书认证要接机构身份系统。
- `X-User-Id` 头仍保留，但**只在允许 DEV 身份注入时生效**，且会在审计里标出来源。
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field

DEFAULT_TTL_SECONDS = 8 * 3600


@dataclass
class Token:
    value: str
    user_id: str
    issued_at: float
    expires_at: float
    source: str = "login"


class TokenStore:
    """内存令牌表。测试可 reset()；进程重启即清空。"""

    def __init__(self) -> None:
        self._tokens: dict[str, Token] = {}

    def issue(self, user_id: str, *, ttl: int = DEFAULT_TTL_SECONDS,
              source: str = "login") -> Token:
        now = time.time()
        token = Token(value=secrets.token_urlsafe(24), user_id=user_id, issued_at=now,
                      expires_at=now + ttl, source=source)
        self._tokens[token.value] = token
        return token

    def verify(self, value: str) -> Token:
        token = self._tokens.get(value)
        if token is None:
            raise PermissionError("令牌无效或已登出")
        if token.expires_at < time.time():
            self._tokens.pop(value, None)
            raise PermissionError("令牌已过期，请重新登录")
        return token

    def revoke(self, value: str) -> bool:
        return self._tokens.pop(value, None) is not None

    def reset(self) -> None:
        self._tokens.clear()


STORE = TokenStore()


def reset_tokens() -> None:      # 测试用
    STORE.reset()
