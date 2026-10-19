# -*- coding: utf-8 -*-
"""ANA-14 分析结果评审（QG5）。

对齐 V2.1 验收标准：
  ① 结果与 SAP 不一致且无偏离说明时，放行被拒并列出不一致项；
  ② 偏离须由**复核人**确认，不能由编制人自述（角色互斥由系统校验）；
  ③ SAP 事后修改须走变更控制并触发重新评审，未重新评审不得放行；
  ④ 四眼复核签署、偏离说明与放行记录均进审计追踪。

放行本身走质量门状态机（GOV-07 的 QG5），本模块只负责「评审前该准备什么证据」。
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..errors import AuthDenied, BusinessRule, PlatformError, RoleConflict
from ..gov.models import utcnow
from ..gov.quality import QualityGateService

STATE_EFFECTIVE, STATE_SUPERSEDED = "生效中", "已作废"
DEV_PENDING, DEV_CONFIRMED, DEV_REJECTED = "待确认", "已确认", "已驳回"


def _new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


class AnalysisPlan(Base):
    """预设分析计划（SAP）：结果必须逐项对照它。"""

    __tablename__ = "ana_plan"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("sap"))
    project_id: Mapped[str] = mapped_column(index=True)
    version: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(default=STATE_EFFECTIVE, index=True)
    items: Mapped[dict] = mapped_column(JSON, default=dict)   # 分析项 → 预设结论/参数期望
    author: Mapped[str] = mapped_column(default="")
    change_request: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    @property
    def ref(self) -> str:
        return f"SAP@{self.version}"


class DeviationNote(Base):
    """偏离说明：由提出人记录，必须由**复核人**确认才有效。"""

    __tablename__ = "ana_deviation"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("dev"))
    run_id: Mapped[str] = mapped_column(index=True)
    item: Mapped[str] = mapped_column()
    expected: Mapped[str] = mapped_column(default="")
    observed: Mapped[str] = mapped_column(default="")
    reason: Mapped[str] = mapped_column(default="")
    raised_by: Mapped[str] = mapped_column(default="")
    confirmed_by: Mapped[str] = mapped_column(default="")
    status: Mapped[str] = mapped_column(default=DEV_PENDING, index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AnalysisReview(Base):
    """一次 QG5 评审：对照 SAP 的结论 + 偏离清单 + 四眼签署。"""

    __tablename__ = "ana_review"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("rev"))
    run_id: Mapped[str] = mapped_column(index=True)
    plan_id: Mapped[str] = mapped_column(default="")
    state: Mapped[str] = mapped_column(default="编制中", index=True)
    mismatches: Mapped[list] = mapped_column(JSON, default=list)
    author: Mapped[str] = mapped_column(default="")
    reviewer: Mapped[str] = mapped_column(default="")
    approver: Mapped[str] = mapped_column(default="")
    reviews_required: Mapped[bool] = mapped_column(default=True)
    opinions: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    released_at: Mapped[datetime | None] = mapped_column(default=None)


class ReviewService:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)
        self.gates = QualityGateService(session)

    # ---------------- SAP ----------------

    def create_plan(self, *, project_id: str, items: dict[str, Any], author: str,
                    trace_id: str = "") -> AnalysisPlan:
        if not items:
            raise BusinessRule("SAP 不能为空：没有任何预设分析项就无法对照")
        version = 1 + max([p.version for p in self._plans(project_id)] or [0])
        plan = AnalysisPlan(project_id=project_id, version=version, items=dict(items),
                            author=author)
        self.session.add(plan)
        self.audit.record(actor_id=author, action="create", object_type="analysis_plan",
                          object_id=plan.ref, trace_id=trace_id,
                          after={"items": list(items)})
        self.session.flush()
        return plan

    def amend_plan(self, *, plan_id: str, items: dict[str, Any], actor: str,
                   change_request: str, trace_id: str = "") -> AnalysisPlan:
        """③ SAP 事后修改：必须带变更单号；旧版作废，相关评审全部退回重评。"""
        if not change_request:
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="analysis_plan", object_id=plan_id,
                                         outcome="deny", reason="SAP 修改缺少变更单号",
                                         trace_id=trace_id)
            raise AuthDenied("SAP 事后修改须走变更控制（缺少变更单号）")
        old = self.session.get(AnalysisPlan, plan_id)
        if old is None:
            raise BusinessRule(f"SAP 不存在：{plan_id}")
        old.status = STATE_SUPERSEDED
        new = AnalysisPlan(project_id=old.project_id, version=old.version + 1,
                           items=dict(items), author=actor, change_request=change_request)
        self.session.add(new)
        # 未重新评审不得放行：把引用旧 SAP 的评审退回编制，并让已放行的 QG5 门回退
        reopened = []
        for review in self.session.execute(select(AnalysisReview).where(
                AnalysisReview.plan_id == plan_id)).scalars():
            review.state = "编制中"
            review.reviews_required = True
            review.released_at = None
            review.opinions = [*review.opinions,
                               {"actor": actor, "at": utcnow().isoformat(),
                                "text": f"SAP 变更为 {new.ref}（{change_request}），须重新评审"}]
            reopened.append(review.id)
            for gate in self.gates._records_of("analysis_run", review.run_id):
                if gate.gate == "QG5" and gate.state == "已放行":
                    self.gates.withdraw_evidence(
                        gate.id, actor=actor,
                        reason=f"SAP 变更（{change_request}），QG5 放行作废须重新评审")
        self.audit.record(actor_id=actor, action="update", object_type="analysis_plan",
                          object_id=new.ref, trace_id=trace_id,
                          reason=f"SAP 事后修改，变更单 {change_request}",
                          after={"superseded": old.ref, "reopened_reviews": reopened})
        self.session.flush()
        return new

    # ---------------- 评审 ----------------

    def open_review(self, *, run_id: str, plan_id: str, author: str,
                    trace_id: str = "") -> AnalysisReview:
        review = AnalysisReview(run_id=run_id, plan_id=plan_id, author=author)
        self.session.add(review)
        self.session.flush()
        return review

    def check_against_plan(self, *, review_id: str, results: dict[str, Any]) -> list[dict]:
        """① 逐项对照 SAP：不一致且无已确认偏离 → 列出不一致项。"""
        review = self.get(review_id)
        plan = self.session.get(AnalysisPlan, review.plan_id) if review.plan_id else None
        mismatches: list[dict[str, Any]] = []
        if plan is None:
            raise BusinessRule("评审未关联 SAP，无法对照")
        confirmed = {d.item for d in self._deviations(review.run_id)
                     if d.status == DEV_CONFIRMED}
        for item, expected in plan.items.items():
            observed = results.get(item)
            if observed is None:
                mismatches.append({"item": item, "expected": expected, "observed": None,
                                   "kind": "缺失"})
                continue
            if not _matches(observed, expected) and item not in confirmed:
                mismatches.append({"item": item, "expected": expected, "observed": observed,
                                   "kind": "不一致且无已确认偏离"})
        review.mismatches = mismatches
        self.session.flush()
        return mismatches

    def submit(self, *, review_id: str, results: dict[str, Any], actor: str,
               trace_id: str = "") -> AnalysisReview:
        review = self.get(review_id)
        mismatches = self.check_against_plan(review_id=review_id, results=results)
        if mismatches:
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="analysis_review", object_id=review.id,
                                         outcome="deny",
                                         reason=f"结果与 SAP 不一致且无偏离说明：{len(mismatches)} 项",
                                         trace_id=trace_id)
            raise BusinessRule("结果与 SAP 不一致且缺少偏离说明，不得放行：" +
                                "、".join(m["item"] for m in mismatches))
        review.state = "待复核"
        self.session.flush()
        return review

    def record_deviation(self, *, run_id: str, item: str, expected: str, observed: str,
                         reason: str, actor: str, trace_id: str = "") -> DeviationNote:
        note = DeviationNote(run_id=run_id, item=item, expected=str(expected),
                             observed=str(observed), reason=reason, raised_by=actor)
        self.session.add(note)
        self.session.flush()
        return note

    def confirm_deviation(self, *, deviation_id: str, reviewer: str,
                          accept: bool = True, comment: str = "",
                          trace_id: str = "") -> DeviationNote:
        """② 偏离须由复核人确认；提出人不得自己确认。"""
        note = self.session.get(DeviationNote, deviation_id)
        if note is None:
            raise BusinessRule(f"偏离说明不存在：{deviation_id}")
        if reviewer == note.raised_by:
            self.audit.record_standalone(actor_id=reviewer, action="deny",
                                         object_type="deviation", object_id=deviation_id,
                                         outcome="deny",
                                         reason="偏离提出人不得自行确认", trace_id=trace_id)
            raise RoleConflict("偏离须由复核人确认，提出人不得自证")
        note.status = DEV_CONFIRMED if accept else DEV_REJECTED
        note.confirmed_by = reviewer
        if comment:
            note.reason = f"{note.reason}｜复核意见：{comment}"
        self.session.flush()
        return note

    def release(self, *, review_id: str, reviewer: str, approver: str,
                evidence: dict[str, Any] | None = None, trace_id: str = "") -> AnalysisReview:
        """④ 四眼签署后放行：放行本身登记为 QG5 门记录。"""
        review = self.get(review_id)
        if review.mismatches:
            raise BusinessRule("仍存在未解释的不一致项，不得放行")
        if reviewer == review.author or approver == review.author:
            self.audit.record_standalone(actor_id=approver, action="deny",
                                         object_type="analysis_review", object_id=review.id,
                                         outcome="deny", reason="编制人不得复核或批准自己的评审",
                                         trace_id=trace_id)
            raise RoleConflict("编制人不得复核或批准自己的评审")
        if reviewer == approver:
            raise RoleConflict("复核人与批准人不得为同一人")
        deviations = [{"item": d.item, "reason": d.reason, "confirmed_by": d.confirmed_by}
                      for d in self._deviations(review.run_id) if d.status == DEV_CONFIRMED]
        self.gates.open_gate(gate="QG5", object_type="analysis_run", object_id=review.run_id,
                             author=review.author, object_version="1",
                             evidence={"对照 SAP 的结论": "一致",
                                       "偏离清单": deviations or "无",
                                       "复核签署": f"{reviewer}/{approver}"})
        gate = self.gates._records_of("analysis_run", review.run_id)[-1]
        self.gates.submit(gate.id, actor=review.author)
        self.gates.review(gate.id, reviewer=reviewer)
        self.gates.approve(gate.id, approver=approver)
        review.reviewer, review.approver = reviewer, approver
        review.state = "已放行"
        review.released_at = utcnow()
        self.session.flush()
        return review

    def ensure_released(self, *, run_id: str) -> None:
        """下游拦截：未过 QG5 的分析结果不得进报告。"""
        self.gates.require_released(gate="QG5", object_type="analysis_run", object_id=run_id,
                                    hint="分析结果须先过 QG5 评审。")

    # ---------------- 内部 ----------------

    def get(self, review_id: str) -> AnalysisReview:
        review = self.session.get(AnalysisReview, review_id)
        if review is None:
            raise BusinessRule(f"评审不存在：{review_id}")
        return review

    def _plans(self, project_id: str) -> list[AnalysisPlan]:
        return list(self.session.execute(
            select(AnalysisPlan).where(AnalysisPlan.project_id == project_id)).scalars())

    def _deviations(self, run_id: str) -> list[DeviationNote]:
        return list(self.session.execute(
            select(DeviationNote).where(DeviationNote.run_id == run_id)).scalars())


def _matches(observed: Any, expected: Any) -> bool:
    """数值型给 1% 容差（与 NCA 对标口径一致），其余按字符串比较。"""
    try:
        o, e = float(observed), float(expected)
    except (TypeError, ValueError):
        return str(observed) == str(expected)
    if e == 0:
        return abs(o) < 1e-9
    return abs(o - e) / abs(e) <= 0.01
