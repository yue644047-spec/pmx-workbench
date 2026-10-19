# -*- coding: utf-8 -*-
"""分析域服务：ANA-01 数据探索、ANA-02 NCA 分析。

两个硬前提：① 数据集必须已过 QG2（走 DatasetService 的物理拦截）；
② 引擎版本由调用方给出并记入运行记录（复现三要素之一）。

数据入口：本地 DEV 直接从 L0 对象读 CSV 解析成行（`load_rows`）；生产应由标准层（L1）
供数，这一层替换点写在方法注释里。
"""

from __future__ import annotations

import csv
import io
import time
from dataclasses import asdict
from typing import Any

from sqlalchemy import select

from ..audit import AuditTrail
from ..dat.service import DatasetService
from ..errors import BusinessRule, PlatformError
from ..storage import ObjectStore
from .explore import DuplicateTimepoint, Exploration, explore, mark_outliers
from .models import KIND_EXPLORE, KIND_NCA, AnalysisRun, NcaResultRow, OutlierDecision
from .nca import MissingDosingInfo, NcaConfig, check_dosing, nca_batch


class AnalysisService:
    def __init__(self, session, store: ObjectStore | None = None) -> None:
        self.session = session
        self.store = store
        self.audit = AuditTrail(session)
        self.datasets = DatasetService(session, store)

    # ---------------- 数据入口 ----------------

    def load_rows(self, *, dataset_code: str, dataset_version: int | None = None) -> list[dict]:
        """从数据集对应的 L0 对象读行（DEV：CSV）。

        生产替换点：应从 L1 标准层按受控术语读取；这里保留同一签名，便于替换。
        """
        dataset = self.datasets.assert_usable_for_run(dataset_code=dataset_code,
                                                      version=dataset_version)
        if self.store is None:
            raise BusinessRule("未接对象存储，无法读取数据集内容")
        if not dataset.source_object_key.endswith(".csv"):
            raise BusinessRule("当前仅支持 CSV 对象读取（标准层读取为后续项）")
        blob = self.store.get(dataset.source_object_key)
        reader = csv.DictReader(io.StringIO(blob.decode("utf-8-sig")))
        return [dict(row) for row in reader]

    # ---------------- ANA-01 探索 ----------------

    def run_exploration(self, *, project_id: str, dataset_code: str, rows: list[dict],
                        actor: str, dataset_version: int = 1, group_col: str = "",
                        task_id: str = "", engine_ref: str = "", trace_id: str = "") -> dict:
        self.datasets.assert_usable_for_run(dataset_code=dataset_code, version=dataset_version)
        started = time.perf_counter()
        try:
            result: Exploration = explore(rows, group_col=group_col)
        except DuplicateTimepoint as exc:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="analysis_run",
                                         object_id=f"{dataset_code}@{dataset_version}",
                                         outcome="deny",
                                         reason=f"探索被阻断：{exc}", trace_id=trace_id)
            raise
        elapsed_ms = (time.perf_counter() - started) * 1000

        run = AnalysisRun(project_id=project_id, kind=KIND_EXPLORE, task_id=task_id,
                          dataset_code=dataset_code, dataset_version=dataset_version,
                          params={"group_col": group_col},
                          summary={"subjects": result.subjects, "rows": result.rows_in,
                                   "descriptive": result.descriptive,
                                   "blq_ratio": result.blq_ratio,
                                   "outlier_marks": result.outlier_marks,
                                   "rows_unchanged": result.rows_unchanged},
                          warnings=result.warnings, elapsed_ms=elapsed_ms,
                          engine_ref=engine_ref, created_by=actor)
        self.session.add(run)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="analysis_run",
                          object_id=run.id, trace_id=trace_id,
                          after={"kind": KIND_EXPLORE, "dataset": f"{dataset_code}@{dataset_version}",
                                 "rows_in": result.rows_in, "rows_out": result.rows_out,
                                 "outliers_marked": len(result.outlier_marks),
                                 "warnings": result.warnings})
        self.session.flush()
        return {"run_id": run.id, "elapsed_ms": elapsed_ms, "rows_in": result.rows_in,
                "rows_out": result.rows_out, "subjects": result.subjects,
                "descriptive": result.descriptive, "blq_ratio": result.blq_ratio,
                "outlier_marks": result.outlier_marks, "warnings": result.warnings,
                "rows_unchanged": result.rows_unchanged}

    def sign_outlier_decision(self, *, run_id: str, subject_id: str, row_ref: str,
                              decision: str, signed_by: str, note: str = "",
                              trace_id: str = "") -> OutlierDecision:
        if not signed_by:
            raise BusinessRule("离群点处置决定必须由人工签署后方可生效")
        if decision not in ("保留", "排除", "待定"):
            raise BusinessRule(f"未知处置决定：{decision}")
        row = OutlierDecision(run_id=run_id, subject_id=subject_id, row_ref=str(row_ref),
                              decision=decision, signed_by=signed_by, note=note)
        self.session.add(row)
        self.audit.record(actor_id=signed_by, action="sign", object_type="outlier_decision",
                          object_id=f"{run_id}#{row_ref}", trace_id=trace_id,
                          after={"subject": subject_id, "decision": decision, "note": note})
        self.session.flush()
        return row

    # ---------------- ANA-02 NCA ----------------

    def run_nca(self, *, project_id: str, dataset_code: str, rows: list[dict], config: NcaConfig,
                actor: str, dataset_version: int = 1, task_id: str = "", engine_ref: str = "",
                trace_id: str = "") -> dict:
        self.datasets.assert_usable_for_run(dataset_code=dataset_code, version=dataset_version)

        # ④ 给药信息缺失 → 拒绝运行并列出缺项
        missing = check_dosing(config)
        if missing:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="analysis_run",
                                         object_id=f"{dataset_code}@{dataset_version}",
                                         outcome="deny",
                                         reason=f"给药信息缺失：{'、'.join(missing)}",
                                         trace_id=trace_id)
            raise MissingDosingInfo(f"给药信息缺失，拒绝运行：{'、'.join(missing)}")

        started = time.perf_counter()
        results = nca_batch(rows, config)
        elapsed_ms = (time.perf_counter() - started) * 1000

        run = AnalysisRun(project_id=project_id, kind=KIND_NCA, task_id=task_id,
                          dataset_code=dataset_code, dataset_version=dataset_version,
                          params={k: v for k, v in asdict(config).items()},
                          summary={"subjects": len(results),
                                   "reportable": sum(1 for r in results if r.reportable)},
                          warnings=sorted({w for r in results for w in r.warnings}),
                          elapsed_ms=elapsed_ms, engine_ref=engine_ref, created_by=actor)
        self.session.add(run)
        self.session.flush()
        for r in results:
            self.session.add(NcaResultRow(run_id=run.id, subject_id=r.subject_id,
                                          reportable=r.reportable, reason=r.reason,
                                          points_used=r.points_used, params=r.params))
        self.audit.record(actor_id=actor, action="create", object_type="analysis_run",
                          object_id=run.id, trace_id=trace_id,
                          after={"kind": KIND_NCA, "dataset": f"{dataset_code}@{dataset_version}",
                                 "subjects": len(results),
                                 "reportable": run.summary["reportable"],
                                 "elapsed_ms": round(elapsed_ms, 2),
                                 "warnings": run.warnings})
        self.session.flush()
        return {"run_id": run.id, "elapsed_ms": elapsed_ms, "subjects": len(results),
                "reportable": run.summary["reportable"],
                "warnings": run.warnings,
                "not_reportable": [{"subject": r.subject_id, "reason": r.reason}
                                   for r in results if not r.reportable]}

    def reportable_results(self, run_id: str) -> list[dict]:
        """可报结果：只返回 reportable=True 的个体（ANA-02 验收③）。"""
        rows = self.session.execute(
            select(NcaResultRow).where(NcaResultRow.run_id == run_id,
                                       NcaResultRow.reportable.is_(True))).scalars()
        return [{"subject_id": r.subject_id, "params": r.params, "points_used": r.points_used}
                for r in rows]

    def all_results(self, run_id: str) -> list[dict]:
        rows = self.session.execute(
            select(NcaResultRow).where(NcaResultRow.run_id == run_id)).scalars()
        return [{"subject_id": r.subject_id, "reportable": r.reportable, "reason": r.reason,
                 "params": r.params} for r in rows]

    def get_run(self, run_id: str) -> AnalysisRun:
        run = self.session.get(AnalysisRun, run_id)
        if run is None:
            raise BusinessRule(f"分析运行不存在：{run_id}")
        return run

    @staticmethod
    def mark_only_marks(rows: list[dict]) -> list[dict]:
        """对外暴露「只标记不剔除」的语义，供 API 层断言行数不变（ANA-01 验收①）。"""
        return mark_outliers(rows)
