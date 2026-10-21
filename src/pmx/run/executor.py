# -*- coding: utf-8 -*-
"""运行队列执行器：把「运行中」的任务真正交给引擎，跑完把结果落库。

为什么需要这一层：调度器只负责改状态，界面上的「算过的结果」因此一直是空壳。
执行器补齐链路的最后一环：取任务 → 读锁库数据集 → 组装引擎参数 → 调度引擎 → 回写结果/失败原因。

约定：
  * 只执行队内任务，不负责排队与配额（那是调度器的事）；
  * 一次执行一条，异常不外抛：失败写进 `failure_detail` 并留运行事件，供界面展示；
  * 未验证的引擎在这里同样拒绝（与提交时的口径一致，不另开旁路）。
"""

from __future__ import annotations

import json
import platform
from typing import Any

from ..ana.service import AnalysisService
from ..audit import AuditTrail
from ..engine.contracts import TaskSpec
from ..engine.registry import default_registry
from ..errors import BusinessRule
from ..gov.models import utcnow
from ..storage import ObjectStore
from .models import (STATUS_DISABLED, TASK_DONE, TASK_FAILED, TASK_QUEUED, TASK_RUNNING,
                     TASK_TERMINAL, RunTask)
from .service import RunService

# 运行域用大写引擎代号，引擎注册表用小写；两边只在执行这里对齐一次
_REGISTRY_CODE = {"NCA": "nca", "NLME": "nlme", "PBPK": "pbpk", "PBBM": "pbbm",
                  "BAYES": "bayes", "QSP": "qsp", "OPT": "optimize", "MODEL": "model"}


def registry_ref(*, engine_code: str, engine_version: str) -> str:
    code = _REGISTRY_CODE.get(engine_code.upper(), engine_code.lower())
    return f"{code}@{engine_version}"


class TaskExecutor:
    def __init__(self, session, store: ObjectStore | None = None) -> None:
        from ..storage import default_store

        self.session = session
        self.store = store or default_store()
        self.run = RunService(session, self.store)
        self.analysis = AnalysisService(session, self.store)
        self.audit = AuditTrail(session)

    def execute(self, task_id: str, *, actor: str = "worker") -> RunTask:
        task = self.session.get(RunTask, task_id)
        if task is None:
            raise BusinessRule(f"任务不存在：{task_id}")
        if task.status in TASK_TERMINAL:
            return task

        if task.status == TASK_QUEUED:
            task.status = TASK_RUNNING
            task.started_at = task.started_at or utcnow()
        # 调度器可能已经把状态改成「运行中」，但日志里的「开始」只能由执行器写：
        # 两者都不写的话，界面就会出现「运行中」却没有任何开始记录。
        if not any(item.get("stage") == "开始" for item in self.run.events_of(task.id)):
            self.run.record_event(task, stage="开始", message=f"{actor} 开始执行")

        try:
            # 提交时验过，但引擎可能在排队期间被停用/撤销验证：执行前再核一次
            engine = self.run.get_engine(task.engine_code, task.engine_version)
            if engine.status == STATUS_DISABLED or not engine.verified:
                raise BusinessRule(
                    f"引擎 {engine.ref} 当前不可执行（"
                    f"{'已停用' if engine.status == STATUS_DISABLED else '未通过验证'}）")
            spec = TaskSpec(
                task_id=task.id, task_type=task.task_type,
                engine_ref=registry_ref(engine_code=task.engine_code,
                                        engine_version=task.engine_version),
                dataset_ref=(f"{task.dataset_code}@{task.dataset_version}"
                             if task.dataset_code else "adhoc"),
                params=self._params(task),
                seed=(task.params or {}).get("seed"),
                priority=task.priority)
            result = default_registry().dispatch(spec, session=self.session, actor=actor)
            task.result_json = {"status": result.status,
                                "parameters": result.parameters,
                                "diagnostics": result.diagnostics}
            task.status = TASK_DONE if result.status == "成功" else TASK_FAILED
            task.failure_detail = ("" if result.status == "成功"
                                   else str(result.diagnostics.get("error") or "引擎返回失败"))
            task.environment_snapshot = json.dumps(self._environment(task), ensure_ascii=False)
            task.executed_by = actor
            task.finished_at = utcnow()
            self.run.record_event(
                task, stage="结束",
                level="info" if result.status == "成功" else "error",
                message=(f"引擎返回：{result.status}"
                         + (f"（{task.failure_detail}）" if task.failure_detail else "")))
        except Exception as exc:                        # noqa: BLE001 失败要落库，不能悬空
            task.status = TASK_FAILED
            task.failure_detail = f"{type(exc).__name__}: {exc}"
            task.executed_by = actor
            task.finished_at = utcnow()
            self.run.record_event(task, stage="失败", level="error",
                                  message=task.failure_detail)
        self.session.flush()
        return task

    # ---------------- 参数组装 ----------------

    def _params(self, task: RunTask) -> dict[str, Any]:
        """数据集类任务由执行器读数据，调用方不必把整份数据塞进请求。"""
        params = dict(task.params or {})
        if task.task_type == "NCA" and not params.get("rows"):
            params["rows"] = self._rows(task)
        if task.task_type == "NLME" and not params.get("subjects"):
            params["subjects"] = self._subjects(task)
        return params

    def _rows(self, task: RunTask) -> list[dict[str, Any]]:
        rows = self.analysis.load_rows(dataset_code=task.dataset_code,
                                       dataset_version=task.dataset_version)
        return [{str(key).upper(): value for key, value in row.items()} for row in rows]

    def _subjects(self, task: RunTask) -> list[dict[str, Any]]:
        rows = self._rows(task)
        default_dose = float((task.params or {}).get("dose", 1.0))
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            subject = str(row.get("USUBJID") or row.get("SUBJID") or "")
            if not subject or row.get("TIME") in (None, "") or row.get("CONC") in (None, ""):
                continue
            item = grouped.setdefault(subject, {"id": subject, "times": [], "obs": [],
                                                "dose": default_dose})
            item["times"].append(float(row["TIME"]))
            item["obs"].append(float(row["CONC"]))
            if row.get("DOSE") not in (None, ""):
                item["dose"] = float(row["DOSE"])
        return list(grouped.values())

    def _environment(self, task: RunTask) -> dict[str, Any]:
        entry = default_registry().get(registry_ref(engine_code=task.engine_code,
                                                   engine_version=task.engine_version))
        return {"engine_ref": entry.manifest.ref,
                "kernel_build": entry.manifest.kernel_build,
                "python": platform.python_version(),
                "platform": platform.platform(),
                "dataset": f"{task.dataset_code}@{task.dataset_version}",
                "data_hash": task.data_hash}
