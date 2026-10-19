# -*- coding: utf-8 -*-
"""EXT-04 导入映射向导：候选映射、受控术语绑定、规则版本化与四眼复核。

对齐 V2.1 验收标准：
  ① 未绑定受控术语的字段提交时被拒（受控术语必需清单见 CONTROLLED_TERM_REQUIRED）；
  ② 映射规则变更经四眼复核后方可生效，变更记录进审计追踪；
  ③ 规则变更不影响已锁库数据集的既有版本（数据集按 mapping_version 引用规则，规则另起版本）；
  ④ 同一源列映射多个目标变量时须显式说明方可保存。

模型里不含任何编造的「标准答案」：目标变量与受控术语清单取自 SDTM v2.1 常用变量，
仅覆盖 P1 首批映射所需的最小集合，扩充走 `VARIABLE_CATALOG` 登记。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Iterable

from sqlalchemy import JSON, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..errors import PlatformError, RoleConflict
from ..gov.models import utcnow

TARGET_STANDARDS = ("SDTM", "ADaM", "SEND")
STATUS_DRAFT, STATUS_REVIEWED, STATUS_EFFECTIVE = "draft", "reviewed", "effective"

# 目标变量目录：变量名 → (标签, 是否需要受控术语, 术语集)
# 覆盖 P1 首批映射所需的最小集合（DM/EX/PC 三个域）
VARIABLE_CATALOG: dict[str, dict[str, Any]] = {
    "USUBJID": {"label": "唯一受试者标识", "terms": None},
    "SUBJID": {"label": "受试者标识", "terms": None},
    "SEX": {"label": "性别", "terms": "SEX"},
    "RACE": {"label": "种族", "terms": "RACE"},
    "DMDTC": {"label": "人口学采集日期", "terms": None},
    "EXDOSE": {"label": "给药剂量", "terms": None},
    "EXDOSU": {"label": "剂量单位", "terms": "UNIT"},
    "EXROUTE": {"label": "给药途径", "terms": "ROUTE"},
    "EXSTDTC": {"label": "给药开始时间", "terms": None},
    "PCTEST": {"label": "检测项目", "terms": "PCTEST"},
    "PCORRES": {"label": "原始结果", "terms": None},
    "PCSTRESN": {"label": "标准结果（数值）", "terms": None},
    "PCSTRESU": {"label": "标准结果单位", "terms": "UNIT"},
    "PCTPT": {"label": "计划采样时点", "terms": None},
    "PCTPTNUM": {"label": "计划采样时点编号", "terms": None},
    "VISIT": {"label": "访视名称", "terms": "VISIT"},
}

# 需要绑定受控术语的变量（由目录推导，避免两处维护）
CONTROLLED_TERM_REQUIRED = {v for v, meta in VARIABLE_CATALOG.items() if meta["terms"]}

# 受控术语集：术语值 → 允许取值（示例集，实际取值以机构受控术语库为准）
TERM_SETS: dict[str, set[str]] = {
    "SEX": {"M", "F", "U"},
    "RACE": {"ASIAN", "WHITE", "BLACK OR AFRICAN AMERICAN", "OTHER", "UNKNOWN"},
    "UNIT": {"mg", "g", "mg/kg", "ng/mL", "ug/mL", "h", "L"},
    "ROUTE": {"ORAL", "INTRAVENOUS", "SUBCUTANEOUS", "INTRAMUSCULAR"},
    "PCTEST": {"DRUG CONCENTRATION", "CONCENTRATION"},
    "VISIT": {"SCREENING", "BASELINE", "DAY 1", "DAY 7", "DAY 14", "FOLLOW-UP"},
}


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


class MappingRuleSet(Base):
    """映射规则集：版本化 + 四眼复核（草稿 → 已复核 → 生效）。"""

    __tablename__ = "ext_mapping_ruleset"
    __table_args__ = (UniqueConstraint("project_id", "target_standard", "version",
                                       name="uq_mapping_ruleset"),)

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("map"))
    project_id: Mapped[str] = mapped_column(index=True)
    target_standard: Mapped[str] = mapped_column(index=True)
    version: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(default=STATUS_DRAFT, index=True)
    author: Mapped[str] = mapped_column(default="")
    reviewer: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    effective_at: Mapped[datetime | None] = mapped_column(default=None)

    @property
    def ref(self) -> str:
        return f"{self.target_standard}@{self.version}"


class MappingRule(Base):
    __tablename__ = "ext_mapping_rule"

    id: Mapped[int] = mapped_column(primary_key=True)
    ruleset_id: Mapped[str] = mapped_column(index=True)
    source_dataset: Mapped[str] = mapped_column(default="")
    source_column: Mapped[str] = mapped_column(index=True)
    target_variable: Mapped[str] = mapped_column(index=True)
    terms: Mapped[dict] = mapped_column(JSON, default=dict)      # 变量 → 绑定术语集名
    justification: Mapped[str] = mapped_column(default="")       # 一源多目标时的显式说明


class MappingService:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)

    # ---------- 候选映射 ----------

    @staticmethod
    def suggest_candidates(columns: Iterable[str],
                           target_standard: str = "SDTM") -> list[dict[str, str]]:
        """按变量名/标签做候选匹配（归一化后相等或互相包含即命中，附依据）。"""
        if target_standard not in TARGET_STANDARDS:
            raise PlatformError(f"未知目标标准：{target_standard}")
        out = []
        for col in columns:
            key = _normalize(col)
            hit = {"target_variable": "", "basis": "未命中目录，需人工指定"}
            for var, meta in VARIABLE_CATALOG.items():
                names = (_normalize(var), _normalize(meta["label"]))
                if any(key == n for n in names):
                    hit = {"target_variable": var, "basis": "变量名或标签归一化后一致"}
                    break
                if key and any(key in n or n in key for n in names if n):
                    hit = {"target_variable": var, "basis": "变量名或标签部分匹配"}
                    break
            out.append({"source_column": col, **hit})
        return out

    # ---------- 规则集：起草 / 复核 / 生效 ----------

    def draft(self, *, project_id: str, target_standard: str, rules: list[dict[str, Any]],
              author: str, trace_id: str = "") -> MappingRuleSet:
        rules = [dict(r) for r in rules]
        self._validate_rules(rules)
        version = self._next_version(project_id, target_standard)
        ruleset = MappingRuleSet(project_id=project_id, target_standard=target_standard,
                                 version=version, author=author)
        self.session.add(ruleset)
        self.session.flush()
        for rule in rules:
            self.session.add(MappingRule(
                ruleset_id=ruleset.id, source_dataset=rule.get("source_dataset", ""),
                source_column=rule["source_column"], target_variable=rule["target_variable"],
                terms=rule.get("terms", {}), justification=rule.get("justification", "")))
        self.audit.record(actor_id=author, action="create", object_type="mapping_ruleset",
                          object_id=ruleset.ref, trace_id=trace_id,
                          after={"rules": len(rules), "standard": target_standard,
                                 "version": version})
        self.session.flush()
        return ruleset

    def review(self, *, ruleset_id: str, reviewer: str, trace_id: str = "") -> MappingRuleSet:
        ruleset = self.get(ruleset_id)
        if reviewer == ruleset.author:
            self._deny(reviewer, ruleset.ref, "编制人不得复核自己起草的映射规则", trace_id)
            raise RoleConflict("编制人不得复核自己起草的映射规则")
        ruleset.status = STATUS_REVIEWED
        ruleset.reviewer = reviewer
        self.audit.record(actor_id=reviewer, action="approve", object_type="mapping_ruleset",
                          object_id=ruleset.ref, trace_id=trace_id, reason="复核映射规则")
        self.session.flush()
        return ruleset

    def publish(self, *, ruleset_id: str, actor: str, trace_id: str = "") -> MappingRuleSet:
        """只有已复核的规则才能生效（验收②：未经四眼复核不生效）。"""
        ruleset = self.get(ruleset_id)
        if ruleset.status != STATUS_REVIEWED:
            raise PlatformError("映射规则未经四眼复核，不得生效")
        ruleset.status = STATUS_EFFECTIVE
        ruleset.effective_at = utcnow()
        self.audit.record(actor_id=actor, action="update", object_type="mapping_ruleset",
                          object_id=ruleset.ref, trace_id=trace_id, reason="映射规则生效")
        self.session.flush()
        return ruleset

    def get(self, ruleset_id: str) -> MappingRuleSet:
        row = self.session.get(MappingRuleSet, ruleset_id)
        if row is None:
            raise PlatformError(f"映射规则集不存在：{ruleset_id}")
        return row

    def effective(self, *, project_id: str, target_standard: str) -> MappingRuleSet | None:
        from sqlalchemy import select
        return self.session.execute(
            select(MappingRuleSet).where(MappingRuleSet.project_id == project_id,
                                         MappingRuleSet.target_standard == target_standard,
                                         MappingRuleSet.status == STATUS_EFFECTIVE)
            .order_by(MappingRuleSet.version.desc()).limit(1)).scalar_one_or_none()

    def rules(self, ruleset_id: str) -> list[MappingRule]:
        from sqlalchemy import select
        return list(self.session.execute(
            select(MappingRule).where(MappingRule.ruleset_id == ruleset_id)).scalars())

    # ---------- 预览 ----------

    def preview(self, *, ruleset_id: str, rows: list[dict[str, Any]],
                limit: int = 5) -> dict[str, Any]:
        rules = self.rules(ruleset_id)
        by_source: dict[str, list[MappingRule]] = {}
        for r in rules:
            by_source.setdefault(r.source_column, []).append(r)
        mapped, unmapped = [], sorted({c for row in rows for c in row} - set(by_source))
        violations: list[dict[str, str]] = []
        for row in rows[:limit]:
            target: dict[str, Any] = {}
            for source, rs in by_source.items():
                value = row.get(source)
                for rule in rs:
                    term_set = rule.terms.get(rule.target_variable)
                    if term_set and value not in (None, "") and str(value) not in TERM_SETS[term_set]:
                        violations.append({"row_value": str(value), "target": rule.target_variable,
                                           "term_set": term_set})
                    target[rule.target_variable] = value
            mapped.append(target)
        return {"preview": mapped, "unmapped_columns": unmapped, "term_violations": violations,
                "rule_count": len(rules)}

    # ---------- 校验 ----------

    def _validate_rules(self, rules: list[dict[str, Any]]) -> None:
        if not rules:
            raise PlatformError("映射规则为空")
        seen: dict[str, list[str]] = {}
        for rule in rules:
            var = rule.get("target_variable", "")
            src = rule.get("source_column", "")
            if not src or not var:
                raise PlatformError("每条映射规则都必须有源列与目标变量")
            if var not in VARIABLE_CATALOG:
                raise PlatformError(f"目标变量不在目录中：{var}（扩充须登记 VARIABLE_CATALOG）")
            if var in CONTROLLED_TERM_REQUIRED:
                bound = (rule.get("terms") or {}).get(var)
                if not bound or bound not in TERM_SETS:
                    raise PlatformError(f"{var} 须绑定受控术语集（当前未绑定）")
            seen.setdefault(src, []).append(var)
        # ④ 一源多目标须显式说明
        for src, targets in seen.items():
            if len(targets) > 1:
                described = [r for r in rules if r["source_column"] == src
                             and r.get("justification")]
                if len(described) < len(targets):
                    raise PlatformError(
                        f"源列 {src} 映射到多个目标变量 {targets}，每条须填写 justification 才能保存")

    def _next_version(self, project_id: str, target_standard: str) -> int:
        from sqlalchemy import select
        rows = list(self.session.execute(
            select(MappingRuleSet).where(MappingRuleSet.project_id == project_id,
                                         MappingRuleSet.target_standard == target_standard)
        ).scalars())
        return (max(r.version for r in rows) + 1) if rows else 1

    def _deny(self, actor: str, object_id: str, reason: str, trace_id: str) -> None:
        self.audit.record_standalone(actor_id=actor, action="deny", object_type="mapping_ruleset",
                                     object_id=object_id, outcome="deny", reason=reason,
                                     trace_id=trace_id)


def _normalize(text: str) -> str:
    return "".join(ch for ch in str(text).upper() if ch.isalnum())


def term_sets() -> dict[str, list[str]]:
    return {k: sorted(v) for k, v in TERM_SETS.items()}
