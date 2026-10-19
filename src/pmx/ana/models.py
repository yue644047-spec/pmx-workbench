# -*- coding: utf-8 -*-
"""分析域模型（ANA-01 探索、ANA-02 NCA）。"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..gov.models import utcnow

KIND_EXPLORE, KIND_NCA = "explore", "nca"
RUN_DONE, RUN_FAILED = "已完成", "失败"


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


class AnalysisRun(Base):
    """一次分析运行的完整留痕：参数、结论、告警、耗时与引擎版本。"""

    __tablename__ = "ana_run"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("ana"))
    project_id: Mapped[str] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(index=True)
    task_id: Mapped[str] = mapped_column(default="", index=True)     # 关联运行域任务
    dataset_code: Mapped[str] = mapped_column(index=True)
    dataset_version: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(default=RUN_DONE)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    elapsed_ms: Mapped[float] = mapped_column(default=0.0)
    engine_ref: Mapped[str] = mapped_column(default="")             # 复现三要素之一
    created_by: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class NcaResultRow(Base):
    """逐个体 NCA 结果。不可报的个体照样留行，但 `reportable=False`（ANA-02 验收③）。"""

    __tablename__ = "ana_nca_result"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(index=True)
    subject_id: Mapped[str] = mapped_column(index=True)
    reportable: Mapped[bool] = mapped_column(default=False, index=True)
    reason: Mapped[str] = mapped_column(default="")
    points_used: Mapped[int] = mapped_column(default=0)
    params: Mapped[dict] = mapped_column(JSON, default=dict)


class OutlierDecision(Base):
    """离群点/异常标记的处置决定：须人工签署才生效（ANA-01 验收④）。"""

    __tablename__ = "ana_outlier_decision"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(index=True)
    subject_id: Mapped[str] = mapped_column(default="")
    row_ref: Mapped[str] = mapped_column(default="")
    decision: Mapped[str] = mapped_column(default="")
    signed_by: Mapped[str] = mapped_column(default="")
    signed_at: Mapped[datetime] = mapped_column(default=utcnow)
    note: Mapped[str] = mapped_column(default="")
