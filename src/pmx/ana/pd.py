# -*- coding: utf-8 -*-
"""PK-PD 直接效应模型拟合（W4 第二件）。

为什么单独做：前面的 PK 侧已经有了（房室模型、NCA、NLME），但「浓度 → 效应」这一段
一直只能模拟、不能从数据反推参数。这份文件补的是最常用的两条曲线：

- 激动型：`E = E0 + Emax·C^n / (EC50^n + C^n)`
- 抑制型：`E = E0 − Imax·C^n / (IC50^n + C^n)`

做法：先用网格找初值，再在该初值上跑 Nelder-Mead；n（Hill 系数）可选固定或同估。
**不做个体间变异**——这一步是「每个个体/每条曲线一组参数」，群体 PD 属于下一层。

边界：

1. 浓度是**实测值**，不做 PK 模型预测浓度的联动（那是 PK/PD 联合模型，另一件事）。
2. 参数可辨识性靠数据：只有低浓度点估不出 EC50，结果里会给出提示而不是硬报一个数。
3. 目标函数是最小二乘，不是似然；没有置信区间（后续可补 bootstrap）。
4. 效应数据允许负值（如血压下降），但浓度必须 ≥ 0。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Sequence


@dataclass
class PdConfig:
    model: str = "emax"        # "emax"（激动）| "inhibitory"（抑制）
    hill: bool = True          # 是否估 Hill 系数 n
    max_iter: int = 400

    def validate(self) -> None:
        if self.model not in ("emax", "inhibitory"):
            raise ValueError("model 只能是 emax 或 inhibitory")
        if self.max_iter < 10:
            raise ValueError("max_iter 太小")


@dataclass
class PdFit:
    e0: float
    emax: float                  # 抑制型下为 Imax（正数，表示降幅）
    ec50: float                  # 抑制型下为 IC50
    hill: float
    r2: float
    rmse: float
    n: int
    model: str
    converged: bool
    notes: list[str] = field(default_factory=list)

    def predict(self, concentration: float) -> float:
        return _predict(concentration, self.e0, self.emax, self.ec50, self.hill, self.model)


def _predict(c: float, e0: float, emax: float, ec50: float, hill: float, model: str) -> float:
    if c <= 0:
        return e0
    if ec50 <= 0:
        return e0
    power = c ** hill
    ratio = power / (ec50 ** hill + power)
    if model == "inhibitory":
        return e0 - emax * ratio
    return e0 + emax * ratio


def _sse(observations: Sequence[float], concentrations: Sequence[float],
         params: tuple[float, float, float, float], model: str) -> float:
    e0, emax, ec50, hill = params
    if ec50 <= 0 or hill <= 0:
        return float("inf")
    total = 0.0
    for c, y in zip(concentrations, observations):
        predicted = _predict(c, e0, emax, ec50, hill, model)
        total += (y - predicted) ** 2
    return total


def _nelder_mead(objective, start: list[float], *, step: float = 0.5,
                 max_iter: int = 400, tol: float = 1e-10) -> tuple[list[float], float, bool]:
    """标准 Nelder-Mead。返回 (最优解, 目标值, 是否收敛)。"""
    n = len(start)
    simplex = [list(start)]
    for index in range(n):
        point = list(start)
        point[index] += step if point[index] == 0 else step * abs(point[index])
        simplex.append(point)
    values = [objective(point) for point in simplex]
    for _ in range(max_iter):
        order = sorted(range(n + 1), key=lambda i: values[i])
        simplex = [simplex[i] for i in order]
        values = [values[i] for i in order]
        if abs(values[-1] - values[0]) <= tol * (abs(values[0]) + tol):
            return simplex[0], values[0], True
        centroid = [sum(simplex[i][d] for i in range(n)) / n for d in range(n)]
        worst = simplex[-1]
        reflected = [centroid[d] + (centroid[d] - worst[d]) for d in range(n)]
        f_reflected = objective(reflected)
        if f_reflected < values[0]:
            expanded = [centroid[d] + 2 * (centroid[d] - worst[d]) for d in range(n)]
            f_expanded = objective(expanded)
            if f_expanded < f_reflected:
                simplex[-1], values[-1] = expanded, f_expanded
            else:
                simplex[-1], values[-1] = reflected, f_reflected
        elif f_reflected < values[-2]:
            simplex[-1], values[-1] = reflected, f_reflected
        else:
            contracted = [centroid[d] + 0.5 * (worst[d] - centroid[d]) for d in range(n)]
            f_contracted = objective(contracted)
            if f_contracted < values[-1]:
                simplex[-1], values[-1] = contracted, f_contracted
            else:
                best = simplex[0]
                for i in range(1, n + 1):
                    simplex[i] = [best[d] + 0.5 * (simplex[i][d] - best[d]) for d in range(n)]
                    values[i] = objective(simplex[i])
    order = sorted(range(n + 1), key=lambda i: values[i])
    return simplex[order[0]], values[order[0]], False


def fit_pd(concentrations: Sequence[float], effects: Sequence[float], *,
           config: PdConfig | None = None) -> PdFit:
    """单条曲线拟合。浓度与效应等长。"""
    settings = config or PdConfig()
    settings.validate()
    if len(concentrations) != len(effects):
        raise ValueError("浓度与效应长度不一致")
    if len(concentrations) < 4:
        raise ValueError("至少需要 4 个点才能估 3–4 个参数")
    c_values = [float(c) for c in concentrations]
    y_values = [float(y) for y in effects]
    if any(c < 0 for c in c_values):
        raise ValueError("浓度不能为负")
    if all(c == 0 for c in c_values):
        raise ValueError("浓度全为 0，无法估剂量-效应关系")

    # 初值：E0 取最低浓度处的效应，Emax 取极差，EC50 取浓度中位数
    baseline = y_values[c_values.index(min(c_values))]
    span = max(y_values) - min(y_values)
    sign = 1.0 if y_values[-1] >= baseline else -1.0
    if settings.model == "inhibitory":
        sign = -1.0
    positive = sorted(c for c in c_values if c > 0)
    ec50_guess = positive[len(positive) // 2] if positive else 1.0
    start = [baseline, max(span, 1e-3), ec50_guess, 1.0]

    def objective(params: list[float]) -> float:
        e0, emax, ec50, hill = params
        if ec50 <= 0 or hill <= 0:
            return float("inf")
        signed = emax if sign > 0 else emax
        return _sse(y_values, c_values, (e0, signed, ec50, hill), settings.model)

    best, best_value, converged = _nelder_mead(objective, start, max_iter=settings.max_iter)
    e0, emax, ec50, hill = best
    if not settings.hill:
        # 固定 Hill=1 再跑一次，参数更少、更稳
        def fixed_objective(params: list[float]) -> float:
            return _sse(y_values, c_values, (params[0], params[1], params[2], 1.0), settings.model)
        best, best_value, converged = _nelder_mead(fixed_objective,
                                                   [e0, emax, ec50], max_iter=settings.max_iter)
        e0, emax, ec50 = best
        hill = 1.0

    if settings.model == "inhibitory":
        emax = abs(emax)
    mean_y = sum(y_values) / len(y_values)
    total = sum((y - mean_y) ** 2 for y in y_values)
    r2 = 1.0 - best_value / total if total > 0 else 1.0
    rmse = math.sqrt(best_value / len(y_values))
    notes: list[str] = []
    if not converged:
        notes.append("Nelder-Mead 到达迭代上限仍未收敛：参数仅供参考")
    if max(c_values) < 2 * ec50:
        notes.append("最高浓度不到 2×EC50：EC50 可能估不准（曲线没到平台）")
    if min(c_values) > 0.5 * ec50:
        notes.append("最低浓度已接近 EC50：E0 可能估不准（缺低浓度点）")
    if r2 < 0.8:
        notes.append("拟合优度偏低（R² < 0.8）：先确认是不是别的效应模型")
    return PdFit(e0=e0, emax=emax, ec50=ec50, hill=hill, r2=r2, rmse=rmse,
                 n=len(y_values), model=settings.model, converged=converged, notes=notes)
