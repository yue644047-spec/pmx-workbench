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
STATE_REVIEWED = "待批准"          # 复核人已签署，等待批准人
STATE_STALE, STATE_ARCHIVED = "已过期", "已归档"

# 报告模板（REP-01）：版本只增不改，生效版本每 code 只有一个
TPL_DRAFT, TPL_REVIEWED, TPL_EFFECTIVE, TPL_RETIRED = "草稿", "已复核", "生效", "已替代"
TPL_STATES = (TPL_DRAFT, TPL_REVIEWED, TPL_EFFECTIVE, TPL_RETIRED)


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
    # 复核签署：由**当前登录身份**写入，批准时必须与批准人不同（Part 11 11.200）
    reviewed_by: Mapped[str] = mapped_column(default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(default=None)
    review_opinion: Mapped[str] = mapped_column(default="")
    # 批准人同样固化在报告上：归档时直接取这两条记录，不再由请求体代填
    approved_by: Mapped[str] = mapped_column(default="")

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"


class ReportTemplate(Base):
    """报告模板（REP-01）：版本只增不改，改结构只能另存新版本。

    `sections` 是章节骨架，例如 [{"title": "摘要", "hint": "一段话"}...]。
    同一 code 允许多个版本共存，但**同时只有一个「生效」**；发布新版本会把
    旧版本标为「已替代」，已生成的历史报告仍指向它当时用的版本。
    """

    __tablename__ = "rep_template"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("tpl"))
    project_id: Mapped[str] = mapped_column(index=True)
    code: Mapped[str] = mapped_column(index=True)
    name: Mapped[str] = mapped_column(default="")
    version: Mapped[int] = mapped_column(default=1)
    sections: Mapped[list] = mapped_column(JSON, default=list)
    state: Mapped[str] = mapped_column(default=TPL_DRAFT, index=True)
    author: Mapped[str] = mapped_column(default="")
    reviewer: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(default=None)

    @property
    def ref(self) -> str:
        return f"{self.code}@{self.version}"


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
