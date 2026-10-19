# -*- coding: utf-8 -*-
"""DAT-04 数据集查询与预览：不下载文件就能看清数据结构、变量与取值。

对齐 V2.1 验收标准：
  ① 大表预览**强制采样**并明确标注采样行数（不是静默截断）；
  ② 未显式指定版本时**缺省返回最新冻结版**（草稿版必须显式要求才给看）；
  ③ **无权限字段完全不返回**（键不存在，而不是返回空值）；
  ④ 导出型查询按导出留痕处理并计入导出台账。

采样用**等距确定性抽样**（不引随机数）：同一数据集两次预览拿到同一批行，
否则「预览」本身就成了不可复现的东西。
"""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..errors import AuthDenied, BusinessRule
from ..gov.models import utcnow
from ..gov.service import GovernanceService
from ..storage import ObjectStore
from .export import ExportService
from .models import DatasetVersion
from .service import DatasetService

SAMPLE_THRESHOLD = 200      # 超过这个行数就采样
DEFAULT_PREVIEW_ROWS = 50
# 字段级可见性：默认可见；一旦给某字段设了角色清单，只有清单内角色能看到
FIELD_POLICY_KEY = "field_visibility"


class FieldPermission(Base):
    """字段级可见性策略（无权限字段不返回，而不是返回空）。"""

    __tablename__ = "dat_field_permission"

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_code: Mapped[str] = mapped_column(index=True)
    field: Mapped[str] = mapped_column(index=True)
    allowed_roles: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class PreviewService:
    def __init__(self, session, store: ObjectStore) -> None:
        self.session = session
        self.store = store
        self.audit = AuditTrail(session)
        self.gov = GovernanceService(session)

    # ---------------- 字段级可见性 ----------------

    def set_field_permission(self, *, dataset_code: str, field: str, allowed_roles: list[str],
                             actor: str) -> FieldPermission:
        row = self.session.execute(
            select(FieldPermission).where(FieldPermission.dataset_code == dataset_code,
                                          FieldPermission.field == field)).scalar_one_or_none()
        if row is None:
            row = FieldPermission(dataset_code=dataset_code, field=field,
                                  allowed_roles=list(allowed_roles), created_by=actor)
            self.session.add(row)
        else:
            row.allowed_roles = list(allowed_roles)
        self.session.flush()
        self.audit.record(actor_id=actor, action="permission_change",
                          object_type="field_permission",
                          object_id=f"{dataset_code}.{field}",
                          after={"allowed_roles": allowed_roles})
        self.session.flush()
        return row

    def visible_fields(self, *, dataset_code: str, project_id: str, actor: str,
                       all_fields: list[str]) -> tuple[list[str], list[str]]:
        """返回 (可见字段, 隐藏字段)。隐藏字段**不进入响应**，只进审计。"""
        roles = self.gov.effective_roles(actor, project_id)
        rows = list(self.session.execute(
            select(FieldPermission).where(FieldPermission.dataset_code == dataset_code)
        ).scalars())
        policies = {r.field: set(r.allowed_roles) for r in rows}
        visible, hidden = [], []
        for field in all_fields:
            allowed = policies.get(field)
            if allowed and not (allowed & roles):
                hidden.append(field)
            else:
                visible.append(field)
        return visible, hidden

    # ---------------- 预览 ----------------

    def resolve_version(self, *, dataset_code: str, version: int | None,
                        allow_unlocked: bool = False) -> DatasetVersion:
        """② 缺省取**最新冻结版**；草稿版必须显式要求。"""
        dataset = DatasetService(self.session, self.store)
        if version is not None:
            row = dataset.get(dataset_code, version)
            if not row.locked and not allow_unlocked:
                raise BusinessRule(
                    f"{row.ref} 尚未冻结（未过 QG2）；查看未冻结版本须显式声明 allow_unlocked")
            return row
        locked = [v for v in dataset.versions(dataset_code) if v.locked]
        if not locked:
            raise BusinessRule(f"{dataset_code} 没有已冻结版本可供预览（须先过 QG2 锁库）")
        return locked[-1]

    def preview(self, *, project_id: str, dataset_code: str, actor: str,
                version: int | None = None, limit: int = DEFAULT_PREVIEW_ROWS,
                allow_unlocked: bool = False, trace_id: str = "") -> dict[str, Any]:
        self.gov.check(user_id=actor, capability="dat.dataset.read", project_id=project_id,
                       trace_id=trace_id)
        dataset = self.resolve_version(dataset_code=dataset_code, version=version,
                                       allow_unlocked=allow_unlocked)
        if dataset.project_id != project_id:
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="dataset_preview", object_id=dataset.ref,
                                         outcome="deny", reason="越权预览：数据集不属于当前项目",
                                         trace_id=trace_id)
            raise AuthDenied("越权预览：该数据集不属于当前项目")

        rows, all_fields = self._load(dataset)
        visible, hidden = self.visible_fields(dataset_code=dataset_code, project_id=project_id,
                                              actor=actor, all_fields=all_fields)
        total = len(rows)
        # ① 大表强制采样，并明确标注采样行数与总量
        if total > max(limit, SAMPLE_THRESHOLD):
            sampled, method = self._equidistant_sample(rows, limit), "equidistant"
        else:
            sampled, method = rows, "full"

        payload = [{f: row.get(f) for f in visible} for row in sampled]
        self.audit.record(actor_id=actor, action="read", object_type="dataset_preview",
                          object_id=dataset.ref, trace_id=trace_id,
                          after={"rows_returned": len(payload), "total_rows": total,
                                 "sampled": method != "full", "method": method,
                                 "visible_fields": visible,
                                 "hidden_fields": hidden})     # 隐藏字段只进审计，不进响应
        self.session.flush()
        return {
            "dataset": dataset.ref,
            "frozen": dataset.locked,
            "columns": visible,
            "rows": payload,
            "sampling": {"sampled": method != "full", "method": method,
                         "rows_returned": len(payload), "total_rows": total,
                         "note": (f"数据量 {total} 行，已强制采样 {len(payload)} 行；"
                                  "完整数据请走导出（计入导出台账）"
                                  if method != "full" else "全量返回（未超采样阈值）")},
            "hidden_field_count": len(hidden),
        }

    def describe(self, *, project_id: str, dataset_code: str, actor: str,
                 version: int | None = None) -> dict[str, Any]:
        """变量画像：类型、缺失率、取值域（供建模前看数据，不下载文件）。"""
        self.gov.check(user_id=actor, capability="dat.dataset.read", project_id=project_id)
        dataset = self.resolve_version(dataset_code=dataset_code, version=version)
        rows, all_fields = self._load(dataset)
        visible, hidden = self.visible_fields(dataset_code=dataset_code, project_id=project_id,
                                              actor=actor, all_fields=all_fields)
        variables = []
        for field in visible:
            values = [r.get(field) for r in rows]
            blanks = sum(1 for v in values if v in (None, ""))
            distinct = sorted({v for v in values if v not in (None, "")})[:10]
            variables.append({"name": field,
                              "missing_rate": round(blanks / len(rows), 4) if rows else 0.0,
                              "distinct_preview": distinct})
        return {"dataset": dataset.ref, "row_count": len(rows), "variables": variables,
                "hidden_field_count": len(hidden)}

    def export_query(self, *, project_id: str, dataset_code: str, actor: str, purpose: str,
                     version: int | None = None, **kw: Any) -> Any:
        """④ 导出型查询：走导出通道，因此**必然**留下导出记录与审计。"""
        dataset = self.resolve_version(dataset_code=dataset_code, version=version)
        return ExportService(self.session, self.store).export(
            project_id=project_id, dataset_code=dataset_code, version=dataset.version,
            purpose=purpose, actor=actor, **kw)

    # ---------------- 内部 ----------------

    def _load(self, dataset: DatasetVersion) -> tuple[list[dict[str, Any]], list[str]]:
        if not dataset.source_object_key.endswith(".csv") or self.store is None:
            raise BusinessRule("当前仅支持 CSV 对象的预览（标准层读取为后续项）")
        blob = self.store.get(dataset.source_object_key)
        reader = csv.DictReader(io.StringIO(blob.decode("utf-8-sig")))
        rows = [dict(r) for r in reader]
        return rows, list(reader.fieldnames or [])

    @staticmethod
    def _equidistant_sample(rows: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
        """等距确定性抽样：不引随机数，保证同一数据两次预览结果一致。"""
        total = len(rows)
        if limit >= total:
            return list(rows)
        step = total / limit
        return [rows[min(int(i * step), total - 1)] for i in range(limit)]


FIELD_VISIBILITY = FIELD_POLICY_KEY      # 兼容旧引用
