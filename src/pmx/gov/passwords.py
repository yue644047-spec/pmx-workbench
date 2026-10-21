# -*- coding: utf-8 -*-
"""口令设置、登录校验与失败锁定（Part 11 / 11.100 / 11.300 的技术控制）。

口径：
  * 只存 PBKDF2-HMAC-SHA256 派生值和随机盐，**任何日志、审计、返回值都不含口令或哈希**；
  * 连续失败 5 次锁定 15 分钟；锁定期内即使口令正确也拒绝；
  * 管理员设置/重置口令时标记「必须修改」，首次登录只能改口令，不能访问业务接口；
  * DEV/TEST 且账号未设口令时保留原「仅按账号发令牌」的演示行为；
    VAL/PROD（或 `PMX_REQUIRE_PASSWORD=1`）没有口令直接拒绝登录。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..audit import AuditTrail
from ..config import require_password
from ..errors import BusinessRule, PlatformError, RateLimited, Unauthenticated
from .auth import hash_password, verify_password
from .models import User, utcnow

LOCK_AFTER = 5
LOCK_MINUTES = 15


class PasswordService:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)

    # ---------------- 设置 / 重置 ----------------

    def set_password(self, *, user_id: str, password: str, actor: str,
                     must_change: bool = True, trace_id: str = "") -> User:
        user = self.session.get(User, user_id)
        if user is None:
            raise PlatformError(f"账号不存在：{user_id}")
        try:
            digest, salt = hash_password(password, user_id=user_id)
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        user.password_hash = digest
        user.password_salt = salt
        user.password_updated_at = utcnow()
        user.failed_attempts = 0
        user.locked_until = None
        user.must_change_password = bool(must_change)
        self.audit.record(actor_id=actor, action="permission_change",
                          object_type="user_password", object_id=user_id,
                          reason="设置或重置口令", trace_id=trace_id,
                          after={"must_change_password": bool(must_change)})
        self.session.flush()
        return user

    def change_password(self, *, user_id: str, old_password: str, new_password: str,
                        trace_id: str = "") -> User:
        user = self.session.get(User, user_id)
        if user is None:
            raise Unauthenticated("账号不存在")
        if not verify_password(old_password, password_hash=user.password_hash,
                               salt=user.password_salt):
            self.audit.record(actor_id=user_id, action="deny", object_type="user_password",
                              object_id=user_id, outcome="deny", reason="原口令错误",
                              trace_id=trace_id)
            self.session.flush()
            raise Unauthenticated("原口令错误")
        if old_password == new_password:
            raise BusinessRule("新口令不能与原口令相同")
        return self.set_password(user_id=user_id, password=new_password, actor=user_id,
                                 must_change=False, trace_id=trace_id)

    # ---------------- 登录校验 ----------------

    def authenticate(self, *, user_id: str, password: str,
                     trace_id: str = "") -> User:
        user = self.session.get(User, user_id)
        if user is None or not user.active:
            self._deny(user_id, "账号不存在或已停用", trace_id)
            # 失败计数/拒绝审计必须独立落库：请求层遇异常会回滚，不能把安全计数一起滚掉
            self.session.commit()
            raise Unauthenticated("账号不存在或已停用")

        now = utcnow()
        locked = user.locked_until
        if locked is not None and locked.tzinfo is None:
            locked = locked.replace(tzinfo=timezone.utc)
        if locked is not None and now < locked:
            minutes = max(1, int((locked - now).total_seconds() // 60) + 1)
            raise RateLimited(f"账号已锁定，请约 {minutes} 分钟后再试", http_status=429)
        if locked is not None:
            user.locked_until = None
            user.failed_attempts = 0

        if not user.password_hash:
            if require_password():
                self._deny(user_id, "账号未设置口令", trace_id)
                self.session.commit()
                raise Unauthenticated("该账号未设置口令，请联系管理员设置")
            # DEV/TEST 演示路径：没有口令时仍按账号发令牌
            return user

        if not verify_password(password, password_hash=user.password_hash,
                               salt=user.password_salt):
            user.failed_attempts = int(user.failed_attempts or 0) + 1
            if user.failed_attempts >= LOCK_AFTER:
                user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                self._deny(user_id, f"连续失败 {LOCK_AFTER} 次，账号锁定 {LOCK_MINUTES} 分钟",
                           trace_id)
                self.session.commit()
                raise RateLimited(f"连续失败 {LOCK_AFTER} 次，账号已锁定 {LOCK_MINUTES} 分钟",
                                  http_status=429)
            self._deny(user_id, "口令错误", trace_id)
            self.session.commit()
            raise Unauthenticated("账号或口令不正确")

        user.failed_attempts = 0
        user.locked_until = None
        self.audit.record(actor_id=user_id, action="authorize", object_type="session",
                          object_id=user_id, outcome="allow", reason="登录成功",
                          after={"method": "password" if user.password_hash else "account-only"},
                          trace_id=trace_id)
        self.session.flush()
        return user

    # ---------------- 内部 ----------------

    def _deny(self, user_id: str, reason: str, trace_id: str) -> None:
        self.audit.record(actor_id=user_id or "anonymous", action="deny",
                          object_type="session", object_id=user_id or "anonymous",
                          outcome="deny", reason=reason, trace_id=trace_id)


def locked_until_of(user: User) -> datetime | None:
    """给界面/测试用：返回带时区的锁定时间。"""
    value = user.locked_until
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value
