# -*- coding: utf-8 -*-
"""报告域模型（REP-02 生成与一致性校验、REP-04 审批、REP-03 归档）。"""

from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..gov.models import utcnow

STATE_DRAFT, STATE_REVIEW, STATE_APPROVED = "草稿", "待复核", "已批准"
STATE_STALE, STATE_ARCHIVED = "已过期", "已归档"


def new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


class Report(Base):
    __tablename__ = "rep_report"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("rpt"))
    project_id: Mapped[str] = mapped_column(index=True)
    version: Mapped[int] = mapped_column(default=1)
    template_version: Mapped[str] = mapped_column(default="")
    state: Mapped[str] = mapped_column(default=STATE_DRAFT, index=True)
    author: Mapped[str] = mapped_column(default="")
    source_run_id: Mapped[str] = mapped_column(default="", index=True)   # 引用哪次分析运行
    values: Mapped[dict] = mapped_column(JSON, default=dict)             # 报告取值
    provenance: Mapped[dict] = mapped_column(JSON, default=dict)         # 取值 → L3 字段（溯源清单）
    sections: Mapped[list] = mapped_column(JSON, default=list)           # 段落（含 AI 起草标注）
    content_hash: Mapped[str] = mapped_column(default="")
    opinions: Mapped[list] = mapped_column(JSON, default=list)
    supersedes: Mapped[str] = mapped_column(default="")                  # 更正关系
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    approved_at: Mapped[datetime | None] = mapped_column(default=None)

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"


class ArchivePackage(Base):
    """归档包：生成后不可修改；更正产出新版本并在归档记录里标注更正关系。"""

    __tablename__ = "rep_archive"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("arc"))
    report_id: Mapped[str] = mapped_column(index=True)
    report_version: Mapped[int] = mapped_column(default=1)
    object_key: Mapped[str] = mapped_column(default="")
    object_version: Mapped[int] = mapped_column(default=1)
    content_hash: Mapped[str] = mapped_column(default="")
    size: Mapped[int] = mapped_column(default=0)
    correction_of: Mapped[str] = mapped_column(default="")     # 更正关系
    reexport_count: Mapped[int] = mapped_column(default=0)
    archived_by: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
