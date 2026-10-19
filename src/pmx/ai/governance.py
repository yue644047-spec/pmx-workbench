# -*- coding: utf-8 -*-
"""AI 产出治理（AI-10～AI-13）：初稿统一登记、定稿/驳回留痕、运营指标。

回答审计会问的两个问题：**「你们到底有没有人在看 AI 的输出」** 与 **「看的人是谁、什么时候」**。

设计的出发点：AI 初稿散在各处（报告段落、NER 实体、知识库答案、参数建议）时，
「未经人工定稿不得进入正式产物」就只能一处一处去写，漏一处就漏一处。
所以这里把 AI 产出**统一登记成一种凭证**，下游用 `enforce_finalized` 一处判定。

指标口径：
  * 定稿率 = 已定稿 / 全部登记；
  * 驳回率 = 已驳回 / 全部登记；
  * 待办积压 = 待定稿条数（治理看板的核心数）。
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..errors import BusinessRule
from ..gov.models import utcnow

KINDS = ("报告段落", "NER实体", "知识库答案", "参数建议")
STATE_PENDING, STATE_FINAL, STATE_REJECTED = "待定稿", "已定稿", "已驳回"


def _new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


class AiArtifact(Base):
    """一条 AI 产出凭证：它是什么、从哪来、谁定的稿。"""

    __tablename__ = "ai_artifact"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("art"))
    project_id: Mapped[str] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(index=True)
    source_ref: Mapped[str] = mapped_column(index=True)      # 它挂在哪（报告 id / 抽取单 id…）
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    ai_call_id: Mapped[str] = mapped_column(default="")      # 关联 AI 网关调用（可回溯到模型）
    model: Mapped[str] = mapped_column(default="")
    state: Mapped[str] = mapped_column(default=STATE_PENDING, index=True)
    decided_by: Mapped[str] = mapped_column(default="")
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    reason: Mapped[str] = mapped_column(default="")
    created_by: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AiGovernance:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)

    # ---------------- 登记 ----------------

    def register(self, *, project_id: str, kind: str, source_ref: str, payload: dict[str, Any],
                 actor: str, ai_call_id: str = "", model: str = "",
                 trace_id: str = "") -> AiArtifact:
        if kind not in KINDS:
            raise BusinessRule(f"未知 AI 产出类型：{kind}（限 {KINDS}）")
        artifact = AiArtifact(project_id=project_id, kind=kind, source_ref=source_ref,
                              payload=dict(payload), ai_call_id=ai_call_id, model=model,
                              created_by=actor)
        self.session.add(artifact)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="ai_artifact",
                          object_id=artifact.id, trace_id=trace_id,
                          after={"kind": kind, "source": source_ref, "model": model,
                                 "ai_call": ai_call_id})
        self.session.flush()
        return artifact

    # ---------------- 定稿 / 驳回 ----------------

    def finalize(self, *, artifact_id: str, actor: str, note: str = "",
                 trace_id: str = "") -> AiArtifact:
        artifact = self.get(artifact_id)
        if artifact.state != STATE_PENDING:
            raise BusinessRule(f"该 AI 产出已是「{artifact.state}」，不能重复定稿")
        artifact.state, artifact.decided_by, artifact.decided_at = STATE_FINAL, actor, utcnow()
        if note:
            artifact.reason = note
        self.session.flush()
        self.audit.record(actor_id=actor, action="sign", object_type="ai_artifact",
                          object_id=artifact.id, trace_id=trace_id,
                          reason=note or "人工定稿",
                          after={"kind": artifact.kind, "state": STATE_FINAL})
        self.session.flush()
        return artifact

    def reject(self, *, artifact_id: str, actor: str, reason: str,
               trace_id: str = "") -> AiArtifact:
        if not reason:
            raise BusinessRule("驳回 AI 产出必须写明原因（否则无法改进模型与提示词）")
        artifact = self.get(artifact_id)
        artifact.state, artifact.decided_by, artifact.decided_at = (
            STATE_REJECTED, actor, utcnow())
        artifact.reason = reason
        self.session.flush()
        self.audit.record(actor_id=actor, action="deny", object_type="ai_artifact",
                          object_id=artifact.id, outcome="deny", reason=reason,
                          trace_id=trace_id)
        self.session.flush()
        return artifact

    # ---------------- 下游判定（一处判定，处处生效） ----------------

    def enforce_finalized(self, *, source_ref: str, hint: str = "") -> None:
        """正式产物引用 AI 产出前调用：只要还有未定稿的，就拦下。"""
        pending = [a for a in self._by_source(source_ref) if a.state == STATE_PENDING]
        if pending:
            raise BusinessRule(
                f"{source_ref} 仍有 {len(pending)} 条 AI 初稿未人工定稿"
                f"（{pending[0].kind} 等），不得进入正式产物。{hint}".strip())

    def finalization_status(self, *, source_ref: str) -> dict[str, Any]:
        rows = self._by_source(source_ref)
        return {"source_ref": source_ref, "total": len(rows),
                "pending": sum(1 for r in rows if r.state == STATE_PENDING),
                "finalized": sum(1 for r in rows if r.state == STATE_FINAL),
                "rejected": sum(1 for r in rows if r.state == STATE_REJECTED),
                "deciders": sorted({r.decided_by for r in rows if r.decided_by})}

    # ---------------- 队列与指标 ----------------

    def pending(self, *, project_id: str | None = None,
                kind: str | None = None) -> list[AiArtifact]:
        stmt = select(AiArtifact).where(AiArtifact.state == STATE_PENDING)
        if project_id:
            stmt = stmt.where(AiArtifact.project_id == project_id)
        if kind:
            stmt = stmt.where(AiArtifact.kind == kind)
        return list(self.session.execute(stmt.order_by(AiArtifact.created_at)).scalars())

    def stats(self, *, project_id: str) -> dict[str, Any]:
        """运营指标：定稿率、驳回率、待办积压（按类型细分）。"""
        rows = list(self.session.execute(
            select(AiArtifact).where(AiArtifact.project_id == project_id)).scalars())
        by_kind: dict[str, dict[str, Any]] = {}
        for kind in KINDS:
            subset = [r for r in rows if r.kind == kind]
            if not subset:
                continue
            finalized = sum(1 for r in subset if r.state == STATE_FINAL)
            rejected = sum(1 for r in subset if r.state == STATE_REJECTED)
            by_kind[kind] = {
                "total": len(subset), "finalized": finalized, "rejected": rejected,
                "pending": sum(1 for r in subset if r.state == STATE_PENDING),
                "finalization_rate": round(finalized / len(subset), 4),
                "rejection_rate": round(rejected / len(subset), 4),
            }
        total = len(rows)
        finalized = sum(1 for r in rows if r.state == STATE_FINAL)
        rejected = sum(1 for r in rows if r.state == STATE_REJECTED)
        return {"project_id": project_id, "total": total, "finalized": finalized,
                "rejected": rejected,
                "pending": sum(1 for r in rows if r.state == STATE_PENDING),
                "finalization_rate": round(finalized / total, 4) if total else 0.0,
                "rejection_rate": round(rejected / total, 4) if total else 0.0,
                "by_kind": by_kind,
                "note": ("定稿率过低说明 AI 产出没人看，须在治理例会上过；"
                         "驳回率过高说明提示词或数据要改")}

    # ---------------- 查询 ----------------

    def get(self, artifact_id: str) -> AiArtifact:
        row = self.session.get(AiArtifact, artifact_id)
        if row is None:
            raise BusinessRule(f"AI 产出凭证不存在：{artifact_id}")
        return row

    def _by_source(self, source_ref: str) -> list[AiArtifact]:
        return list(self.session.execute(
            select(AiArtifact).where(AiArtifact.source_ref == source_ref)).scalars())
