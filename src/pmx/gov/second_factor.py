# -*- coding: utf-8 -*-
"""第二因素（TOTP）的登记、激活与签署前校验。

规则：
  * 必须先设置口令，才能启用二次认证（否则账号本身就没被核验过）；
  * 启用分两步：生成密钥 → 输入一次正确动态码才算激活；
  * 签署前校验会记录通过的步号，**同一动态码不能重放**；
  * 密钥不进入审计与日志，只记录「生成/激活/重置/校验通过/校验失败」。

边界：DEV/TEST 下未启用二次认证时，签署动作按原有行为执行（便于演示）；
VAL/PROD（或 PMX_REQUIRE_PASSWORD=1）下未启用则直接拒绝签署。
"""

from __future__ import annotations

from ..audit import AuditTrail
from ..config import require_password
from ..errors import BusinessRule, PlatformError, Unauthenticated
from .models import User
from .totp import generate_secret, provisioning_uri, verify


class SecondFactorService:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)

    def enroll(self, *, user_id: str, trace_id: str = "") -> tuple[str, str]:
        user = self._user(user_id)
        if not user.password_hash:
            raise BusinessRule("请先设置登录口令，再启用二次认证")
        secret = generate_secret()
        user.totp_secret = secret
        user.totp_enabled = False
        user.totp_last_step = 0
        self.audit.record(actor_id=user_id, action="permission_change",
                          object_type="user_totp", object_id=user_id,
                          reason="生成二次认证密钥", trace_id=trace_id,
                          after={"enabled": False})
        self.session.flush()
        return secret, provisioning_uri(secret, user_id)

    def activate(self, *, user_id: str, code: str, trace_id: str = "") -> None:
        user = self._user(user_id)
        if not user.totp_secret:
            raise BusinessRule("还没有生成二次认证密钥")
        ok, step = verify(user.totp_secret, code, last_step=user.totp_last_step)
        if not ok:
            self._deny(user_id, "二次认证激活失败：动态码不正确", trace_id)
            raise Unauthenticated("动态码不正确或已使用")
        user.totp_enabled = True
        user.totp_last_step = step
        self.audit.record(actor_id=user_id, action="permission_change",
                          object_type="user_totp", object_id=user_id,
                          reason="启用二次认证", trace_id=trace_id,
                          after={"enabled": True})
        self.session.flush()

    def reset(self, *, user_id: str, actor: str, trace_id: str = "") -> None:
        user = self._user(user_id)
        user.totp_secret = ""
        user.totp_enabled = False
        user.totp_last_step = 0
        self.audit.record(actor_id=actor, action="permission_change",
                          object_type="user_totp", object_id=user_id,
                          reason="重置二次认证（密钥已清除）", trace_id=trace_id,
                          after={"enabled": False})
        self.session.flush()

    def require(self, *, user_id: str, code: str, trace_id: str = "") -> bool:
        user = self._user(user_id)
        ok, step = verify(user.totp_secret, code, last_step=user.totp_last_step)
        if not ok:
            self._deny(user_id, "签署前二次认证失败", trace_id)
            raise Unauthenticated("动态码不正确或已使用")
        user.totp_last_step = step
        self.audit.record(actor_id=user_id, action="authorize", object_type="reauth",
                          object_id=user_id, outcome="allow",
                          reason="签署前二次认证通过", trace_id=trace_id)
        self.session.flush()
        return True

    # ---------------- 内部 ----------------

    def _user(self, user_id: str) -> User:
        user = self.session.get(User, user_id)
        if user is None:
            raise PlatformError(f"账号不存在：{user_id}")
        return user

    def _deny(self, user_id: str, reason: str, trace_id: str) -> None:
        self.audit.record(actor_id=user_id, action="deny", object_type="reauth",
                          object_id=user_id, outcome="deny", reason=reason,
                          trace_id=trace_id)
        # 与口令失败一样独立提交：请求抛错时审计与计数不能被回滚
        self.session.commit()


def require_reauthentication(session, *, user_id: str, code: str,
                             trace_id: str = "") -> bool:
    """签署类动作的统一闸门。

    返回 True 表示确实做了二次认证；False 表示当前环境/账号未启用（DEV 演示）。
    在强制口令环境下未启用直接拒绝——这是 11.200 的底线。
    """
    user = session.get(User, user_id)
    if user is None:
        raise Unauthenticated("账号不存在")
    if not user.totp_enabled:
        if require_password():
            raise Unauthenticated("签署前必须启用二次认证并输入动态码")
        return False
    return SecondFactorService(session).require(user_id=user_id, code=code,
                                                trace_id=trace_id)
