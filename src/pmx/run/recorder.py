# -*- coding: utf-8 -*-
"""把一次执行的结果登记成运行记录，并附上可画的诊断点。

为什么要有这一层：诊断图上的每个点都要能追回"哪次运行、哪份数据、什么参数"。
所以运行记录与诊断点一起写，而不是界面上临时算一遍。
"""

from __future__ import annotations

import hashlib
from typing import Any, Iterable

from ..run.diagnostics import gof_from_terminal_fit, validate_points


def _fingerprint(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def record_run(session: Any, *, project_id: str, dataset_code: str, dataset_version: int,
               engine_ref: str, task_type: str, rows: Iterable[dict[str, Any]],
               computed: dict[str, float], submitted_by: str,
               task_id: str | None = None) -> Any:
    """登记一次运行；能从结果里算出诊断点时一并写入。

    只写**能追溯**的东西：引擎引用、数据引用、参数、指纹。算不出诊断点就留空并写原因。
    """
    from ..run.models import RunTask

    engine_code, _, engine_version = engine_ref.partition("@")
    row_list = list(rows)
    lambda_z = computed.get("lambda_z") or computed.get("lambda_z".upper()) or 0.0
    diagnostics: list[dict[str, float]] = []
    diagnostics_note = "引擎未回传逐点预测，诊断图暂不可用"
    if lambda_z and float(lambda_z) > 0:
        try:
            gof = gof_from_terminal_fit(row_list, lambda_z=float(lambda_z))
            diagnostics = validate_points(gof.get("points") or [])
            diagnostics_note = "" if diagnostics else gof.get("reason", "")
        except ValueError as exc:
            diagnostics_note = f"诊断计算失败：{exc}"

    identifier = task_id or f"run-{_fingerprint(project_id, dataset_code, engine_ref)[:12]}"
    params: dict[str, Any] = {"computed": dict(computed), "diagnostics": diagnostics,
                              "diagnostics_note": diagnostics_note}
    from ..gov.models import utcnow
    finished = utcnow()
    task = RunTask(
        id=identifier, project_id=project_id, task_type=task_type,
        engine_code=engine_code, engine_version=engine_version or "1.0.0",
        dataset_code=dataset_code, dataset_version=dataset_version,
        params=params, priority="生产", status="完成",
        fingerprint=_fingerprint(identifier, engine_ref, dataset_code),
        submitted_by=submitted_by, engine_ref=engine_ref,
        # 即时执行：登记时任务已经跑完，开始与结束都取当下，
        # 这样列表里的用时是真实区间而不是 0 或负值。
        started_at=finished, finished_at=finished)
    session.add(task)
    session.flush()
    return task
