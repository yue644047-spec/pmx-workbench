# -*- coding: utf-8 -*-
"""引擎注册表与统一任务接口的验收测试。

重点：注册校验、能力匹配、失败结构化、审计留痕。
这些是"引擎"和"脚本"的区别所在，必须逐条钉住。
"""

from __future__ import annotations

import math

import pytest
from sqlalchemy import func, select

from pmx.db import get_engine, session_scope
from pmx.engine.contracts import ContractError, EngineManifest, TaskSpec
from pmx.engine.registry import default_registry

TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 8.0]


def spec(task_type: str, engine_ref: str, params: dict, task_id: str = "t-1") -> TaskSpec:
    return TaskSpec(task_id=task_id, task_type=task_type, engine_ref=engine_ref,
                    dataset_ref="DS-DEMO@1", params=params)


def nlme_subjects(cl: float = 1.5, v: float = 10.0, dose: float = 100.0):
    return [{"times": TIMES, "obs": [(dose / v) * math.exp(-(cl / v) * t) for t in TIMES],
             "dose": dose}]


def test_全部引擎都已注册():
    registry = default_registry()
    refs = sorted(manifest.ref for manifest in registry.list())
    assert refs == ["bayes@1.0.0", "model@1.0.0", "nca@1.0.0", "nlme@1.0.0",
                    "optimize@1.0.0", "pbbm@1.0.0", "pbpk@1.0.0", "qsp@1.0.0"]
    for manifest in registry.list():
        manifest.validate()


def test_重复注册被拒绝():
    registry = default_registry()
    with pytest.raises(ContractError):
        registry.register(registry.list()[0], lambda task: None)


def test_未注册引擎被拒绝并提示已有引擎():
    registry = default_registry()
    with pytest.raises(ContractError) as err:
        registry.dispatch(spec("QSP", "unknown@1.0.0", {}))
    assert "qsp@1.0.0" in str(err.value)


def test_任务类型与引擎能力不匹配被拒绝():
    registry = default_registry()
    with pytest.raises(ContractError) as err:
        registry.dispatch(spec("NLME", "nca@1.0.0", {}))
    assert "能力" in str(err.value) or "task" in str(err.value).lower()


def test_未通过验证的引擎不得调度():
    registry = default_registry()
    manifest = EngineManifest(engine_code="draft", version="0.1.0",
                              capability={"x": True},
                              io_contract={"input": {}, "output": {}},
                              resource_profile={"cpu": 1}, supported_task_types=("QSP",))
    registry.register(manifest, lambda task: None, verified=False)
    with pytest.raises(ContractError):
        registry.dispatch(spec("QSP", "draft@0.1.0", {}))


def test_执行失败被结构化而不是抛出():
    registry = default_registry()
    result = registry.dispatch(spec("QSP", "qsp@1.0.0", {"volume": 0.0}))
    assert result.status == "失败"
    assert "error" in result.diagnostics


def test_各引擎都能通过统一接口调度():
    registry = default_registry()
    results = {
        "nca": registry.dispatch(spec("NCA", "nca@1.0.0", {
            "rows": [{"USUBJID": "S1", "TIME": t, "CONC": (100 / 10) * math.exp(-0.15 * t)}
                     for t in TIMES],
            "config": {"dose": 100.0, "route": "IV", "dose_times": [0.0]}})),
        "nlme": registry.dispatch(spec("NLME", "nlme@1.0.0", {
            "subjects": nlme_subjects(),
            "config": {"v": 10.0, "dose": 100.0, "sigma_prop": 0.01, "omega_cl": 0.2,
                       "lower": 0.3, "upper": 8.0}})),
        "pbpk": registry.dispatch(spec("PBPK", "pbpk@1.0.0", {
            "central_volume": 3.0, "clearance": 1.2, "dose": 100.0, "t_end": 24.0})),
        "pbbm": registry.dispatch(spec("PBBM", "pbbm@1.0.0", {
            "dose": 100.0, "solubility": 50.0, "dissolution_rate": 2.0,
            "precipitation_rate": 0.1, "permeability": 5.0, "clearance": 0.0,
            "central_volume": 10.0})),
        "bayes": registry.dispatch(spec("贝叶斯", "bayes@1.0.0", {
            "dose": 100.0, "times": TIMES,
            "obs": [(100 / 10) * math.exp(-0.15 * t) for t in TIMES],
            "sigma": 0.05, "n_iter": 1500, "burn_in": 400})),
        "qsp": registry.dispatch(spec("QSP", "qsp@1.0.0", {"dose": 50.0, "t_end": 100.0})),
        "optimize": registry.dispatch(spec("优化", "optimize@1.0.0", {
            "objective": "quadratic", "target": [1.0, 2.0], "x0": [0.0, 0.0]})),
    }
    for name, result in results.items():
        assert result.status == "成功", (name, result.diagnostics)
        assert result.diagnostics["kernel_build"]
    assert abs(results["optimize"].parameters["x"][0] - 1.0) < 1e-3


def test_调度会写入审计():
    from pmx.audit import AuditEvent

    registry = default_registry()
    engine = get_engine()
    with session_scope(engine) as session:
        before = session.execute(select(func.count()).select_from(AuditEvent)).scalar_one()
    with session_scope(engine) as session:
        registry.dispatch(spec("QSP", "qsp@1.0.0", {"dose": 10.0, "t_end": 24.0},
                               task_id="t-audit"), session=session, actor="tester")
    with session_scope(engine) as session:
        after = session.execute(select(func.count()).select_from(AuditEvent)).scalar_one()
        row = session.execute(select(AuditEvent).where(
            AuditEvent.object_id == "t-audit")).scalars().first()
    assert after > before
    assert row is not None and row.action == "engine.dispatch"
