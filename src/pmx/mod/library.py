# -*- coding: utf-8 -*-
"""MOD-05 模型参数与初始值库。

对齐 V2.1 验收标准：
  ① 来源不明或未通过验证的参数估计，入库请求被拒绝且不入库；
  ② 跨人群套用初值时，输出明确的**适用性警告记录**；
  ③ AI 初值建议在被人工确认前不进入正式拟合，确认动作留痕；
  ④ 任一入库参数可经血缘回溯到其来源模型与验证记录。

「已验证」不是我一句话说了算：验证引用要么指向一个**已放行的质量门记录**（QG3/QG4），
要么指向一个**已通过验证的引擎版本**，两者都查不到就拒绝入库。
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..errors import BusinessRule, PlatformError
from ..gov.models import utcnow
from ..gov.quality import GateRecord, QualityGateService
from ..run.models import Engine

POPULATIONS = ("健康志愿者", "患者", "儿童", "老年", "肾功能不全", "肝功能不全", "动物")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


class ParameterEstimate(Base):
    """参数库条目：典型值 + 个体间变异 + 残差变异 + 适用条件。"""

    __tablename__ = "mod_parameter_estimate"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("par"))
    drug: Mapped[str] = mapped_column(index=True)
    population: Mapped[str] = mapped_column(index=True)
    route: Mapped[str] = mapped_column(default="")
    dose_range: Mapped[str] = mapped_column(default="")
    structure: Mapped[str] = mapped_column(default="", index=True)
    params: Mapped[dict] = mapped_column(JSON, default=dict)          # 典型值/IIV/残差
    source_model_ref: Mapped[str] = mapped_column(default="")         # 来源模型
    verification_ref: Mapped[str] = mapped_column(default="")         # 验证记录
    entered_by: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ValueSuggestion(Base):
    """初值建议：可能来自 AI，也可能来自参数库命中；**确认前不得进入正式拟合**。"""

    __tablename__ = "mod_value_suggestion"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("sug"))
    model_ref: Mapped[str] = mapped_column(index=True)
    target_population: Mapped[str] = mapped_column(default="")
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    source: Mapped[str] = mapped_column(default="library")           # library / ai
    estimate_ids: Mapped[list] = mapped_column(JSON, default=list)
    ai_call_id: Mapped[str] = mapped_column(default="")
    warnings: Mapped[list] = mapped_column(JSON, default=list)       # 适用性警告
    confirmed_by: Mapped[str] = mapped_column(default="")
    confirmed_at: Mapped[datetime | None] = mapped_column(default=None)
    applied: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ParameterLibrary:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)
        self.gates = QualityGateService(session)

    # ---------------- 入库 ----------------

    def add_estimate(self, *, drug: str, population: str, params: dict[str, Any],
                     source_model_ref: str, verification_ref: str, actor: str,
                     route: str = "", dose_range: str = "", structure: str = "",
                     trace_id: str = "") -> ParameterEstimate:
        problems = []
        if population not in POPULATIONS:
            problems.append(f"适用人群不合法：{population}（限 {POPULATIONS}）")
        if not params:
            problems.append("参数估计为空")
        if not source_model_ref:
            problems.append("来源模型不明（缺少 source_model_ref）")
        verified, why = self._verify(verification_ref)
        if not verification_ref:
            problems.append("缺少验证记录引用（verification_ref）")
        elif not verified:
            problems.append(f"验证记录不可用：{why}")

        if problems:
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="parameter_estimate",
                                         object_id=f"{drug}/{population}",
                                         outcome="deny",
                                         reason="参数入库被拒：" + "；".join(problems),
                                         trace_id=trace_id)
            raise BusinessRule("参数估计不得入库：" + "；".join(problems))

        row = ParameterEstimate(drug=drug, population=population, route=route,
                                dose_range=dose_range, structure=structure,
                                params=dict(params), source_model_ref=source_model_ref,
                                verification_ref=verification_ref, entered_by=actor)
        self.session.add(row)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="parameter_estimate",
                          object_id=row.id, trace_id=trace_id,
                          after={"drug": drug, "population": population,
                                 "source_model": source_model_ref,
                                 "verification": verification_ref, "params": params})
        self.session.flush()
        return row

    def _verify(self, verification_ref: str) -> tuple[bool, str]:
        """验证引用必须能落到实处：已放行的质量门记录，或已通过验证的引擎版本。"""
        if not verification_ref:
            return False, "未提供"
        if "@" in verification_ref and ":" not in verification_ref:
            engine_code, _, version = verification_ref.partition("@")
            engine = self.session.execute(
                select(Engine).where(Engine.engine_code == engine_code,
                                     Engine.version == version)).scalar_one_or_none()
            if engine is None:
                return False, f"引擎版本不存在：{verification_ref}"
            return (engine.verified, "引擎验证通过" if engine.verified else "引擎未通过基准验证")
        gate = self.session.get(GateRecord, verification_ref)
        if gate is None:
            return False, f"验证记录不存在：{verification_ref}"
        return (gate.state == "已放行", f"门记录状态为 {gate.state}")

    # ---------------- 检索与初值建议 ----------------

    def search(self, *, drug: str | None = None, population: str | None = None,
               structure: str | None = None) -> list[ParameterEstimate]:
        stmt = select(ParameterEstimate)
        if drug:
            stmt = stmt.where(ParameterEstimate.drug == drug)
        if population:
            stmt = stmt.where(ParameterEstimate.population == population)
        if structure:
            stmt = stmt.where(ParameterEstimate.structure == structure)
        return list(self.session.execute(stmt).scalars())

    def suggest_initial_values(self, *, model_ref: str, drug: str, target_population: str,
                               actor: str, ai_params: dict[str, Any] | None = None,
                               ai_call_id: str = "", trace_id: str = "") -> ValueSuggestion:
        """给出初值建议：命中参数库，或采用 AI 建议（须人工确认）。"""
        warnings: list[dict[str, Any]] = []
        estimate_ids: list[str] = []
        params: dict[str, Any] = {}

        if ai_params:
            params = dict(ai_params)
            source = "ai"
        else:
            hits = self.search(drug=drug, population=target_population)
            if not hits:
                hits = self.search(drug=drug)          # 落到跨人群套用
            for hit in hits:
                estimate_ids.append(hit.id)
                params.update({k: v for k, v in hit.params.items() if k not in params})
                # ② 跨人群套用必须给出适用性警告记录
                if hit.population != target_population:
                    warnings.append({
                        "kind": "cross_population",
                        "estimate_id": hit.id,
                        "source_population": hit.population,
                        "target_population": target_population,
                        "message": (f"参数来自「{hit.population}」，当前目标人群为"
                                    f"「{target_population}」，跨人群套用须评估适用性"),
                        "dose_range": hit.dose_range, "route": hit.route})
            source = "library"

        if not params:
            raise BusinessRule(f"药 {drug} 在参数库中没有可用估计，且未提供 AI 建议")

        row = ValueSuggestion(model_ref=model_ref, target_population=target_population,
                              params=params, source=source, estimate_ids=estimate_ids,
                              ai_call_id=ai_call_id, warnings=warnings)
        self.session.add(row)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="value_suggestion",
                          object_id=row.id, trace_id=trace_id,
                          after={"model": model_ref, "source": source,
                                 "estimates": estimate_ids,
                                 "warnings": [w["kind"] for w in warnings],
                                 "ai_call": ai_call_id})
        self.session.flush()
        return row

    def confirm(self, *, suggestion_id: str, actor: str, comment: str = "",
                trace_id: str = "") -> ValueSuggestion:
        """③ 人工确认：确认动作留痕；确认前建议不得进入正式拟合。"""
        row = self.get_suggestion(suggestion_id)
        row.confirmed_by, row.confirmed_at = actor, utcnow()
        self.session.flush()
        self.audit.record(actor_id=actor, action="sign", object_type="value_suggestion",
                          object_id=row.id, trace_id=trace_id,
                          reason=comment or "人工确认初值建议",
                          after={"params": row.params, "source": row.source,
                                 "warnings": len(row.warnings)})
        self.session.flush()
        return row

    def apply_to_fit(self, *, suggestion_id: str, actor: str, trace_id: str = "") -> ValueSuggestion:
        """把初值送进正式拟合。未人工确认（尤其是 AI 建议）一律拒绝。"""
        row = self.get_suggestion(suggestion_id)
        if not row.confirmed_by:
            self.audit.record_standalone(
                actor_id=actor, action="deny", object_type="value_suggestion",
                object_id=row.id, outcome="deny",
                reason=f"初值建议（来源 {row.source}）未经人工确认，不得进入正式拟合",
                trace_id=trace_id)
            raise BusinessRule("初值建议未经人工确认，不得进入正式拟合")
        row.applied = True
        self.session.flush()
        self.audit.record(actor_id=actor, action="update", object_type="value_suggestion",
                          object_id=row.id, trace_id=trace_id,
                          reason="初值进入正式拟合",
                          after={"confirmed_by": row.confirmed_by, "params": row.params})
        self.session.flush()
        return row

    # ---------------- 血缘（验收④） ----------------

    def lineage(self, estimate_id: str) -> dict[str, Any]:
        row = self.get(estimate_id)
        chain: list[dict[str, Any]] = [{"step": "参数估计", "ref": row.id,
                                        "drug": row.drug, "population": row.population}]
        if row.source_model_ref:
            chain.append({"step": "来源模型", "ref": row.source_model_ref})
            try:
                from .service import ModelService

                model = ModelService(self.session).get_by_ref(row.source_model_ref)
                chain[-1].update({"definition_hash": model.definition_hash,
                                  "state": model.state, "dataset":
                                  f"{model.dataset_code}@{model.dataset_version}"})
            except PlatformError:
                chain[-1]["note"] = "来源模型记录不可读（可能为外部模型）"
        verified, why = self._verify(row.verification_ref)
        chain.append({"step": "验证记录", "ref": row.verification_ref,
                      "verified": verified, "detail": why})
        return {"estimate": row.id, "chain": chain, "complete": verified}

    # ---------------- 查询 ----------------

    def get(self, estimate_id: str) -> ParameterEstimate:
        row = self.session.get(ParameterEstimate, estimate_id)
        if row is None:
            raise PlatformError(f"参数估计不存在：{estimate_id}")
        return row

    def get_suggestion(self, suggestion_id: str) -> ValueSuggestion:
        row = self.session.get(ValueSuggestion, suggestion_id)
        if row is None:
            raise PlatformError(f"初值建议不存在：{suggestion_id}")
        return row
