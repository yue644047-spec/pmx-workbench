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
from .models import (PRIORITIES, STATUS_DISABLED, STATUS_REGISTERED, TASK_QUEUED, TASK_TYPES,
                     Engine, RunTask)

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
                   "贝叶斯": "BAYES", "QSP": "QSP", "优化": "OPT"}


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
                    priority: str = "生产", trace_id: str = "") -> tuple[RunTask, bool]:
        """返回 (任务, 是否为重复提交命中既有任务)。"""
        if task_type not in TASK_TYPES:
            raise BusinessRule(f"未知任务类型：{task_type}（限 {TASK_TYPES}）")
        if priority not in PRIORITIES:
            raise BusinessRule(f"未知优先级：{priority}（限 {PRIORITIES}）")
        engine_code = engine_code or ENGINE_FOR_TASK[task_type]

        # ① 数据集物理拦截：未过 QG2 一律拒绝，并在审计里留下拒绝事件
        try:
            dataset = self.datasets.assert_usable_for_run(dataset_code=dataset_code,
                                                          version=dataset_version)
        except Exception as exc:
            self._deny(actor, "run_task", f"{task_type}/{dataset_code}@{dataset_version}",
                       f"数据集未过 QG2，任务提交被拦截：{exc}", trace_id)
            raise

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
                            dataset_version=dataset.version, model_ref=model_ref, params=params)
        existing = self.session.execute(
            select(RunTask).where(RunTask.fingerprint == fp)).scalar_one_or_none()
        if existing is not None:
            return existing, True

        task = RunTask(project_id=project_id, task_type=task_type, engine_code=engine_code,
                       engine_version=engine_version, dataset_code=dataset_code,
                       dataset_version=dataset.version, model_ref=model_ref, params=params,
                       priority=priority, fingerprint=fp, submitted_by=actor,
                       engine_ref=engine.ref, data_hash=dataset.source_sha256 or "")
        self.session.add(task)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="run_task",
                          object_id=task.id, trace_id=trace_id,
                          after={"type": task_type, "engine": engine.ref,
                                 "dataset": dataset.ref, "priority": priority,
                                 "fingerprint": fp, "status": TASK_QUEUED})
        self.session.flush()
        return task, False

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
