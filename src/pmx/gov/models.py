# -*- coding: utf-8 -*-
"""治理域模型（GOV-01 用户与角色、GOV-02 权限矩阵）。

角色与职责分离的口径来自设计方案 5.1.1 与 5.2.1：
  八类系统角色 = 系统管理员、项目负责人、建模科学家、数据管理员、审阅人、批准人、审计员、只读访客；
  三级分离     = 编制 → 复核 → 批准，同一用户不得对同一实体既编制又复核，也不得既复核又批准。

权限矩阵按「角色 × 能力」组织，**白名单原则**：矩阵未覆盖的能力一律拒绝
（错误码 GOV.MATRIX_NOT_COVERED）；矩阵本身版本化，变更须经四眼复核后方可生效。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base

SYSTEM_ROLES: tuple[str, ...] = (
    "系统管理员", "项目负责人", "建模科学家", "数据管理员",
    "审阅人", "批准人", "审计员", "只读访客",
)

# 角色 → 承担的三级职责；不在表内的角色（系统管理员/审计员/只读访客）不参与签署链
DUTY_STAGE: dict[str, str] = {
    "建模科学家": "编制",
    "数据管理员": "编制",
    "审阅人": "复核",
    "批准人": "批准",
    "项目负责人": "批准",
}

# 互斥的职责组合（设计方案 5.2.1 明列两对）
CONFLICT_PAIRS: tuple[tuple[str, str], ...] = (("编制", "复核"), ("复核", "批准"))

MATRIX_DRAFT, MATRIX_REVIEWED, MATRIX_APPROVED = "draft", "reviewed", "approved"
MATRIX_STATUS = (MATRIX_DRAFT, MATRIX_REVIEWED, MATRIX_APPROVED)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "gov_user"

    id: Mapped[str] = mapped_column(primary_key=True)          # 账号标识（外部身份源用户名）
    display_name: Mapped[str] = mapped_column(default="")
    department: Mapped[str] = mapped_column(default="")        # ABAC 用户属性（设计方案 5.1.2）
    qualified: Mapped[bool] = mapped_column(default=False)     # 资质认证状态（ABAC 属性）
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    disabled_at: Mapped[datetime | None] = mapped_column(default=None)
    session_epoch: Mapped[int] = mapped_column(default=0)      # 递增即让既有会话在下次刷新时失效
    # 口令（Part 11 / 11.100 / 11.300）：只存 PBKDF2 派生值与随机盐，不存明文
    password_hash: Mapped[str] = mapped_column(default="")
    password_salt: Mapped[str] = mapped_column(default="")
    password_updated_at: Mapped[datetime | None] = mapped_column(default=None)
    failed_attempts: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None] = mapped_column(default=None)
    must_change_password: Mapped[bool] = mapped_column(default=False)
    # 二次认证（TOTP）：密钥不写审计；启用后签署动作须当场校验动态码
    totp_secret: Mapped[str] = mapped_column(default="")
    totp_enabled: Mapped[bool] = mapped_column(default=False)
    totp_last_step: Mapped[int] = mapped_column(default=0)      # 防重放

    roles: Mapped[list["UserRole"]] = relationship(back_populates="user",
                                                   cascade="all, delete-orphan")


class UserRole(Base):
    __tablename__ = "gov_user_role"
    __table_args__ = (UniqueConstraint("user_id", "role", "project_id", name="uq_user_role_scope"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("gov_user.id"), index=True)
    role: Mapped[str] = mapped_column(index=True)
    scope: Mapped[str] = mapped_column(default="global")       # global / project
    project_id: Mapped[str] = mapped_column(default="")
    granted_by: Mapped[str] = mapped_column(default="")
    granted_at: Mapped[datetime] = mapped_column(default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)

    user: Mapped[User] = relationship(back_populates="roles")

    @property
    def active(self) -> bool:
        return self.revoked_at is None


class MatrixVersion(Base):
    """权限矩阵版本：草稿 → 已复核 → 已生效；只有生效版本参与求值。"""

    __tablename__ = "gov_matrix_version"

    version: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(default=MATRIX_DRAFT)
    author_id: Mapped[str] = mapped_column(default="")
    reviewer_id: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(default=None)

    entries: Mapped[list["PermissionEntry"]] = relationship(back_populates="matrix",
                                                            cascade="all, delete-orphan")


class PermissionEntry(Base):
    """角色 × 能力 → 允许/拒绝。能力名用「域.资源.动作」，如 prj.project.create。"""

    __tablename__ = "gov_permission_entry"
    __table_args__ = (UniqueConstraint("version", "role", "capability", name="uq_perm_entry"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(ForeignKey("gov_matrix_version.version"), index=True)
    role: Mapped[str] = mapped_column(index=True)
    capability: Mapped[str] = mapped_column(index=True)
    effect: Mapped[str] = mapped_column(default="allow")       # allow / deny

    matrix: Mapped[MatrixVersion] = relationship(back_populates="entries")
