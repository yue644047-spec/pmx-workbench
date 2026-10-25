# -*- coding: utf-8 -*-
"""NLME 的 NPDE（W3 第五件）：用模拟分布给每个观测点打分。

CWRES 走的是线性化近似；NPDE 不问近似，直接问：「按当前模型，这个观测值在
模拟出来的分布里排第几？」——所以它对非线性、稀疏采样更稳，代价是要模拟。

算法（Comets 等 2008 的做法，含个体内去相关）：

1. 对每个受试者，按模型抽 K 组个体参数 η ~ N(0, ω)，生成 K 条模拟浓度曲线；
2. 每个观测点算预测分布误差 `pd = (排名 + U)/(K+1)`，U ~ U(0,1) 用于打散并列；
3. `z = Φ⁻¹(pd)` 转成正态分数；
4. **个体内去相关**：用模拟得到的 K 组 z 向量估协方差、Cholesky 分解后左乘逆矩阵，
   再按模拟标准差归一——不做这步，同一人的多个点强相关，均值/方差的检验会失真；
5. 结果应近似 N(0, 1)；同时给出均值、方差、落在 ±1.96 外的比例与个体内相关性。

边界：

1. 只模拟浓度（结构模型 + 残差），**不含**参数不确定性（不重估参数）；
2. K 默认 200：低于 100 时 pd 的颗粒度太粗，尾部会失真；
3. 残余误差按当前模型的正态近似生成（与内核 _observation_variance 一致）；
4. 没有做「参数先验抽样」的完整 Bayesian 版本，也不等同 NONMEM/R 里某些 NPDE 实现。
"""

from __future__ import annotations

import math
import random
import statistics
from dataclasses import dataclass, field
from statistics import NormalDist
from typing import Any, Sequence

from .nlme import (KERNEL_ACTIVE, KERNEL_NOTE, KernelUnavailable, NlmeMultiConfig,
                   NlmeMultiFit, _kernel, _prepare_subjects, fit_clvka)

_NORMAL = NormalDist()


@dataclass
class NpdePoint:
    subject: int
    time: float
    obs: float
    pred: float              # 个体预测（η̂）
    pd: float                # 预测分布误差（0–1）
    npde: float              # 去相关并标准化后的正态分数


@dataclass
class NpdeResult:
    points: list[NpdePoint]
    mean: float
    variance: float
    n_obs: int
    n_subjects: int
    n_sim: int
    outliers: int = 0                      # |npde| > 1.96 的个数
    within_subject_correlation: float = 0.0
    notes: list[str] = field(default_factory=list)


def _observation_variance(pred: float, config: NlmeMultiConfig) -> float:
    prop = config.sigma_prop * pred
    return prop * prop + config.sigma_add * config.sigma_add


def _decorrelate(covariance: list[list[float]]) -> list[list[float]] | None:
    """返回 T = L⁻¹（对协方差做 Cholesky）；不正定返回 None。

    用法是 `x = T · z`：Cov(x) = L⁻¹ Σ L⁻ᵀ = I，个体内的点因此互不相关。
    """
    n = len(covariance)
    lower = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            total = covariance[i][j] - sum(lower[i][k] * lower[j][k] for k in range(j))
            if i == j:
                if total <= 1e-12:
                    return None
                lower[i][j] = math.sqrt(total)
            else:
                lower[i][j] = total / lower[j][j]
    inverse = [[0.0] * n for _ in range(n)]
    for column in range(n):
        target = [1.0 if i == column else 0.0 for i in range(n)]
        solution = [0.0] * n
        for i in range(n):
            solution[i] = (target[i] - sum(lower[i][k] * solution[k]
                                           for k in range(i))) / lower[i][i]
        for i in range(n):
            inverse[i][column] = solution[i]
    return inverse


def npde(subjects: Sequence[dict[str, Any]], config: NlmeMultiConfig, *,
         fit: NlmeMultiFit | None = None, n_sim: int = 200, seed: int = 20261025,
         laplace: bool = False, allow_experimental_foce: bool = False) -> NpdeResult:
    """逐点计算 NPDE。K 越大尾部越准，也越慢。"""
    if not KERNEL_ACTIVE:
        raise KernelUnavailable(KERNEL_NOTE)
    config.validate()
    if laplace and not allow_experimental_foce:
        raise PermissionError(
            "FOCE（Laplace）口径尚未与外部参考实现对照，默认拒绝执行。"
            "如确需实验，请显式传 allow_experimental_foce=True。")
    if not subjects:
        raise ValueError("没有受试者数据")
    if n_sim < 50:
        raise ValueError("模拟次数太少（至少 50，建议 200）")

    prepared = _prepare_subjects(subjects, config.dose, config.route)
    base_fit = fit or fit_clvka(prepared, config, laplace=laplace,
                                allow_experimental_foce=allow_experimental_foce)
    base = {"CL": base_fit.cl, "V": base_fit.v, "Ka": base_fit.ka}
    rng = random.Random(seed)
    omega_sd = math.sqrt(config.omega_cl)

    points: list[NpdePoint] = []
    correlations: list[float] = []
    fallback = 0
    for index, subject in enumerate(prepared):
        estimate = _kernel.nlme_estimate_ebe(
            subject["times"], subject["obs"], subject["dose"], subject["route"],
            base["CL"], base["V"], ka=base["Ka"], tlag=config.tlag,
            sigma_prop=config.sigma_prop, sigma_add=config.sigma_add,
            omega_cl=config.omega_cl, laplace=laplace)
        if not estimate["converged"]:
            raise ValueError(f"第 {index} 个受试者的内层估计未收敛，NPDE 不可信")
        eta_hat = float(estimate["eta"])
        observed = _kernel.pk_predict(subject["route"],
                                      base["CL"] * math.exp(eta_hat), base["V"],
                                      ka=base["Ka"], tlag=config.tlag,
                                      dose=subject["dose"], times=list(subject["times"]))

        # K 组模拟曲线（含个体间变异与残差）
        simulated: list[list[float]] = []
        for _ in range(n_sim):
            eta = rng.gauss(0.0, omega_sd)
            curve = _kernel.pk_predict(subject["route"],
                                       base["CL"] * math.exp(eta), base["V"],
                                       ka=base["Ka"], tlag=config.tlag,
                                       dose=subject["dose"], times=list(subject["times"]))
            row = []
            for value in curve:
                sd = math.sqrt(_observation_variance(value, config))
                row.append(value + rng.gauss(0.0, sd))
            simulated.append(row)

        times = list(subject["times"])
        observations = subject["obs"]
        columns = [[simulated[k][j] for k in range(n_sim)] for j in range(len(times))]
        sorted_columns = [sorted(column) for column in columns]

        z_rows: list[list[float]] = []
        for k in range(n_sim):
            row = []
            for j in range(len(times)):
                rank = _rank(sorted_columns[j], simulated[k][j])
                pd = (rank + rng.random()) / (n_sim + 1.0)
                row.append(_NORMAL.inv_cdf(pd))
            z_rows.append(row)

        z_observed = []
        pd_observed = []
        for j in range(len(times)):
            rank = _rank(sorted_columns[j], observations[j])
            pd = (rank + rng.random()) / (n_sim + 1.0)
            pd_observed.append(pd)
            z_observed.append(_NORMAL.inv_cdf(pd))

        if len(times) > 1:
            covariance = _covariance(z_rows)
            transform = _decorrelate(covariance)
            if transform is None:
                fallback += 1
                transform = [[1.0 if i == j else 0.0 for j in range(len(times))]
                             for i in range(len(times))]
            transformed_sim = [[sum(transform[i][j] * row[j] for j in range(len(times)))
                                for i in range(len(times))] for row in z_rows]
            transformed_obs = [sum(transform[i][j] * z_observed[j] for j in range(len(times)))
                               for i in range(len(times))]
            sd = [statistics.pstdev([row[i] for row in transformed_sim]) or 1.0
                  for i in range(len(times))]
            final = [transformed_obs[i] / sd[i] for i in range(len(times))]
            standardized = [[row[i] / sd[i] for i in range(len(times))]
                            for row in transformed_sim]
            correlations.append(_mean_offdiagonal_correlation(standardized))
        else:
            sd = statistics.pstdev([row[0] for row in z_rows]) or 1.0
            final = [z_observed[0] / sd]

        for j, time in enumerate(times):
            points.append(NpdePoint(subject=index, time=float(time), obs=observations[j],
                                    pred=observed[j], pd=pd_observed[j], npde=final[j]))

    values = [point.npde for point in points if math.isfinite(point.npde)]
    if not values:
        raise ValueError("所有 NPDE 都是非有限值")
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / max(len(values) - 1, 1)
    outliers = sum(1 for value in values if abs(value) > 1.96)
    notes = [f"模拟 {n_sim} 次/人，种子固定；只模拟浓度，不重估参数"]
    if fallback:
        notes.append(f"有 {fallback} 个受试者的协方差矩阵不正定，去相关退回原尺度")
    if n_sim < 100:
        notes.append("模拟次数偏少：尾部概率的颗粒度较粗")
    return NpdeResult(points=points, mean=mean, variance=variance,
                      n_obs=len(points), n_subjects=len(prepared), n_sim=n_sim,
                      outliers=outliers,
                      within_subject_correlation=(statistics.mean(correlations)
                                                  if correlations else 0.0),
                      notes=notes)


def _rank(sorted_values: Sequence[float], value: float) -> int:
    """在已排序列表里找 value 的位置（二分，返回 0..K）。"""
    low, high = 0, len(sorted_values)
    while low < high:
        middle = (low + high) // 2
        if sorted_values[middle] < value:
            low = middle + 1
        else:
            high = middle
    return low


def _covariance(rows: Sequence[Sequence[float]]) -> list[list[float]]:
    n = len(rows[0])
    means = [sum(row[j] for row in rows) / len(rows) for j in range(n)]
    matrix = [[0.0] * n for _ in range(n)]
    for row in rows:
        centered = [row[j] - means[j] for j in range(n)]
        for i in range(n):
            for j in range(i, n):
                matrix[i][j] += centered[i] * centered[j]
    count = max(len(rows) - 1, 1)
    for i in range(n):
        for j in range(i, n):
            matrix[i][j] /= count
            matrix[j][i] = matrix[i][j]
    return matrix


def _mean_offdiagonal_correlation(rows: Sequence[Sequence[float]]) -> float:
    n = len(rows[0])
    if n < 2 or len(rows) < 3:
        return 0.0
    covariance = _covariance(rows)
    sd = [math.sqrt(max(covariance[i][i], 1e-12)) for i in range(n)]
    values = [covariance[i][j] / (sd[i] * sd[j])
              for i in range(n) for j in range(i + 1, n)]
    return sum(values) / len(values)
