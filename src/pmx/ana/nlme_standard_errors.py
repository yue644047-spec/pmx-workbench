# -*- coding: utf-8 -*-
"""NLME 参数的标准误（W3 第一件）：从 OFV 的局部曲率推渐近标准误。

为什么要有：`fit_clvka` 只给点估计。报告里「CL = 3.08 L/h」这种写法在评审时
一定会被问「±多少」，bootstrap 区间能回答一部分，但它贵（每次重抽样重拟合一遍），
而且分位数区间和标准误是两回事。标准误来自**观测信息阵**，是最便宜的那份不确定性。

口径：

- OFV = −2·logL，观测信息阵 ≈ ½·H（H 为 OFV 对参数的二阶导）。
  因此参数协方差 Cov ≈ 2·H⁻¹。
- 参数在**对数尺度**上求导（与优化器一致）：u = log θ，SE(θ) ≈ θ·SE(u)。
- 二阶导用中心差分；步长默认 0.05（对数尺度，约 5% 相对扰动）。
- H 不正定（样本少、模型不可辨识、内层噪声大）时**不给标准误**，只给原因，
  不拿绝对值或伪逆凑一个看起来像样的数。

边界（必须一起读）：

1. 渐近近似：小样本（受试者 < 10）时标准误偏小，不能当成覆盖率的保证。
2. 只反映拟合点附近的曲率；Nelder-Mead 若停在局部极小，标准误只描述那个点。
3. 参数固定（`estimate_v=False` 等）时不产生对应标准误。
4. 残差与个体间变异（sigma / omega）当作已知量处理，不含它们的不确定性；
   这与当前内核的定位一致（只估群体参数）。
5. 单个内层不收敛就整体报错，不拿罚函数值求导。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence

from .nlme import (InnerNotConverged, KERNEL_ACTIVE, KERNEL_NOTE, KernelUnavailable,
                   NlmeMultiConfig, NlmeMultiFit, _build_ofv, _free_params,
                   _prepare_subjects, fit_clvka)


@dataclass(frozen=True)
class SeConfig:
    """求二阶导的步长设置。step 是对数尺度上的绝对扰动。"""

    step: float = 0.05
    min_step: float = 0.005
    max_step: float = 0.25

    def validate(self) -> None:
        if not self.min_step <= self.step <= self.max_step:
            raise ValueError(f"差分步长必须在 {self.min_step}–{self.max_step} 之间")


@dataclass
class StandardErrorResult:
    estimates: dict[str, float]
    se: dict[str, float | None]
    rse: dict[str, float | None]              # 相对标准误，百分比
    covariance: dict[str, dict[str, float]] = field(default_factory=dict)
    correlation: dict[str, dict[str, float]] = field(default_factory=dict)
    hessian: list[list[float]] = field(default_factory=list)
    step: float = 0.05
    subjects: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        """至少有一个参数拿到了标准误。"""
        return any(value is not None for value in self.se.values())


def _cholesky(matrix: list[list[float]]) -> list[list[float]]:
    n = len(matrix)
    lower = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            total = matrix[i][j] - sum(lower[i][k] * lower[j][k] for k in range(j))
            if i == j:
                if total <= 0.0:
                    raise ValueError("二阶导矩阵不正定")
                lower[i][j] = math.sqrt(total)
            else:
                lower[i][j] = total / lower[j][j]
    return lower


def _inverse_spd(matrix: list[list[float]]) -> list[list[float]]:
    """对称正定矩阵求逆：Cholesky 分解后逐列解 L·Lᵀ·x = e。"""
    lower = _cholesky(matrix)
    n = len(matrix)
    inverse = [[0.0] * n for _ in range(n)]
    for column in range(n):
        forward = [0.0] * n
        for i in range(n):
            target = 1.0 if i == column else 0.0
            forward[i] = (target - sum(lower[i][k] * forward[k] for k in range(i))) / lower[i][i]
        solution = [0.0] * n
        for i in range(n - 1, -1, -1):
            solution[i] = (forward[i] - sum(lower[k][i] * solution[k]
                                           for k in range(i + 1, n))) / lower[i][i]
        for i in range(n):
            inverse[i][column] = solution[i]
    return inverse


def _hessian(f, center: Sequence[float], step: float) -> list[list[float]]:
    """中心差分的二阶导矩阵。对角 3 点、非对角 4 点，均为 O(h²) 精度。"""
    n = len(center)
    f0 = f(center)
    hessian = [[0.0] * n for _ in range(n)]
    for i in range(n):
        plus = list(center)
        minus = list(center)
        plus[i] += step
        minus[i] -= step
        hessian[i][i] = (f(plus) - 2.0 * f0 + f(minus)) / (step * step)
    for i in range(n):
        for j in range(i + 1, n):
            upper_upper = list(center)
            upper_upper[i] += step
            upper_upper[j] += step
            upper_lower = list(center)
            upper_lower[i] += step
            upper_lower[j] -= step
            lower_upper = list(center)
            lower_upper[i] -= step
            lower_upper[j] += step
            lower_lower = list(center)
            lower_lower[i] -= step
            lower_lower[j] -= step
            value = (f(upper_upper) - f(upper_lower) - f(lower_upper)
                     + f(lower_lower)) / (4.0 * step * step)
            hessian[i][j] = hessian[j][i] = value
    return hessian


def standard_errors(subjects: Sequence[dict[str, Any]], config: NlmeMultiConfig, *,
                    fit: NlmeMultiFit | None = None, laplace: bool = False,
                    allow_experimental_foce: bool = False,
                    settings: SeConfig | None = None) -> StandardErrorResult:
    """给出拟合参数的渐近标准误与相对标准误。

    参数与 `fit_clvka` 完全一致：不重新拟合时把已有结果用 `fit=` 传进来，
    避免同一份数据算两遍。
    """
    if not KERNEL_ACTIVE:
        raise KernelUnavailable(KERNEL_NOTE)
    config.validate()
    if laplace and not allow_experimental_foce:
        raise PermissionError(
            "FOCE（Laplace）口径尚未与外部参考实现对照，默认拒绝执行。"
            "如确需实验，请显式传 allow_experimental_foce=True。")
    if not subjects:
        raise ValueError("没有受试者数据")
    options = settings or SeConfig()
    options.validate()

    prepared = _prepare_subjects(subjects, config.dose, config.route)
    base_fit = fit or fit_clvka(subjects, config, laplace=laplace,
                                allow_experimental_foce=allow_experimental_foce)
    free, _ = _free_params(config)
    estimates = {"CL": base_fit.cl, "V": base_fit.v, "Ka": base_fit.ka}
    notes = ["标准误来自 OFV 对数尺度的二阶中心差分（观测信息阵），是渐近近似"]

    center = [math.log(estimates[name]) for name in free]
    ofv = _build_ofv(prepared, config, free, laplace=laplace, on_failure="raise")
    try:
        hessian = _hessian(ofv, center, options.step)
    except InnerNotConverged as exc:
        raise ValueError(f"无法计算标准误：{exc}") from exc

    se: dict[str, float | None] = {name: None for name in free}
    rse: dict[str, float | None] = {name: None for name in free}
    covariance: dict[str, dict[str, float]] = {}
    correlation: dict[str, dict[str, float]] = {}

    try:
        inverse = _inverse_spd(hessian)
        covariance_log = [[2.0 * value for value in row] for row in inverse]
        if any(covariance_log[i][i] <= 0.0 for i in range(len(free))):
            raise ValueError("协方差对角线非正")
    except ValueError as exc:
        notes.append(f"未给出标准误：{exc}（常见于样本量小或参数不可辨识）")
        return StandardErrorResult(estimates=estimates, se=se, rse=rse, hessian=hessian,
                                   step=options.step, subjects=len(prepared), notes=notes)

    for index, name in enumerate(free):
        variance = covariance_log[index][index]
        standard = estimates[name] * math.sqrt(variance)   # 对数尺度 → 原尺度（delta 法）
        se[name] = standard
        rse[name] = 100.0 * standard / estimates[name] if estimates[name] else None
        covariance[name] = {other: covariance_log[index][j]
                            for j, other in enumerate(free)}

    for index, name in enumerate(free):
        correlation[name] = {}
        for j, other in enumerate(free):
            denominator = math.sqrt(covariance_log[index][index]
                                    * covariance_log[j][j])
            correlation[name][other] = (covariance_log[index][j] / denominator
                                        if denominator else None)

    if len(prepared) < 10:
        notes.append(f"受试者只有 {len(prepared)} 个：渐近标准误偏小，别当成覆盖率保证")
    if len(free) > 1:
        high = max((abs(correlation[a][b]) for a in free for b in free if a != b),
                   default=0.0)
        if high > 0.95:
            notes.append(f"参数间最高相关 {high:.2f}：强相关时单个标准误要谨慎解读")
    return StandardErrorResult(estimates=estimates, se=se, rse=rse,
                               covariance=covariance, correlation=correlation,
                               hessian=hessian, step=options.step,
                               subjects=len(prepared), notes=notes)
