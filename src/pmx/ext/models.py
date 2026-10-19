# -*- coding: utf-8 -*-
"""数据抽取域模型（EXT-01/02/03/05）。"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..gov.models import utcnow

IMPORT_KINDS = ("xpt", "csv", "xlsx")
STATUS_IMPORTED, STATUS_FAILED, STATUS_DUPLICATE = "imported", "failed", "duplicate"
SESSION_OPEN, SESSION_MERGED, SESSION_EXPIRED = "open", "merged", "expired"
SEVERITY_ERROR, SEVERITY_WARNING = "error", "warning"


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


class ImportRecord(Base):
    """一次导入尝试的留痕：成功、失败、重复都要有记录（EXT-01 验收②③④）。"""

    __tablename__ = "ext_import_record"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("imp"))
    project_id: Mapped[str] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(index=True)
    filename: Mapped[str] = mapped_column()
    sha256: Mapped[str] = mapped_column(index=True)
    size: Mapped[int] = mapped_column(default=0)
    object_key: Mapped[str] = mapped_column(default="")
    object_version: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(default=STATUS_IMPORTED, index=True)
    failure_reason: Mapped[str] = mapped_column(default="")
    evidence_path: Mapped[str] = mapped_column(default="")   # 失败现场保留位置
    actor: Mapped[str] = mapped_column(default="")
    trace_id: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class UploadSession(Base):
    """分片上传会话（EXT-03）：状态落 Redis（生产）/ 业务库（本地适配）。"""

    __tablename__ = "ext_upload_session"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("up"))
    project_id: Mapped[str] = mapped_column(index=True)
    filename: Mapped[str] = mapped_column()
    kind: Mapped[str] = mapped_column(default="")
    expected_sha256: Mapped[str] = mapped_column(default="")
    total_parts: Mapped[int] = mapped_column(default=0)
    received: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(default=SESSION_OPEN, index=True)
    actor: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class QcReport(Base):
    """质量校验报告：结论是 QG2 的判定输入，随产物归档（EXT-05 验收②）。"""

    __tablename__ = "ext_qc_report"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("qc"))
    project_id: Mapped[str] = mapped_column(index=True)
    dataset_code: Mapped[str] = mapped_column(index=True)
    ruleset_version: Mapped[str] = mapped_column()
    passed: Mapped[bool] = mapped_column(default=False, index=True)
    findings: Mapped[list] = mapped_column(JSON, default=list)
    source_sha256: Mapped[str] = mapped_column(default="")
    actor: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.get("severity") == SEVERITY_ERROR)
