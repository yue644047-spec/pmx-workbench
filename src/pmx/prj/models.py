# -*- coding: utf-8 -*-
"""项目域模型（PRJ-01 项目建档与立项审批、PRJ-02 成员与角色分配、PRJ-03 状态流转）。

QG0 是全部受控实体的**物理准入前提**：项目未过 QG0 时，其下不得创建数据集与模型
（技术方案 PRJ-01 验收②）。项目状态机为 草稿 → 进行中 → 锁定 → 归档（PRJ-03）。

成员与角色**不在这里再建一张表**：项目成员就是治理域 `UserRole` 中 scope=project 的绑定，
这样「成员停用/离职即回收项目角色」只有一处实现（PRJ-02 验收②），不会两套数据打架。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..gov.models import utcnow

# QG0 状态
QG0_PENDING, QG0_APPROVED, QG0_REJECTED = "待审批", "已放行", "已驳回"
# 项目状态（PRJ-03）
STATE_DRAFT, STATE_ACTIVE, STATE_LOCKED, STATE_ARCHIVED = "草稿", "进行中", "锁定", "归档"
PROJECT_STATES = (STATE_DRAFT, STATE_ACTIVE, STATE_LOCKED, STATE_ARCHIVED)

# 允许的状态流转（PRJ-03：归档后只读，解冻走变更控制而非直接改状态）
STATE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    STATE_DRAFT: (STATE_ACTIVE,),
    STATE_ACTIVE: (STATE_LOCKED,),
    STATE_LOCKED: (STATE_ARCHIVED,),
    STATE_ARCHIVED: (),
}


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


class Project(Base):
    __tablename__ = "prj_project"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("prj"))
    code: Mapped[str] = mapped_column(unique=True, index=True)      # 项目编号（唯一）
    name: Mapped[str] = mapped_column()
    indication: Mapped[str] = mapped_column(default="")             # 适应症
    region: Mapped[str] = mapped_column(default="")                 # 法规辖区
    data_class: Mapped[str] = mapped_column(default="")             # 数据分级
    owner_id: Mapped[str] = mapped_column(default="")               # 项目负责人
    compliance_owner_id: Mapped[str] = mapped_column(default="")    # 合规责任人
    qg0_state: Mapped[str] = mapped_column(default=QG0_PENDING, index=True)
    state: Mapped[str] = mapped_column(default=STATE_DRAFT, index=True)
    created_by: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    approved_by: Mapped[str] = mapped_column(default="")
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    approval_comment: Mapped[str] = mapped_column(default="")
    archived_at: Mapped[datetime | None] = mapped_column(default=None)

    @property
    def qg0_passed(self) -> bool:
        return self.qg0_state == QG0_APPROVED

    @property
    def read_only(self) -> bool:
        return self.state == STATE_ARCHIVED
