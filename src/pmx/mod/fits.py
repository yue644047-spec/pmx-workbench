# -*- coding: utf-8 -*-
"""MOD-04 拟合结果登记：目标函数值、参数个数与观测数。

为什么需要这张表：模型比较要回答「同一个数据集上，两个模型的目标函数差多少」，
而目标函数值此前只存在于一次性的接口响应里，运行记录里也没有结构化字段。
没有可查询的拟合结果，模型比较只能并列定义，不能谈任何统计口径。

口径上的三条坚持：
  * **不把 OFV 当 -2LL**：AIC/BIC 只在确知似然口径时才算，本版一律不算；
  * 记录必须带数据集、引擎与方法——这三者任一不同，目标函数就不可直接相减；
  * 每次登记都进审计：拟合结果会影响选型结论，属于受控数据。
"""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import select

from ..audit import AuditTrail
from ..errors import BusinessRule, PlatformError
from .models import FIT_METHODS, FitResult, ModelDefinition


class FitResultService:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)

    # ---------------- 登记 ----------------

    def record(self, *, project_id: str, model: str, ofv: float, n_params: int,
               n_obs: int, actor: str, method: str = "FO", engine_ref: str = "",
               converged: bool = True, experimental: bool = False,
               source_task_id: str = "", note: str = "",
               dataset_code: str | None = None, dataset_version: int | None = None,
               trace_id: str = "") -> FitResult:
        definition = self._model(project_id=project_id, model=model)
        method = str(method or "").strip().upper()
        if method not in FIT_METHODS:
            raise BusinessRule(f"未知拟合方法：{method}（限 {'、'.join(FIT_METHODS)}）")
        try:
            value = float(ofv)
        except (TypeError, ValueError) as exc:
            raise BusinessRule(f"目标函数值必须是数值（当前 {ofv!r}）") from exc
        if not math.isfinite(value):
            raise BusinessRule("目标函数值必须是有限数")
        try:
            params, obs = int(n_params), int(n_obs)
        except (TypeError, ValueError) as exc:
            raise BusinessRule("参数个数与观测数必须是整数") from exc
        if params < 1:
            raise BusinessRule("参数个数必须至少为 1")
        if obs < 1:
            raise BusinessRule("观测数必须至少为 1")
        if obs < params:
            raise BusinessRule(f"观测数（{obs}）不能少于参数个数（{params}）")

        fit = FitResult(
            project_id=project_id, model_id=definition.id, model_ref=definition.ref,
            # 实际拟合用的数据集优先于模型绑定的数据集：可比性看的是「这次跑的是哪份数据」
            dataset_code=(definition.dataset_code if dataset_code is None else dataset_code),
            dataset_version=(definition.dataset_version if dataset_version is None
                             else int(dataset_version)),
            engine_ref=engine_ref, method=method, ofv=value, n_params=params,
            n_obs=obs, converged=bool(converged), experimental=bool(experimental),
            source_task_id=source_task_id, note=note, created_by=actor)
        self.session.add(fit)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="model_fit",
                          object_id=fit.id, trace_id=trace_id,
                          after={"model": definition.ref, "ofv": value,
                                 "n_params": params, "n_obs": obs, "method": method,
                                 "engine_ref": engine_ref, "converged": bool(converged)})
        self.session.flush()
        return fit

    # ---------------- 查询 ----------------

    def list(self, *, project_id: str, model_id: str = "") -> list[FitResult]:
        stmt = select(FitResult).where(FitResult.project_id == project_id)
        if model_id:
            stmt = stmt.where(FitResult.model_id == model_id)
        return list(self.session.execute(
            stmt.order_by(FitResult.created_at.desc(), FitResult.id.desc())).scalars())

    def latest(self, *, project_id: str, model_id: str) -> FitResult | None:
        """每次模型比较取**最后一次**拟合：模型没改，重跑应该覆盖结论。"""
        return self.session.execute(
            select(FitResult).where(FitResult.project_id == project_id,
                                    FitResult.model_id == model_id)
            .order_by(FitResult.created_at.desc(), FitResult.id.desc())
            .limit(1)).scalar_one_or_none()

    # ---------------- 内部 ----------------

    def _model(self, *, project_id: str, model: str) -> ModelDefinition:
        row = self.session.get(ModelDefinition, str(model))
        if row is None:
            code, _, version = str(model).partition("@")
            try:
                number = int(version)
            except ValueError:
                number = 0
            row = self.session.execute(select(ModelDefinition).where(
                ModelDefinition.project_id == project_id,
                ModelDefinition.code == code,
                ModelDefinition.version == number)).scalar_one_or_none()
        if row is None or row.project_id != project_id:
            raise PlatformError(f"模型不存在或不属于该项目：{model}")
        return row
