# -*- coding: utf-8 -*-
"""DAT-05 数据集导出：类型映射、缺失值编码、伴随文件、冻结与导出台账。

对齐 V2.1 验收标准：
  ① 按 SAS Transport v5（XPT）等格式完成类型映射与缺失值编码，并生成伴随文件（变量定义 + 映射说明）；
  ② 类型映射失败时**整体失败**，不产出半成品；
  ③ 导出包落 L4 服务层且内容冻结，再改须重新导出；
  ④ 超出权限范围的数据集导出被拒；导出范围、用途、操作人与时间进审计并计入**导出台账**。

导出内容的读取沿用 DEV 适配（L0 的 CSV 对象）；生产应从 L1 标准层取数。
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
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
from .models import DatasetVersion
from .service import DatasetService
from .xpt import XptColumn, XptTypeMappingError, read_xpt, write_xpt

FORMATS = ("xpt", "csv")
DEFAULT_NUM_LENGTH = 8


def _new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


class ExportRecord(Base):
    """导出台账：谁、什么时候、导了哪一版、哪些范围、干什么用。"""

    __tablename__ = "dat_export"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("exp"))
    project_id: Mapped[str] = mapped_column(index=True)
    dataset_ref: Mapped[str] = mapped_column(index=True)
    export_format: Mapped[str] = mapped_column(default="xpt")
    scope: Mapped[dict] = mapped_column(JSON, default=dict)       # 行范围/列范围
    purpose: Mapped[str] = mapped_column(default="")
    object_key: Mapped[str] = mapped_column(default="")
    object_version: Mapped[int] = mapped_column(default=1)
    content_hash: Mapped[str] = mapped_column(default="")
    row_count: Mapped[int] = mapped_column(default=0)
    variables: Mapped[list] = mapped_column(JSON, default=list)
    companions: Mapped[list] = mapped_column(JSON, default=list)
    supersedes: Mapped[str] = mapped_column(default="")            # 重新导出形成的新版本
    actor: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.object_version}"


class ExportService:
    def __init__(self, session, store: ObjectStore) -> None:
        self.session = session
        self.store = store
        self.audit = AuditTrail(session)
        self.gov = GovernanceService(session)

    # ---------------- 导出 ----------------

    def export(self, *, project_id: str, dataset_code: str, version: int, purpose: str,
               actor: str, export_format: str = "xpt", columns: list[str] | None = None,
               limit: int | None = None, supersedes: str = "",
               dtypes: dict[str, str] | None = None, trace_id: str = "") -> ExportRecord:
        if export_format not in FORMATS:
            raise BusinessRule(f"不支持的导出格式：{export_format}（限 {FORMATS}）")
        if not purpose:
            raise BusinessRule("导出必须登记用途（导出台账要能回答为什么导）")
        # ④ 权限：能力矩阵 + 数据集必须属于该项目
        self.gov.check(user_id=actor, capability="dat.dataset.export", project_id=project_id,
                       trace_id=trace_id)

        dataset = DatasetService(self.session, self.store).get(dataset_code, version)
        if dataset.project_id != project_id:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="dataset_export",
                                         object_id=dataset.ref, outcome="deny",
                                         reason=f"越权导出：数据集属于项目 {dataset.project_id}",
                                         trace_id=trace_id)
            raise AuthDenied("越权导出：该数据集不属于当前项目")

        rows, all_columns = self._load_rows(dataset)
        selected = [c for c in (columns or all_columns) if c in all_columns] if columns \
            else list(all_columns)
        if columns and set(columns) - set(all_columns):
            raise BusinessRule(f"导出列不在数据集中：{sorted(set(columns) - set(all_columns))}")
        if limit is not None:
            rows = rows[:limit]

        try:
            # 类型映射：**优先按声明的变量类型**（dtypes，来自变量定义/标准层）；
            # 没声明才推断。声明的类型与取值冲突 → 抛错、整体失败，绝不静默改类型。
            typed = [self._column_for(column, rows, dtypes) for column in selected]
            payload, companions = self._build_package(dataset=dataset, columns=typed, rows=rows,
                                                      export_format=export_format,
                                                      purpose=purpose, actor=actor)
        except XptTypeMappingError as exc:
            # ② 类型映射失败 → 整体失败，不写任何对象、不留台账
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="dataset_export", object_id=dataset.ref,
                                         outcome="deny",
                                         reason=f"类型映射失败，导出整体失败：{exc}",
                                         trace_id=trace_id)
            raise BusinessRule(f"类型映射失败，未产出任何导出物：{exc}") from exc

        digest = hashlib.sha256(payload).hexdigest()
        key = f"l4/{project_id}/exports/{dataset_code}/v{version}/{digest[:12]}.{export_format}"
        ref = self.store.put(key, payload, content_type=_content_type(export_format), lock=True)
        manifest_key = f"{key}.manifest.json"
        manifest = json.dumps({"dataset": dataset.ref, "format": export_format,
                               "content_hash": digest, "rows": len(rows),
                               "variables": [c.name for c in typed],
                               "purpose": purpose, "actor": actor,
                               "companions": companions},
                              sort_keys=True, ensure_ascii=False, indent=1).encode("utf-8")
        manifest_ref = self.store.put(manifest_key, manifest, content_type="application/json",
                                     lock=True)

        record = ExportRecord(project_id=project_id, dataset_ref=dataset.ref,
                              export_format=export_format,
                              scope={"rows": len(rows),
                                     "columns": [c.name for c in typed],
                                     "limit": limit},
                              purpose=purpose, object_key=ref.key, object_version=ref.version,
                              content_hash=digest, row_count=len(rows),
                              variables=[c.name for c in typed],
                              companions=[*companions, manifest_ref.key],
                              supersedes=supersedes, actor=actor)
        self.session.add(record)
        self.session.flush()
        # ④ 导出范围、用途、操作人与时间进审计
        self.audit.record(actor_id=actor, action="export", object_type="dataset_export",
                          object_id=record.id, trace_id=trace_id,
                          after={"dataset": dataset.ref, "format": export_format,
                                 "rows": len(rows), "columns": [c.name for c in typed],
                                 "purpose": purpose, "object": f"{ref.key}@v{ref.version}",
                                 "content_hash": digest, "supersedes": supersedes})
        self.session.flush()
        return record

    def re_export(self, *, previous_id: str, actor: str, purpose: str = "",
                  trace_id: str = "") -> ExportRecord:
        """③ 导出包冻结后要改，只能重新导出（形成新版本，原包不动）。"""
        previous = self.session.get(ExportRecord, previous_id)
        if previous is None:
            raise BusinessRule(f"导出记录不存在：{previous_id}")
        dataset_code, _, version = previous.dataset_ref.partition("@")
        return self.export(project_id=previous.project_id, dataset_code=dataset_code,
                           version=int(version), purpose=purpose or previous.purpose,
                           actor=actor, export_format=previous.export_format,
                           columns=previous.scope.get("columns"), supersedes=previous.ref,
                           trace_id=trace_id)

    def ledger(self, *, project_id: str) -> list[dict[str, Any]]:
        rows = list(self.session.execute(
            select(ExportRecord).where(ExportRecord.project_id == project_id)
            .order_by(ExportRecord.created_at)).scalars())
        return [{"id": r.id, "dataset": r.dataset_ref, "format": r.export_format,
                 "rows": r.row_count, "purpose": r.purpose, "actor": r.actor,
                 "at": r.created_at.isoformat(), "content_hash": r.content_hash,
                 "supersedes": r.supersedes} for r in rows]

    def verify_package(self, export_id: str) -> tuple[bool, str]:
        """校验导出包内容哈希（冻结后不可变的证据）。"""
        record = self.session.get(ExportRecord, export_id)
        if record is None:
            raise BusinessRule(f"导出记录不存在：{export_id}")
        blob = self.store.get(record.object_key, record.object_version)
        actual = hashlib.sha256(blob).hexdigest()
        return (actual == record.content_hash,
                "内容哈希一致" if actual == record.content_hash else "导出包内容已被改动")

    # ---------------- 内部 ----------------

    def _load_rows(self, dataset: DatasetVersion) -> tuple[list[dict[str, Any]], list[str]]:
        if not dataset.source_object_key.endswith(".csv") or self.store is None:
            raise BusinessRule("当前仅支持从 CSV 对象导出（标准层取数为后续项）")
        blob = self.store.get(dataset.source_object_key)
        reader = csv.DictReader(io.StringIO(blob.decode("utf-8-sig")))
        rows = [dict(row) for row in reader]
        return rows, list(reader.fieldnames or [])

    @staticmethod
    def _column_for(name: str, rows: list[dict[str, Any]],
                    dtypes: dict[str, str] | None) -> XptColumn:
        declared = (dtypes or {}).get(name)
        if declared is None:
            return ExportService._infer_column(name, rows)
        if declared not in ("num", "char"):
            raise XptTypeMappingError(f"列 {name} 的声明类型无法映射：{declared!r}")
        if declared == "num":
            for row in rows:
                value = row.get(name)
                if value in (None, "", "."):
                    continue
                try:
                    float(value)
                except (TypeError, ValueError) as exc:
                    raise XptTypeMappingError(
                        f"列 {name} 声明为数值型，但存在无法转换的取值：{value!r}") from exc
            return XptColumn(name=name, type="num", length=DEFAULT_NUM_LENGTH)
        width = max([len(str(r.get(name) or "")) for r in rows] or [1])
        return XptColumn(name=name, type="char", length=max(width, 1))

    @staticmethod
    def _infer_column(name: str, rows: list[dict[str, Any]]) -> XptColumn:
        """类型推断：全是数值才当数值列；字符列按最长取值定长。

        推断不出类型的取值（例如数值列里混入文本）会在写入时抛 XptTypeMappingError，
        由调用方整体回滚——这正是验收②要的行为。
        """
        values = [r.get(name) for r in rows if r.get(name) not in (None, "")]
        numeric = bool(values)
        for value in values:
            try:
                float(value)
            except (TypeError, ValueError):
                numeric = False
                break
        if numeric:
            return XptColumn(name=name, type="num", length=DEFAULT_NUM_LENGTH)
        width = max([len(str(v)) for v in values] or [1])
        return XptColumn(name=name, type="char", length=max(width, 1))

    def _build_package(self, *, dataset: DatasetVersion, columns: list[XptColumn],
                       rows: list[dict[str, Any]], export_format: str, purpose: str,
                       actor: str) -> tuple[bytes, list[str]]:
        if export_format == "xpt":
            payload = write_xpt(dataset_name=dataset.dataset_code[:8], columns=columns,
                                rows=rows)
        else:
            buffer = io.StringIO()
            writer = csv.DictWriter(buffer, fieldnames=[c.name for c in columns],
                                    lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({c.name: _csv_value(row.get(c.name), c) for c in columns})
            payload = buffer.getvalue().encode("utf-8-sig")

        companions = [f"{dataset.dataset_code}@v{dataset.version}.variables.json",
                      f"{dataset.dataset_code}@v{dataset.version}.mapping.json"]
        variables = json.dumps(
            {"dataset": dataset.ref, "columns": [{"name": c.name, "type": c.type,
                                                  "length": c.length, "label": c.label}
                                                 for c in columns]},
            ensure_ascii=False, indent=1).encode("utf-8")
        mapping = json.dumps(
            {"dataset": dataset.ref, "format": export_format,
             "missing_value_coding": {"num": "SAS 特殊缺失（首字节 0x2E）", "char": "空格补齐"},
             "source_object": dataset.source_object_key,
             "source_sha256": dataset.source_sha256, "purpose": purpose, "actor": actor},
            ensure_ascii=False, indent=1).encode("utf-8")
        base = f"l4/{dataset.project_id}/exports/{dataset.dataset_code}/v{dataset.version}"
        self.store.put(f"{base}/{companions[0]}", variables, content_type="application/json",
                       lock=True)
        self.store.put(f"{base}/{companions[1]}", mapping, content_type="application/json",
                       lock=True)
        return payload, [f"{base}/{name}" for name in companions]

    @staticmethod
    def round_trip_check(payload: bytes) -> tuple[list[XptColumn], list[dict[str, Any]]]:
        """把导出的 XPT 读回来（自洽性校验；真实 SAS 互操作性见 xpt.py 的声明）。"""
        return read_xpt(payload)


def _csv_value(value: Any, column: XptColumn) -> Any:
    if value in (None, ""):
        return "." if column.type == "num" else ""
    return value


def _content_type(export_format: str) -> str:
    return {"xpt": "application/x-sas-transport", "csv": "text/csv"}[export_format]
