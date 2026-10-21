# -*- coding: utf-8 -*-
"""运行域模型（RUN-01 任务提交与参数校验；4.1 引擎注册口径）。"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..gov.models import utcnow

STATUS_REGISTERED, STATUS_DISABLED = "registered", "disabled"
TASK_QUEUED, TASK_RUNNING, TASK_DONE, TASK_FAILED = "排队中", "运行中", "完成", "失败"
# 取消是**终态**：取消后不再推进，只能重跑（重跑会新建一次尝试，原记录保持原样）。
TASK_CANCELLED = "已取消"
TASK_TERMINAL = (TASK_DONE, TASK_FAILED, TASK_CANCELLED)
TASK_TYPES = ("NCA", "NLME", "PBPK", "PBBM", "贝叶斯", "QSP", "优化", "模型模拟")
PRIORITIES = ("生产", "验证", "探索")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


class Engine(Base):
    """引擎版本注册（技术方案 4.1）。

    注册信息含能力声明、输入输出契约与资源画像三项——缺任一项即注册无效（不入调度）。
    `verified` 表示基准验证是否通过；未通过验证的版本禁止承接正式任务。
    """

    __tablename__ = "run_engine"

    id: Mapped[int] = mapped_column(primary_key=True)
    engine_code: Mapped[str] = mapped_column(index=True)
    version: Mapped[str] = mapped_column(index=True)               # 语义化版本
    capability: Mapped[dict] = mapped_column(JSON, default=dict)
    io_contract: Mapped[dict] = mapped_column(JSON, default=dict)
    resource_profile: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(default=STATUS_REGISTERED, index=True)
    verified: Mapped[bool] = mapped_column(default=False, index=True)
    verification_report: Mapped[str] = mapped_column(default="")
    verified_at: Mapped[datetime | None] = mapped_column(default=None)
    registered_by: Mapped[str] = mapped_column(default="")
    registered_at: Mapped[datetime] = mapped_column(default=utcnow)

    @property
    def ref(self) -> str:
        return f"{self.engine_code}@{self.version}"


class RunTask(Base):
    __tablename__ = "run_task"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("task"))
    project_id: Mapped[str] = mapped_column(index=True)
    task_type: Mapped[str] = mapped_column(index=True)
    engine_code: Mapped[str] = mapped_column()
    engine_version: Mapped[str] = mapped_column()
    dataset_code: Mapped[str] = mapped_column()
    dataset_version: Mapped[int] = mapped_column(default=1)
    model_ref: Mapped[str] = mapped_column(default="")
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    priority: Mapped[str] = mapped_column(default="生产")
    status: Mapped[str] = mapped_column(default=TASK_QUEUED, index=True)
    fingerprint: Mapped[str] = mapped_column(unique=True, index=True)
    submitted_by: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    # 复现三要素（4.1）：提交时登记，运行结束由运行服务补齐环境快照
    engine_ref: Mapped[str] = mapped_column(default="")
    data_hash: Mapped[str] = mapped_column(default="")
    environment_snapshot: Mapped[str] = mapped_column(default="")
    # 生命周期：重跑产生新尝试并指回原任务；取消原因必须留下（谁取消、为什么）
    retry_of: Mapped[str] = mapped_column(default="")
    attempt: Mapped[int] = mapped_column(default=1)
    cancel_reason: Mapped[str] = mapped_column(default="")
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
    # 执行结果（RUN-01 的「结果」不再只存在于引擎日志里）
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    failure_detail: Mapped[str] = mapped_column(default="")
    executed_by: Mapped[str] = mapped_column(default="")
