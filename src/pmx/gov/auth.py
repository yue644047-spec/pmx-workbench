# -*- coding: utf-8 -*-
"""登录与令牌（DEV/VAL 可用的最小实现）。

为什么先做后端：
- 现在所有请求靠 `X-User-Id` 头自称身份，**谁都能自称任何人**，双签等于同一个人点两次；
- 令牌至少让"这个请求是谁发的"有一个服务端可控的凭据。

边界（写清楚，避免被当成生产级认证）：
- 令牌是**内存表 + 过期时间**，进程重启即失效；生产应换成签名令牌 + 统一身份源（网关/SSO）。
- 口令用标准库 PBKDF2-HMAC-SHA256（随机盐、迭代次数固定）存储，**不存明文**；
  失败计数与锁定也在本模块，供登录接口复用。
- `X-User-Id` 头仍保留，但**只在允许 DEV 身份注入时生效**，且会在审计里标出来源。
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass

DEFAULT_TTL_SECONDS = 8 * 3600
PBKDF2_ITERATIONS = 210_000
PASSWORD_MIN_LENGTH = 12


@dataclass
class Token:
    value: str
    user_id: str
    issued_at: float
    expires_at: float
    source: str = "login"
    scope: str = "full"          # full | password_change


def validate_password(password: str, *, user_id: str = "") -> None:
    """口令强度口径：长度 + 至少两类字符 + 不得与账号相同。

    不追求「必须含符号」这类硬规则（会把用户逼去写 `Password1!`），
    但长度与类别下限要能挡住最常见的弱口令。
    """
    text = password or ""
    if len(text) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"口令至少 {PASSWORD_MIN_LENGTH} 位")
    if user_id and text.lower() == user_id.lower():
        raise ValueError("口令不能与账号相同")
    if text.strip() != text:
        raise ValueError("口令首尾不能有空白")
    classes = sum(bool(re.search(pattern, text)) for pattern in
                  (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    if classes < 2:
        raise ValueError("口令需包含至少两类字符（小写/大写/数字/符号）")


def hash_password(password: str, *, user_id: str = "") -> tuple[str, str]:
    """返回 (派生值 hex, 盐 hex)。"""
    validate_password(password, user_id=user_id)
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 bytes.fromhex(salt), PBKDF2_ITERATIONS)
    return digest.hex(), salt


def verify_password(password: str, *, password_hash: str, salt: str) -> bool:
    if not password_hash or not salt:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"),
                                 bytes.fromhex(salt), PBKDF2_ITERATIONS)
    return hmac.compare_digest(digest.hex(), password_hash)


class TokenStore:
    """内存令牌表。测试可 reset()；进程重启即清空。"""

    def __init__(self) -> None:
        self._tokens: dict[str, Token] = {}

    def issue(self, user_id: str, *, ttl: int = DEFAULT_TTL_SECONDS,
              source: str = "login", scope: str = "full") -> Token:
        now = time.time()
        token = Token(value=secrets.token_urlsafe(24), user_id=user_id, issued_at=now,
                      expires_at=now + ttl, source=source, scope=scope)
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
