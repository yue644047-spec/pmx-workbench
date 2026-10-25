# -*- coding: utf-8 -*-
"""引擎注册表与统一任务接口（P1-1.5.1 / P2-2.1.5）。

为什么需要它：引擎如果只是被测试直接 import 的模块，就没有注册校验、没有能力匹配、
没有审计留痕——那不叫引擎，叫脚本。这里把「注册 → 调度前校验 → 执行 → 结果结构」串起来，
所有计算引擎走同一条路径。

范围：只做**进程内同步调度**；分布式调度、断点续跑、优先级队列在 run 域里，不在这里重复。
复现三要素（`ReproducibilityTriple`）由调用方在归档前补齐；本模块只在结果里带出 kernel_build，
并明确不替调用方假装"可复现"。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .contracts import (EngineManifest, ContractError, TaskResult, TaskSpec, validate_dispatch)

__all__ = ["EngineEntry", "EngineRegistry", "default_registry", "KERNEL_BUILD"]

Handler = Callable[[TaskSpec], TaskResult]

KERNEL_BUILD = "pmx-core/0.1.0+zig-c++20"


@dataclass
class EngineEntry:
    manifest: EngineManifest
    handler: Handler
    verified: bool = True          # 是否通过基准验证（未通过不得调度到生产）
    disabled: bool = False


class EngineRegistry:
    """引擎注册表。注册校验三要素，调度前校验验证状态与能力匹配。"""

    def __init__(self) -> None:
        self._entries: dict[str, EngineEntry] = {}

    def register(self, manifest: EngineManifest, handler: Handler, *,
                 verified: bool = True, disabled: bool = False) -> EngineEntry:
        manifest.validate()
        if manifest.ref in self._entries:
            raise ContractError(f"引擎已注册，重复注册被拒绝：{manifest.ref}")
        entry = EngineEntry(manifest=manifest, handler=handler, verified=verified,
                            disabled=disabled)
        self._entries[manifest.ref] = entry
        return entry

    def get(self, engine_ref: str) -> EngineEntry:
        entry = self._entries.get(engine_ref)
        if entry is None:
            known = ", ".join(sorted(self._entries)) or "（空）"
            raise ContractError(f"未注册的引擎：{engine_ref}；已注册：{known}")
        return entry

    def list(self) -> list[EngineManifest]:
        return [entry.manifest for entry in self._entries.values()]

    def dispatch(self, task: TaskSpec, *, session: Any = None,
                 actor: str = "engine") -> TaskResult:
        """执行一次任务：任务校验 → 注册校验 → 能力匹配 → 执行 → 结果校验（→ 审计）。"""
        task.validate()
        entry = self.get(task.engine_ref)
        validate_dispatch(manifest=entry.manifest, verified=entry.verified,
                          disabled=entry.disabled, requested_task_type=task.task_type)
        try:
            result = entry.handler(task)
        except Exception as exc:                      # noqa: BLE001 统一转成结构化失败
            result = TaskResult(task_id=task.task_id, status="失败",
                                diagnostics={"error": f"{type(exc).__name__}: {exc}"})
        if result.task_id != task.task_id:
            raise ContractError(
                f"结果的任务标识与请求不一致：{result.task_id!r} != {task.task_id!r}")
        result.diagnostics.setdefault("engine_ref", entry.manifest.ref)
        result.diagnostics.setdefault("kernel_build", entry.manifest.kernel_build or KERNEL_BUILD)
        if session is not None:
            self._audit(session, task=task, result=result, actor=actor, entry=entry)
        return result

    @staticmethod
    def _audit(session: Any, *, task: TaskSpec, result: TaskResult, actor: str,
               entry: EngineEntry) -> None:
        from ..audit import AuditTrail

        AuditTrail(session).record(
            actor_id=actor, action="engine.dispatch", object_type="task",
            object_id=task.task_id,
            outcome="allow" if result.status == "成功" else "deny",
            reason=f"{entry.manifest.ref} {task.task_type}",
            after={"status": result.status,
                   "kernel_build": result.diagnostics.get("kernel_build", "")})


def _manifest(engine_code: str, task_types: tuple[str, ...], *, capability: dict[str, Any],
              io_contract: dict[str, Any]) -> EngineManifest:
    return EngineManifest(
        engine_code=engine_code, version="1.0.0", capability=capability,
        io_contract=io_contract,
        resource_profile={"cpu": 1, "memory_gb": 2, "gpu": False},
        kernel_build=KERNEL_BUILD, numeric_libs=("pmx_core",),
        supported_task_types=task_types)


def _result(task: TaskSpec, parameters: dict[str, Any], *,
            warnings: list[str] | None = None) -> TaskResult:
    return TaskResult(task_id=task.task_id, status="成功", parameters=parameters,
                      diagnostics={"module": "builtin-adapter"},
                      warnings=list(warnings or []))


# ---------------- 内置引擎适配器 ----------------

def _nca_handler(task: TaskSpec) -> TaskResult:
    from ..ana.nca import NcaConfig, nca_batch

    params = task.params
    config = NcaConfig(**params.get("config", {}))
    results = nca_batch(params.get("rows", []), config)
    return _result(task, {"subjects": [
        {"subject": item.subject_id, "reportable": item.reportable,
         "params": item.params, "warnings": item.warnings} for item in results]})


def _nlme_handler(task: TaskSpec) -> TaskResult:
    from ..ana.nlme import NlmeConfig, NlmeMultiConfig, fit_cl, fit_clvka

    params = task.params
    # 两套配置类不通用：fit_cl 用 NlmeConfig（V 固定），fit_clvka 用 NlmeMultiConfig。
    # 论文里常报 CL、V、Ka 三个典型值；只拟合 CL 时那两项对不上，
    # 所以按 fit 参数选择是否一并估 V 与 Ka（默认仍是原来的单参数口径）。
    if params.get("fit") == "clvka_iiv":
        from ..ana.nlme import NlmeIivConfig, fit_clvka_iiv

        iiv = fit_clvka_iiv(params.get("subjects", []),
                            NlmeIivConfig(**params.get("config", {})),
                            laplace=bool(params.get("laplace", False)),
                            allow_experimental_foce=bool(params.get("allow_experimental_foce", False)))
        return _result(task, {"cl": iiv.cl, "v": iiv.v, "ka": iiv.ka,
                              "ofv": iiv.ofv, "converged": iiv.converged,
                              "experimental": False, "notes": iiv.notes})
    if params.get("fit") == "clvka":
        multi_config = NlmeMultiConfig(**params.get("config", {}))
        multi = fit_clvka(params.get("subjects", []), multi_config,
                          laplace=bool(params.get("laplace", False)),
                          allow_experimental_foce=bool(params.get("allow_experimental_foce", False)))
        return _result(task, {"cl": multi.cl, "v": multi.v, "ka": multi.ka,
                              "ofv": multi.ofv, "converged": multi.converged,
                              "experimental": getattr(multi, "experimental", False),
                              "notes": getattr(multi, "notes", [])})
    config = NlmeConfig(**params.get("config", {}))
    fit = fit_cl(params.get("subjects", []), config,
                 laplace=bool(params.get("laplace", False)),
                 allow_experimental_foce=bool(params.get("allow_experimental_foce", False)))
    return _result(task, {"cl": fit.cl, "ofv": fit.ofv, "converged": fit.converged,
                          "experimental": fit.experimental, "notes": fit.notes})


def _pbpk_handler(task: TaskSpec) -> TaskResult:
    from .pbpk import PbpkParams, Tissue, simulate, steady_state_volume

    params = dict(task.params)
    t_end = float(params.pop("t_end", 24.0))          # 求解区间不是模型参数，须先取出
    tissues = tuple(Tissue(**item) for item in params.pop("tissues", ()))
    model = PbpkParams(tissues=tissues, **params)
    result = simulate(model, t_end)
    return _result(task, {"vss": steady_state_volume(model),
                          "final_central": result.amounts[-1][0],
                          "points": len(result.times)})


def _pbbm_handler(task: TaskSpec) -> TaskResult:
    from .pbbm import PbmmParams, simulate

    params = dict(task.params)
    t_end = float(params.pop("t_end", 48.0))
    model = PbmmParams(**params)
    result = simulate(model, t_end)
    return _result(task, {"fraction_absorbed": result.fraction_absorbed(),
                          "central_final": result.central[-1]})


def _qsp_handler(task: TaskSpec) -> TaskResult:
    from .qsp import QspParams, simulate

    params = dict(task.params)
    t_end = float(params.pop("t_end", 200.0))
    model = QspParams(**params)
    result = simulate(model, t_end)
    baseline = model.biomarker_baseline or 1.0
    return _result(task, {"receptor_final": result.receptor[-1],
                          "biomarker_peak_ratio": max(result.biomarker) / baseline,
                          "drug_final": result.drug[-1]})


def _bayes_handler(task: TaskSpec) -> TaskResult:
    from .bayes import LogNormalPrior, OneCompBayes, fit_onepk_bayes

    params = dict(task.params)
    priors = params.pop("priors", {})
    data = OneCompBayes(
        dose=params["dose"], times=tuple(params["times"]), obs=tuple(params["obs"]),
        sigma=params.get("sigma", 0.1),
        cl_prior=LogNormalPrior(**priors.get("cl", {"median": 1.5, "cv": 0.3})),
        v_prior=LogNormalPrior(**priors.get("v", {"median": 10.0, "cv": 0.3})))
    _, summary = fit_onepk_bayes(data, n_iter=params.get("n_iter", 4000),
                                 burn_in=params.get("burn_in", 1000),
                                 seed=task.seed)
    return _result(task, {"CL_median": summary.median["CL"], "CL_ci": [summary.lower["CL"], summary.upper["CL"]],
                          "V_median": summary.median["V"], "V_ci": [summary.lower["V"], summary.upper["V"]],
                          "acceptance": summary.acceptance_rate})


def _optimize_handler(task: TaskSpec) -> TaskResult:
    from .optimize import bfgs, nelder_mead

    params = task.params
    name = params.get("objective", "rosenbrock")
    objectives = {
        "rosenbrock": lambda v: (1 - v[0]) ** 2 + 100 * (v[1] - v[0] ** 2) ** 2,
        "quadratic": lambda v: sum((value - target) ** 2
                                   for value, target in zip(v, params.get("target", [1.0, 2.0]))),
    }
    if name not in objectives:
        raise ContractError(f"未知目标函数：{name}（限 {sorted(objectives)}）")
    algorithm = params.get("algorithm", "bfgs")
    runner = bfgs if algorithm == "bfgs" else nelder_mead
    result = runner(objectives[name], params.get("x0", [0.0, 0.0]))
    return _result(task, {"x": result.x, "f": result.f, "converged": result.converged,
                          "iterations": result.iterations})


def _model_handler(task: TaskSpec) -> TaskResult:
    """房室模型模拟：单方案曲线、多方案并列、Monte Carlo 达标概率。"""
    from .model import regimen_from_params, simulate, spec_from_params
    from .simulation import (compare, monte_carlo, regimens_from_params,
                             target_from_params, window_from_params)

    params = dict(task.params)
    spec = spec_from_params(dict(params.get("model") or {}))
    simulation = params.get("simulation") or {}
    window = window_from_params(params.get("window") or simulation.get("window"))

    # 多方案：一次给出所有方案的指标，并按 AUC 给出相对最优方案的比例
    if params.get("regimens"):
        items = regimens_from_params(params["regimens"])
        rows = compare(spec, items, window)
        for row, (_, regimen) in zip(rows, items):
            curve = simulate(spec, regimen)
            row["curve"] = {"times": curve.times, "central": curve.central}
        if simulation:
            target = target_from_params(dict(simulation.get("target") or {}))
            for row, (_, regimen) in zip(rows, items):
                row["simulation"] = monte_carlo(
                    spec, regimen, subjects=int(simulation.get("subjects", 200)),
                    seed=int(simulation.get("seed", 0)),
                    omega=dict(simulation.get("omega") or {}), target=target,
                    window=window)
        return _result(task, {"regimens": rows,
                              "model": {"compartments": spec.compartments,
                                        "route": spec.route},
                              "window": ({"min": window.minimum, "max": window.maximum}
                                         if window else None)})

    regimen = regimen_from_params(dict(params.get("regimen") or {}))
    result = simulate(spec, regimen)
    payload: dict[str, Any] = {
        "cmax": round(result.cmax, 9), "tmax": round(result.tmax, 9),
        "auc_last": round(result.auc(), 9),
        "final_central": round(result.central[-1], 9) if result.central else 0.0,
        "effect_tmax": (round(result.times[result.effect.index(max(result.effect))], 9)
                        if spec.ke0 > 0 and result.effect else None),
        "points": len(result.times),
        "times": result.times, "central": result.central,
        "effect": result.effect if spec.ke0 > 0 else [],
    }
    if simulation:
        from .simulation import metrics

        payload["metrics"] = metrics(spec, regimen, window)
        payload["simulation"] = monte_carlo(
            spec, regimen, subjects=int(simulation.get("subjects", 200)),
            seed=int(simulation.get("seed", 0)),
            omega=dict(simulation.get("omega") or {}),
            target=target_from_params(dict(simulation.get("target") or {})),
            window=window)
    return _result(task, payload)


def default_registry() -> EngineRegistry:
    """内置引擎注册表：七个数值引擎 + 一个房室模型模拟引擎。"""
    registry = EngineRegistry()
    io = {"input": {"params": "object"}, "output": {"parameters": "object"}}
    registry.register(_manifest("nca", ("NCA",), capability={"methods": ["linear", "log"]},
                                io_contract=io), _nca_handler)
    registry.register(_manifest("nlme", ("NLME",), capability={"estimators": ["FO", "FOCE"]},
                                io_contract=io), _nlme_handler)
    registry.register(_manifest("pbpk", ("PBPK",), capability={"perfusion_limited": True},
                                io_contract=io), _pbpk_handler)
    registry.register(_manifest("pbbm", ("PBBM",), capability={"dissolution": True,
                                                               "first_pass": True},
                                io_contract=io), _pbbm_handler)
    registry.register(_manifest("bayes", ("贝叶斯",), capability={"sampler": "MH"},
                                io_contract=io), _bayes_handler)
    registry.register(_manifest("qsp", ("QSP",), capability={"tmdd": True}, io_contract=io),
                      _qsp_handler)
    registry.register(_manifest("optimize", ("优化",), capability={"algorithms": ["bfgs", "nelder-mead"]},
                                io_contract=io), _optimize_handler)
    registry.register(_manifest(
        "model", ("模型模拟",),
        capability={"compartments": [1, 2], "routes": ["iv_bolus", "iv_infusion", "oral"],
                    "effect_compartment": True},
        io_contract={"input": {"model": "object", "regimen": "object"},
                     "output": {"central": "array"}}), _model_handler)
    return registry
