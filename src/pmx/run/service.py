# -*- coding: utf-8 -*-
"""运行域服务：RUN-01 任务提交与参数校验（含 4.1 引擎注册与验证口径）。

对齐 V2.1 验收标准：
  ① 引用未过 QG2 的数据集 → 物理拦截 + 审计拒绝事件；
  ② 指定未通过验证的引擎版本 → 拒绝并列出该版本的验证状态；
  ③ 参数组合冲突 → 返回具体冲突提示且不生成任务；
  ④ 重复提交同一任务指纹 → 返回既有任务标识而非新建。

以及 4.1 的三条工程约定：注册三要素缺一即无效；未验证版本禁接正式任务；
版本不存在/已停用/契约不匹配必须显式报错，禁止「就近版本」静默代偿。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select

from ..audit import AuditTrail
from ..dat.service import DatasetService
from ..errors import AuthDenied, BusinessRule, EngineUnverified, PlatformError
from ..storage import ObjectStore
from .models import (PRIORITIES, STATUS_DISABLED, STATUS_REGISTERED, TASK_CANCELLED, TASK_DONE,
                     TASK_FAILED, TASK_QUEUED, TASK_RUNNING, TASK_TERMINAL, TASK_TYPES, Engine,
                     RunTask)

# 参数组合冲突规则：task_type → [(条件, 冲突说明)]
CONFLICT_RULES: dict[str, list[tuple[dict[str, Any], str]]] = {
    "NLME": [
        ({"method": "SAEM", "convergence": "gradient"},
         "SAEM 为随机逼近算法，不接受 gradient 收敛准则（应使用 stochastic 或 ofv）"),
        ({"method": "FO", "convergence": "stochastic"},
         "FO 为确定性算法，与 stochastic 收敛准则冲突"),
    ],
    "NCA": [
        ({"auc_method": "lin_up_log_down", "blq_rule": "exclude_all"},
         "AUC 采用线性对数梯形法时不得整点剔除 BLQ（须使用 lin_up_log_down 对应规则）"),
    ],
}

ENGINE_FOR_TASK = {"NCA": "NCA", "NLME": "NLME", "PBPK": "PBPK", "PBBM": "PBBM",
                   "贝叶斯": "BAYES", "QSP": "QSP", "优化": "OPT", "模型模拟": "MODEL"}

# 不吃数据的任务：模拟用的是给定模型与给药方案，不该被「必须先锁库」挡住
DATA_FREE_TASK_TYPES = ("模型模拟",)


def fingerprint_of(*, project_id: str, task_type: str, engine_code: str, engine_version: str,
                   dataset_code: str, dataset_version: int, model_ref: str,
                   params: dict[str, Any]) -> str:
    payload = json.dumps({"project": project_id, "task": task_type, "engine": engine_code,
                          "engine_version": engine_version, "dataset": dataset_code,
                          "dataset_version": dataset_version, "model": model_ref,
                          "params": params}, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class RunService:
    def __init__(self, session, store: ObjectStore | None = None) -> None:
        self.session = session
        self.store = store
        self.audit = AuditTrail(session)
        self.datasets = DatasetService(session, store)

    # ---------------- 引擎注册与验证（4.1） ----------------

    def register_engine(self, *, engine_code: str, version: str, capability: dict,
                        io_contract: dict, resource_profile: dict, actor: str,
                        trace_id: str = "") -> Engine:
        missing = [name for name, part in (("能力声明", capability), ("输入输出契约", io_contract),
                                           ("资源画像", resource_profile)) if not part]
        if missing:
            self._deny(actor, "engine", f"{engine_code}@{version}",
                       f"注册信息缺 {'、'.join(missing)}，注册无效", trace_id)
            raise BusinessRule(f"引擎注册无效：缺少 {'、'.join(missing)}（三要素缺一不可）")
        engine = Engine(engine_code=engine_code, version=version, capability=capability,
                        io_contract=io_contract, resource_profile=resource_profile,
                        registered_by=actor)
        self.session.add(engine)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="engine",
                          object_id=engine.ref, trace_id=trace_id,
                          after={"capability": capability, "verified": False})
        self.session.flush()
        return engine

    def verify_engine(self, *, engine_code: str, version: str, report_ref: str,
                      actor: str) -> Engine:
        from ..gov.models import utcnow
        engine = self.get_engine(engine_code, version)
        engine.verified = True
        engine.verification_report = report_ref
        engine.verified_at = utcnow()
        self.audit.record(actor_id=actor, action="approve", object_type="engine",
                          object_id=engine.ref, reason="基准验证通过",
                          after={"report": report_ref})
        self.session.flush()
        return engine

    def disable_engine(self, *, engine_code: str, version: str, actor: str) -> Engine:
        engine = self.get_engine(engine_code, version)
        engine.status = STATUS_DISABLED
        self.audit.record(actor_id=actor, action="update", object_type="engine",
                          object_id=engine.ref, after={"status": STATUS_DISABLED})
        self.session.flush()
        return engine

    def get_engine(self, engine_code: str, version: str) -> Engine:
        engine = self.session.execute(
            select(Engine).where(Engine.engine_code == engine_code,
                                 Engine.version == version)).scalar_one_or_none()
        if engine is None:
            raise BusinessRule(f"引擎版本不存在：{engine_code}@{version}"
                                "（禁止就近版本代偿，请显式注册）")
        return engine

    # ---------------- RUN-01 任务提交 ----------------

    def submit_task(self, *, project_id: str, task_type: str, dataset_code: str,
                    dataset_version: int, params: dict[str, Any], actor: str,
                    engine_code: str = "", engine_version: str = "", model_ref: str = "",
                    priority: str = "生产", trace_id: str = "",
                    retry_of: str = "", attempt: int = 1) -> tuple[RunTask, bool]:
        """返回 (任务, 是否为重复提交命中既有任务)。

        重跑（retry_of 非空）是一次**新尝试**，指纹要加上尝试序号，
        否则会被去重规则拦成「命中既有任务」，重跑按钮就永远点不出第二次。
        """
        if task_type not in TASK_TYPES:
            raise BusinessRule(f"未知任务类型：{task_type}（限 {TASK_TYPES}）")
        if priority not in PRIORITIES:
            raise BusinessRule(f"未知优先级：{priority}（限 {PRIORITIES}）")
        engine_code = engine_code or ENGINE_FOR_TASK[task_type]
        if not engine_version:
            # 只注册了一个版本就用它（内置引擎即如此）；多版本时必须显式指定，
            # 不按「就近版本」猜——代偿会让结果与审计对不上。
            versions = list(self.session.execute(
                select(Engine.version).where(Engine.engine_code == engine_code)).scalars())
            if len(versions) == 1:
                engine_version = versions[0]

        # ① 数据集物理拦截：未过 QG2 一律拒绝，并在审计里留下拒绝事件。
        # 模拟类任务不绑定数据；其余任务没有数据集就当缺项拒绝。
        if dataset_code:
            try:
                dataset = self.datasets.assert_usable_for_run(dataset_code=dataset_code,
                                                              version=dataset_version)
            except Exception as exc:
                self._deny(actor, "run_task", f"{task_type}/{dataset_code}@{dataset_version}",
                           f"数据集未过 QG2，任务提交被拦截：{exc}", trace_id)
                raise
            dataset_version_value = dataset.version
        else:
            if task_type not in DATA_FREE_TASK_TYPES:
                self._deny(actor, "run_task", task_type,
                           f"任务类型 {task_type} 需要锁库数据集", trace_id)
                raise BusinessRule(f"任务类型 {task_type} 需要锁库数据集；模拟类任务可不填")
            dataset = None
            dataset_version_value = 0

        # ② 引擎版本：不存在 / 已停用 / 未验证都显式报错并给出验证状态
        engine = self.get_engine(engine_code, engine_version)
        if engine.status == STATUS_DISABLED or not engine.verified:
            status = ("已停用" if engine.status == STATUS_DISABLED
                      else f"未通过基准验证（验证报告：{engine.verification_report or '无'}）")
            self._deny(actor, "run_task", f"{task_type}/{engine.ref}", 
                       f"引擎版本不可用于正式任务：{status}", trace_id)
            raise EngineUnverified(f"引擎版本 {engine.ref} {status}，禁止承接正式任务")

        # ③ 参数组合冲突
        conflicts = self._check_conflicts(task_type, params)
        if conflicts:
            self._deny(actor, "run_task", f"{task_type}/{dataset_code}",
                       "参数组合冲突：" + "；".join(conflicts), trace_id)
            raise BusinessRule("参数组合冲突：" + "；".join(conflicts))

        # 模型准入：带 model_ref 的任务必须先过 QG3（MOD-03 验收④）
        if model_ref:
            from ..mod.service import ModelService

            ModelService(self.session, self.store).ensure_released(
                model_ref, hint="模型须先通过 QG3 评审。")

        # ④ 指纹去重
        fp = fingerprint_of(project_id=project_id, task_type=task_type, engine_code=engine_code,
                            engine_version=engine_version, dataset_code=dataset_code,
                            dataset_version=dataset_version_value, model_ref=model_ref, params=params)
        if retry_of:
            # 重跑不复制原任务的指纹：同一份输入跑第二次本来就该产生第二条记录。
            fp = hashlib.sha256(f"{fp}|retry-of:{retry_of}|attempt:{attempt}"
                                .encode("utf-8")).hexdigest()
        existing = self.session.execute(
            select(RunTask).where(RunTask.fingerprint == fp)).scalar_one_or_none()
        if existing is not None:
            return existing, True

        task = RunTask(project_id=project_id, task_type=task_type, engine_code=engine_code,
                       engine_version=engine_version, dataset_code=dataset_code,
                       dataset_version=dataset_version_value, model_ref=model_ref, params=params,
                       priority=priority, fingerprint=fp, submitted_by=actor,
                       engine_ref=engine.ref, data_hash=(dataset.source_sha256 or "") if dataset else "",
                       retry_of=retry_of, attempt=attempt)
        self.session.add(task)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="run_task",
                          object_id=task.id, trace_id=trace_id,
                          after={"type": task_type, "engine": engine.ref,
                                 "dataset": dataset.ref if dataset else "", "priority": priority,
                                 "fingerprint": fp, "status": TASK_QUEUED,
                                 "retry_of": retry_of, "attempt": attempt})
        self.session.flush()
        return task, False

    # ---------------- RUN-07 取消与重跑 ----------------（P1-FE-11 的服务层）

    def task_of(self, task_id: str) -> RunTask:
        task = self.session.get(RunTask, task_id)
        if task is None:
            raise BusinessRule(f"运行不存在：{task_id}")
        return task

    def cancel_task(self, *, task_id: str, actor: str, reason: str = "",
                    trace_id: str = "") -> RunTask:
        """取消排队中或运行中的任务。

        只认**还没结束**的任务：已完成/失败/已取消的取消请求一律报错并说明当前状态，
        而不是默默返回成功——否则界面会显示「已取消」，实际结果还在那儿。
        本版没有外部进程可杀，取消的真实含义是「标记终态 + 释放并发配额」，
        该口径写进返回值与审计，不假装停掉了计算。
        """
        from ..gov.models import utcnow

        task = self.task_of(task_id)
        if task.status in TASK_TERMINAL:
            raise BusinessRule(f"运行已是终态（{task.status}），不能取消")
        if task.status not in (TASK_QUEUED, TASK_RUNNING):
            raise BusinessRule(f"运行状态为 {task.status}，本版只支持取消排队中或运行中的任务")
        before = task.status
        task.status = TASK_CANCELLED
        task.cancel_reason = reason or "未填原因"
        task.finished_at = utcnow()
        self.audit.record(actor_id=actor, action="cancel", object_type="run_task",
                          object_id=task.id, reason=task.cancel_reason, trace_id=trace_id,
                          before={"status": before}, after={"status": TASK_CANCELLED,
                                                            "process": "仅标记终态，未中止外部进程"})
        self._log(task, stage="取消", level="warn",
                  message=f"运行被取消：{task.cancel_reason}",
                  fields={"from": before, "by": actor})
        self.session.flush()
        return task

    def retry_task(self, *, task_id: str, actor: str, trace_id: str = "") -> tuple[RunTask, bool]:
        """按原参数新建一次尝试；原任务保持不动（可追溯「第几次跑」）。

        只有失败与已取消允许重跑。已完成的任务再跑一遍没有意义，
        真要比对请新建模型/参数，而不是盖掉一条已验证的结果。
        """
        parent = self.task_of(task_id)
        if parent.status not in (TASK_FAILED, TASK_CANCELLED):
            raise BusinessRule(f"只有失败或已取消的运行可以重跑（当前：{parent.status}）")
        task, reused = self.submit_task(
            project_id=parent.project_id, task_type=parent.task_type,
            dataset_code=parent.dataset_code, dataset_version=parent.dataset_version,
            params=dict(parent.params or {}), actor=actor,
            engine_code=parent.engine_code, engine_version=parent.engine_version,
            model_ref=parent.model_ref, priority=parent.priority, trace_id=trace_id,
            retry_of=parent.id, attempt=(parent.attempt or 1) + 1)
        self.audit.record(actor_id=actor, action="retry", object_type="run_task",
                          object_id=task.id, reason=f"重跑自 {parent.id}",
                          trace_id=trace_id, after={"retry_of": parent.id,
                                                    "attempt": task.attempt,
                                                    "status": task.status})
        self._log(task, stage="入队", level="info",
                  message=f"由 {parent.id} 重跑（第 {task.attempt} 次尝试）",
                  fields={"retry_of": parent.id})
        self.session.flush()
        return task, reused

    def events_of(self, task_id: str) -> list[dict[str, Any]]:
        """运行日志（脱敏后的事件链）。日志与运行记录同库，按任务就能取全。"""
        from .observability import RunLogger

        self.task_of(task_id)
        return RunLogger(self.session, self.store).timeline(task_id=task_id)

    def record_event(self, task: RunTask, *, stage: str, message: str,
                     level: str = "info", fields: dict[str, Any] | None = None) -> None:
        """公开的运行事件入口：执行器与取消/重跑共用同一条日志链。"""
        self._log(task, stage=stage, level=level, message=message, fields=fields)

    def _log(self, task: RunTask, *, stage: str, level: str, message: str,
             fields: dict[str, Any] | None = None) -> None:
        """日志写失败不能让取消/重跑失败（RUN-05 验收②的同一口径）。"""
        from .observability import RunLogger

        RunLogger(self.session, self.store).safe_log(
            task_id=task.id, project_id=task.project_id, stage=stage, level=level,
            message=message, fields=fields or {}, engine_ref=task.engine_ref or "")

    @staticmethod
    def _check_conflicts(task_type: str, params: dict[str, Any]) -> list[str]:
        hits = []
        for condition, message in CONFLICT_RULES.get(task_type, []):
            if all(str(params.get(k)) == v for k, v in condition.items()):
                hits.append(message)
        timeout = params.get("engine_timeout")
        interval = params.get("checkpoint_interval")
        if isinstance(timeout, (int, float)) and isinstance(interval, (int, float)) \
                and interval >= timeout:
            hits.append("检查点间隔不小于引擎超时，长时任务无法落检查点")
        return hits

    def queue_positions(self, project_id: str) -> list[dict[str, Any]]:
        order = {p: i for i, p in enumerate(PRIORITIES)}
        rows = list(self.session.execute(
            select(RunTask).where(RunTask.project_id == project_id)).scalars())
        rows.sort(key=lambda t: (order.get(t.priority, 99), t.created_at))
        return [{"task": t.id, "priority": t.priority, "position": i + 1, "status": t.status}
                for i, t in enumerate(rows)]

    def _deny(self, actor: str, object_type: str, object_id: str, reason: str,
              trace_id: str) -> None:
        self.audit.record_standalone(actor_id=actor, action="deny", object_type=object_type,
                                     object_id=object_id, outcome="deny", reason=reason,
                                     trace_id=trace_id)
