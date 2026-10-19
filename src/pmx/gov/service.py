# -*- coding: utf-8 -*-
"""治理域服务：GOV-01 用户与角色、GOV-02 权限矩阵。

两条必须由系统强制（不能靠流程约定）的规则：
  * 角色互斥：同一账号不得同时持有互斥职责的角色，冲突时返回**冲突角色对清单**；
  * 白名单：矩阵未覆盖的能力一律拒绝，且每次权限决策都进审计追踪（设计方案 5.1.3）。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime

from sqlalchemy import select

from ..audit import AuditTrail
from ..errors import AuthDenied, MatrixNotCovered, PlatformError, RoleConflict
from .models import (CONFLICT_PAIRS, DUTY_STAGE, MATRIX_APPROVED, MATRIX_DRAFT, MATRIX_REVIEWED,
                     MatrixVersion, PermissionEntry, SYSTEM_ROLES, User, UserRole, utcnow)


def duty_stage(role: str) -> str | None:
    return DUTY_STAGE.get(role)


def conflicting_pairs(roles: Iterable[str]) -> list[tuple[str, str]]:
    """返回互斥的角色对清单（用于错误响应，不只说"冲突"）。"""
    stages: dict[str, list[str]] = {}
    for role in roles:
        stage = duty_stage(role)
        if stage:
            stages.setdefault(stage, []).append(role)
    pairs: list[tuple[str, str]] = []
    for left, right in CONFLICT_PAIRS:
        for a in stages.get(left, []):
            for b in stages.get(right, []):
                pairs.append((a, b))
    return pairs


class GovernanceService:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)

    # ---------------- GOV-01 用户与角色 ----------------

    def create_user(self, *, user_id: str, display_name: str = "", department: str = "",
                    qualified: bool = False, actor: str = "system") -> User:
        user = User(id=user_id, display_name=display_name or user_id,
                    department=department, qualified=qualified)
        self.audit.record(actor_id=actor, action="create", object_type="user", object_id=user_id,
                          after={"user_id": user_id, "department": department,
                                 "qualified": qualified})
        self.session.add(user)
        self.session.flush()
        return user

    def disable_user(self, *, user_id: str, actor: str) -> User:
        """停用账号：会话纪元 +1，既有会话在下次令牌刷新时失效（GOV-01 验收①）。"""
        user = self._user(user_id)
        user.active = False
        user.disabled_at = utcnow()
        user.session_epoch += 1
        self.session.execute(
            select(UserRole).where(UserRole.user_id == user_id, UserRole.revoked_at.is_(None)))
        for link in self.session.execute(
                select(UserRole).where(UserRole.user_id == user_id,
                                       UserRole.revoked_at.is_(None))).scalars():
            link.revoked_at = utcnow()
        self.audit.record(actor_id=actor, action="session_terminate", object_type="user",
                          object_id=user_id, reason="账号停用，既有会话作废",
                          after={"active": False, "session_epoch": user.session_epoch})
        self.session.flush()
        return user

    def refresh_token(self, *, user_id: str, actor: str | None = None) -> dict:
        """模拟令牌刷新：停用账号刷新即 401，并留下会话终止审计（GOV-01 验收①）。"""
        user = self.session.get(User, user_id)
        if user is None or not user.active:
            self.audit.record_standalone(actor_id=actor or user_id, action="deny", object_type="session",
                              object_id=user_id, outcome="deny", reason="账号已停用，拒绝刷新")
            self.session.flush()
            raise AuthDenied("账号已停用，令牌刷新被拒绝")
        return {"user_id": user_id, "session_epoch": user.session_epoch}

    def grant_role(self, *, user_id: str, role: str, actor: str, scope: str = "global",
                   project_id: str = "") -> UserRole:
        """授予角色：八类角色校验 + 互斥校验 + 审计（GOV-01、PRJ-02）。"""
        if role not in SYSTEM_ROLES:
            raise PlatformError(f"未知系统角色：{role}（仅限八类系统角色）")
        user = self._user(user_id)
        if not user.active:
            raise AuthDenied("账号已停用，不能授予角色")
        current = self.effective_roles(user_id, project_id) | self.effective_roles(user_id, "")
        pairs = conflicting_pairs(current | {role})
        if pairs:
            detail = "；".join(f"{a} 与 {b}" for a, b in pairs)
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="user_role",
                              object_id=user_id, outcome="deny",
                              reason=f"角色互斥：{detail}",
                              after={"role": role, "conflicts": pairs})
            self.session.flush()
            raise RoleConflict(f"角色互斥，拒绝授予：{detail}",
                               errors=[{"field": "role", "message": f"{a} 与 {b} 互斥"}
                                       for a, b in pairs])
        existing = self.session.execute(
            select(UserRole).where(UserRole.user_id == user_id, UserRole.role == role,
                                   UserRole.project_id == project_id,
                                   UserRole.revoked_at.is_(None))).scalar_one_or_none()
        if existing is not None:
            return existing          # 已存在同一条生效绑定，幂等返回（初始化脚本可重复执行）
        link = UserRole(user_id=user_id, role=role, scope=scope, project_id=project_id,
                        granted_by=actor)
        self.session.add(link)
        self.audit.record(actor_id=actor, action="permission_change", object_type="user_role",
                          object_id=user_id, reason="授予角色",
                          before={"roles": sorted(current)},
                          after={"roles": sorted(current | {role}), "granted": role,
                                 "scope": scope, "project_id": project_id})
        self.session.flush()
        return link

    def revoke_role(self, *, user_id: str, role: str, actor: str, project_id: str = "") -> None:
        stmt = select(UserRole).where(UserRole.user_id == user_id, UserRole.role == role,
                                      UserRole.project_id == project_id,
                                      UserRole.revoked_at.is_(None))
        link = self.session.execute(stmt).scalar_one_or_none()
        if link is None:
            raise PlatformError(f"未找到待回收的角色绑定：{user_id}/{role}")
        link.revoked_at = utcnow()
        self.audit.record(actor_id=actor, action="permission_change", object_type="user_role",
                          object_id=user_id, reason="回收角色",
                          before={"role": role, "project_id": project_id},
                          after={"revoked_at": link.revoked_at.isoformat()})
        self.session.flush()

    def effective_roles(self, user_id: str, project_id: str = "") -> set[str]:
        stmt = select(UserRole).where(UserRole.user_id == user_id, UserRole.revoked_at.is_(None))
        if project_id:
            stmt = stmt.where(UserRole.project_id.in_(["", project_id]))
        else:
            stmt = stmt.where(UserRole.project_id == "")
        return {link.role for link in self.session.execute(stmt).scalars()}

    def project_roles(self, project_id: str) -> list[UserRole]:
        """某项目范围内仍生效的角色绑定（项目成员视图的数据来源）。"""
        return list(self.session.execute(
            select(UserRole).where(UserRole.project_id == project_id,
                                   UserRole.revoked_at.is_(None))).scalars())

    # ---------------- GOV-02 权限矩阵 ----------------

    def draft_matrix(self, *, author: str, entries: Sequence[tuple[str, str, str]]) -> MatrixVersion:
        """起草矩阵版本：entries = [(role, capability, effect)]。"""
        last = self.session.execute(
            select(MatrixVersion).order_by(MatrixVersion.version.desc()).limit(1)
        ).scalar_one_or_none()
        version = MatrixVersion(version=(last.version + 1) if last else 1,
                                status=MATRIX_DRAFT, author_id=author)
        self.session.add(version)
        self.session.flush()
        for role, capability, effect in entries:
            if role not in SYSTEM_ROLES:
                raise PlatformError(f"矩阵含未知角色：{role}")
            self.session.add(PermissionEntry(version=version.version, role=role,
                                             capability=capability, effect=effect))
        self.audit.record(actor_id=author, action="permission_change",
                          object_type="permission_matrix", object_id=str(version.version),
                          reason="起草权限矩阵", after={"entries": len(entries)})
        self.session.flush()
        return version

    def review_matrix(self, *, version: int, reviewer: str) -> MatrixVersion:
        mv = self._matrix(version)
        if reviewer == mv.author_id:
            raise RoleConflict("编制人不得复核自己起草的权限矩阵")
        mv.status = MATRIX_REVIEWED
        mv.reviewer_id = reviewer
        self.audit.record(actor_id=reviewer, action="approve", object_type="permission_matrix",
                          object_id=str(version), reason="复核权限矩阵")
        self.session.flush()
        return mv

    def publish_matrix(self, *, version: int, actor: str) -> MatrixVersion:
        """只有已复核的版本才能生效（GOV-02 验收③）。"""
        mv = self._matrix(version)
        if mv.status != MATRIX_REVIEWED:
            raise PlatformError("权限矩阵未经复核，不可生效")
        mv.status = MATRIX_APPROVED
        mv.published_at = utcnow()
        self.audit.record(actor_id=actor, action="permission_change",
                          object_type="permission_matrix", object_id=str(version),
                          reason="矩阵生效")
        self.session.flush()
        return mv

    def active_matrix(self) -> MatrixVersion | None:
        return self.session.execute(
            select(MatrixVersion).where(MatrixVersion.status == MATRIX_APPROVED)
            .order_by(MatrixVersion.version.desc()).limit(1)).scalar_one_or_none()

    def check(self, *, user_id: str, capability: str, project_id: str = "",
              trace_id: str = "") -> None:
        """能力判定：不允许就抛；每次决策都进审计（允许记 authorize，拒绝记 deny）。"""
        user = self.session.get(User, user_id)
        roles = self.effective_roles(user_id, project_id) if user and user.active else set()
        matrix = self.active_matrix()
        entries = []
        if matrix is not None:
            entries = list(self.session.execute(
                select(PermissionEntry).where(PermissionEntry.version == matrix.version,
                                              PermissionEntry.capability == capability,
                                              PermissionEntry.role.in_(roles or [""]))
            ).scalars())
        if not roles:
            self._deny(user_id, capability, "账号不存在、已停用或无有效角色", trace_id)
            raise AuthDenied("无权访问")
        if not entries:
            self._deny(user_id, capability, "权限矩阵未覆盖该能力", trace_id)
            raise MatrixNotCovered("权限矩阵未覆盖该能力，按白名单原则拒绝")
        if any(e.effect != "allow" for e in entries):
            self._deny(user_id, capability, "矩阵中该角色为拒绝", trace_id)
            raise AuthDenied("无权访问")
        self.audit.record(actor_id=user_id, action="authorize", object_type="capability",
                          object_id=capability, outcome="allow",
                          actor_roles="、".join(sorted(roles)), trace_id=trace_id)
        self.session.flush()

    def _deny(self, user_id: str, capability: str, reason: str, trace_id: str = "") -> None:
        self.audit.record_standalone(actor_id=user_id, action="deny", object_type="capability",
                          object_id=capability, outcome="deny", reason=reason,
                          trace_id=trace_id)
        self.session.flush()

    # ---------------- 内部 ----------------

    def _user(self, user_id: str) -> User:
        user = self.session.get(User, user_id)
        if user is None:
            raise PlatformError(f"账号不存在：{user_id}")
        return user

    def _matrix(self, version: int) -> MatrixVersion:
        mv = self.session.get(MatrixVersion, version)
        if mv is None:
            raise PlatformError(f"权限矩阵版本不存在：{version}")
        return mv



    def is_allowed(self, *, user_id: str, capability: str,
                   project_id: str | None = None) -> bool:
        """**静默**判定：只回答「这个账号有没有这个能力」，不写拒绝审计。

        为什么需要它：像"前端该显示哪些入口"这类**查询自身权限**的动作，
        如果每隐藏一项就写一条拒绝审计，审计表会被噪音淹没（一个页面加载 8 条），
        在 SQLite 下还会引发写锁冲突。真正的业务越权仍走 check()，留痕不变。
        """
        # 直接复算判定，**不调用 check()**：check 会写 authorize/deny 审计，
        # 而"看一眼能不能进"本身不是业务操作。判定逻辑与 check 保持一致。
        user = self.session.get(User, user_id)
        if user is None or not user.active:
            return False
        roles = self.effective_roles(user_id, project_id or "")
        if not roles:
            return False
        matrix = self.active_matrix()
        if matrix is None:
            return False
        entries = list(self.session.execute(
            select(PermissionEntry).where(PermissionEntry.version == matrix.version,
                                         PermissionEntry.capability == capability,
                                         PermissionEntry.role.in_(roles))).scalars())
        return bool(entries) and all(entry.effect == "allow" for entry in entries)

def describe_roles() -> list[dict[str, str | None]]:
    """八类系统角色及各自承担的三级职责。"""
    return [{"role": r, "duty": duty_stage(r)} for r in SYSTEM_ROLES]


def elapsed_days(start: datetime | None, end: datetime | None = None) -> int:
    if start is None:
        return 0
    return ((end or utcnow()) - start).days
