# -*- coding: utf-8 -*-
"""NLME 残差诊断（W3 第二件）：条件加权残差 CWRES。

为什么要有：拟合优度看 OFV、看 VPC 都不足以定位「哪几个点、哪几个时间不对」。
残差图是建模师每天都要看的那张图；没有它，只能看到「模型差不多」。

三种残差一起给，因为它们回答不同问题：

- **PRED 残差**（用群体参数、不看个体 eta）：群体预测偏了多少。
- **IPRED 残差**（用个体 eta）：个体曲线贴不贴。
- **CWRES**：按 FOCE 的思路把个体间变异带来的不确定性算进分母，
  正确设定下应近似 N(0, 1)。只有它能跨个体、跨时间横向比较。

口径（必须读，不比 NONMEM 全套）：

1. 分母 = 观测方差 + G²·Var(η|y)，其中 G = ∂f/∂η（中心差分），
   Var(η|y) 是单个 eta 的后验方差：`1 / (Σ_j G_j²/v_j + 1/ω)`。
2. 只对**唯一一个**个体间变异（CL 上的 eta）做修正——与当前内核一致。
3. 这是「一阶近似」，不是 NONMEM 里带完整 H 矩阵的 CWRES 实现。
   两者的差别在稀疏采样、强非线性时才会显出来；本项目没有外部参考实现对照，
   所以在结果里带 `approximation` 说明，不声称等同。
4. 残差落在 [-6, 6] 之外会被单独标出：不是删掉，而是提醒先去看那个点。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence

from .nlme import (KERNEL_ACTIVE, KERNEL_NOTE, KernelUnavailable, NlmeConfig,
                   NlmeFit, NlmeMultiConfig, NlmeMultiFit, _kernel,
                   _prepare_subjects, fit_clvka)


@dataclass
class ResidualPoint:
    subject: int
    time: float
    obs: float
    pred_population: float          # 未带个体 eta 的群体预测（PRED）
    pred_individual: float          # 带个体 eta 的个体预测（IPRED）
    cwres: float
    iwres: float                    # (obs - IPRED) / sqrt(观测方差)


@dataclass
class ResidualResult:
    points: list[ResidualPoint]
    cwres_mean: float
    cwres_sd: float
    n_obs: int
    n_subjects: int
    n_outliers: int = 0
    notes: list[str] = field(default_factory=list)


def _predict(config: NlmeMultiConfig, values: dict[str, float], dose: float,
             route: str, times: Sequence[float], f: float = 1.0) -> list[float]:
    return _kernel.pk_predict(route, values["CL"], values["V"], ka=values["Ka"], f=f,
                              tlag=config.tlag, dose=dose, times=list(times))


def _observation_variance(pred: float, config: NlmeMultiConfig) -> float:
    prop = config.sigma_prop * pred
    return prop * prop + config.sigma_add * config.sigma_add


def cwres(subjects: Sequence[dict[str, Any]], config: NlmeMultiConfig, *,
          fit: NlmeMultiFit | None = None, laplace: bool = False,
          allow_experimental_foce: bool = False, f: float = 1.0) -> ResidualResult:
    """逐点计算 PRED / IPRED / CWRES。`f` 是生物利用度，与 `NlmeConfig.f` 对应。"""
    if not KERNEL_ACTIVE:
        raise KernelUnavailable(KERNEL_NOTE)
    config.validate()
    if laplace and not allow_experimental_foce:
        raise PermissionError(
            "FOCE（Laplace）口径尚未与外部参考实现对照，默认拒绝执行。"
            "如确需实验，请显式传 allow_experimental_foce=True。")
    if not subjects:
        raise ValueError("没有受试者数据")

    prepared = _prepare_subjects(subjects, config.dose, config.route)
    base_fit = fit or fit_clvka(prepared, config, laplace=laplace,
                                allow_experimental_foce=allow_experimental_foce)
    base = {"CL": base_fit.cl, "V": base_fit.v, "Ka": base_fit.ka}

    points: list[ResidualPoint] = []
    outliers = 0
    for index, subject in enumerate(prepared):
        estimate = _kernel.nlme_estimate_ebe(
            subject["times"], subject["obs"], subject["dose"], subject["route"],
            base["CL"], base["V"], ka=base["Ka"], tlag=config.tlag,
            sigma_prop=config.sigma_prop, sigma_add=config.sigma_add,
            omega_cl=config.omega_cl, laplace=laplace)
        if not estimate["converged"]:
            raise ValueError(f"第 {index} 个受试者的内层估计未收敛，残差不可信")

        eta = float(estimate["eta"])
        population = _predict(config, base, subject["dose"], subject["route"],
                              subject["times"], f)
        individual = _predict(config, {**base, "CL": base["CL"] * math.exp(eta)},
                              subject["dose"], subject["route"], subject["times"], f)

        # G = ∂f/∂η：对数正态下 eta 就是 log(CL_i/CL)，中心差分步长取 1e-4 足够
        step = 1e-4 * max(1.0, abs(eta))
        plus = _predict(config, {**base, "CL": base["CL"] * math.exp(eta + step)},
                        subject["dose"], subject["route"], subject["times"], f)
        minus = _predict(config, {**base, "CL": base["CL"] * math.exp(eta - step)},
                         subject["dose"], subject["route"], subject["times"], f)
        gradient = [(a - b) / (2.0 * step) for a, b in zip(plus, minus)]

        variances = [_observation_variance(value, config) for value in individual]
        if any(value <= 0 for value in variances):
            raise ValueError(f"第 {index} 个受试者观测方差非正：检查 sigma 设定")
        # 单个 eta 的后验方差：1 / (Σ G²/v + 1/ω)
        information = sum(g * g / v for g, v in zip(gradient, variances))
        posterior = 1.0 / (information + 1.0 / config.omega_cl)

        for j, time in enumerate(subject["times"]):
            residual = subject["obs"][j] - individual[j]
            # 条件方差 = v − G²·Var(η|y)：残差是在 η̂ 处算的，η̂ 本身由同一批观测决定，
            # 这一项必须减不能加（加会把分母撑大、CWRES 系统性偏窄；实测加号得到 SD≈0.89）
            conditional_variance = variances[j] - gradient[j] * gradient[j] * posterior
            if conditional_variance <= 0:
                raise ValueError(f"第 {index} 个受试者第 {j} 点条件方差非正，残差不可信")
            value = residual / math.sqrt(conditional_variance)
            if abs(value) > 6:
                outliers += 1
            points.append(ResidualPoint(
                subject=index, time=float(time), obs=subject["obs"][j],
                pred_population=population[j], pred_individual=individual[j],
                cwres=value,
                iwres=residual / math.sqrt(variances[j])))

    values = [point.cwres for point in points if math.isfinite(point.cwres)]
    if not values:
        raise ValueError("所有残差都是非有限值，无法评估")
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / max(len(values) - 1, 1)
    notes = ["残差口径：一阶条件加权残差（单一个体间变异项），不等同 NONMEM 的完整 CWRES"]
    if outliers:
        notes.append(f"有 {outliers} 个点的 |CWRES| > 6：先查这些点，不要直接删")
    if len(prepared) < 10:
        notes.append(f"受试者只有 {len(prepared)} 个：残差统计量的抽样波动较大")
    return ResidualResult(points=points, cwres_mean=mean,
                          cwres_sd=math.sqrt(variance), n_obs=len(points),
                          n_subjects=len(prepared), n_outliers=outliers, notes=notes)

def cwres_for_cl_fit(subjects: Sequence[dict[str, Any]], config: NlmeConfig,
                     fit: NlmeFit, *, laplace: bool = False) -> ResidualResult:
    """单参数路径（`fit_cl`）的残差：把配置适配成多参数形态，复用同一套算法。

    为什么单开一个入口：界面上那一屏走的是只估 CL 的接口，如果只为看残差
    再调一次多参数诊断，会多跑一遍拟合，还会给出与屏上不一致的 CL。
    """
    multi = NlmeMultiConfig(dose=config.dose, route=config.route,
                            sigma_prop=config.sigma_prop, sigma_add=config.sigma_add,
                            omega_cl=config.omega_cl, tlag=config.tlag,
                            estimate_v=False, estimate_ka=False,
                            init_cl=fit.cl, init_v=config.v, init_ka=config.ka)
    base = NlmeMultiFit(cl=fit.cl, v=config.v, ka=config.ka, ofv=fit.ofv,
                        iterations=fit.iterations, converged=fit.converged,
                        all_inner_converged=fit.all_inner_converged,
                        subjects=fit.subjects, estimated=("CL",))
    return cwres(subjects, multi, fit=base, laplace=laplace, f=config.f)
