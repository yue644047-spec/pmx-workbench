# -*- coding: utf-8 -*-
"""优化算法库基础版：BFGS（带数值梯度）、Nelder–Mead、模拟退火。

为什么是这三个：NLME/PBPK 的拟合内层需要"无导数也能跑"的稳健器（simplex），
外层需要快速局部收敛（BFGS）；退火用于多峰的初值探索。这三个覆盖了引擎侧的实际需求。

范围：只做**无约束与箱约束**（box bounds，越界即裁剪），不做线性/非线性约束规划。
验收用有已知答案的题目：Rosenbrock（经典弯曲峡谷）、病态二次型、边界最优。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Callable, Sequence

Objective = Callable[[Sequence[float]], float]
Gradient = Callable[[Sequence[float]], list[float]]


@dataclass
class OptResult:
    x: list[float]
    f: float
    iterations: int
    converged: bool
    message: str = ""
    gradient_norm: float = math.nan

    def __str__(self) -> str:      # pragma: no cover - 调试便利
        return (f"OptResult(f={self.f:.6g}, x={[round(v, 6) for v in self.x]}, "
                f"iter={self.iterations}, converged={self.converged}, {self.message})")


def numerical_gradient(f: Objective, x: Sequence[float], step: float = 1e-6) -> list[float]:
    """中心差分。步长按坐标尺度缩放，避免大参数下差分被浮点噪声淹没。"""
    grad = []
    for index in range(len(x)):
        h = step * max(1.0, abs(x[index]))
        plus = list(x)
        minus = list(x)
        plus[index] += h
        minus[index] -= h
        grad.append((f(plus) - f(minus)) / (2.0 * h))
    return grad


def _clip(x: list[float], bounds: Sequence[tuple[float, float]] | None) -> list[float]:
    if not bounds:
        return x
    return [min(max(value, low), high) for value, (low, high) in zip(x, bounds)]


def bfgs(f: Objective, x0: Sequence[float], *, grad: Gradient | None = None,
         max_iter: int = 500, tol: float = 1e-8,
         bounds: Sequence[tuple[float, float]] | None = None) -> OptResult:
    """BFGS 拟牛顿法（BFGS 逆 Hessian 用单位阵初始化）。"""
    n = len(x0)
    if n == 0:
        raise ValueError("参数维数必须为正")
    if bounds is not None and len(bounds) != n:
        raise ValueError("边界维数与参数维数不一致")
    x = _clip(list(x0), bounds)
    grad_f = grad or (lambda point: numerical_gradient(f, point))
    g = grad_f(x)
    h_inv = [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    value = f(x)
    for iteration in range(1, max_iter + 1):
        norm = math.sqrt(sum(component * component for component in g))
        if norm < tol:
            return OptResult(list(x), value, iteration - 1, True, "梯度范数达标", norm)
        direction = [-sum(h_inv[i][j] * g[j] for j in range(n)) for i in range(n)]
        # 若方向不是下降方向（数值噪声），退回最速下降
        slope = sum(direction[i] * g[i] for i in range(n))
        if slope >= 0:
            direction = [-component for component in g]
            slope = -norm * norm
        step = 1.0
        while step > 1e-12:
            candidate = _clip([x[i] + step * direction[i] for i in range(n)], bounds)
            candidate_value = f(candidate)
            if candidate_value <= value + 1e-4 * step * slope:
                break
            step *= 0.5
        if step <= 1e-12:
            return OptResult(list(x), value, iteration, False, "线搜索失败", norm)
        s = [candidate[i] - x[i] for i in range(n)]
        new_g = grad_f(candidate)
        y = [new_g[i] - g[i] for i in range(n)]
        sy = sum(s[i] * y[i] for i in range(n))
        if sy > 1e-12:
            rho = 1.0 / sy
            hy = [sum(h_inv[i][j] * y[j] for j in range(n)) for i in range(n)]
            yhy = sum(y[i] * hy[i] for i in range(n))
            for i in range(n):
                for j in range(n):
                    h_inv[i][j] += ((sy + yhy) * rho * rho * s[i] * s[j]
                                    - rho * (hy[i] * s[j] + s[i] * hy[j]))
        x, value, g = candidate, candidate_value, new_g
    return OptResult(list(x), f(x), max_iter, False, "达到最大迭代", 
                     math.sqrt(sum(component * component for component in g)))


def nelder_mead(f: Objective, x0: Sequence[float], *, max_iter: int = 2000,
                tol: float = 1e-10) -> OptResult:
    """Nelder–Mead 单纯形法（无导数）。"""
    n = len(x0)
    if n == 0:
        raise ValueError("参数维数必须为正")
    simplex = [list(x0)]
    for i in range(n):
        point = list(x0)
        point[i] += 0.05 * max(1.0, abs(point[i]))
        simplex.append(point)
    values = [f(point) for point in simplex]
    for iteration in range(1, max_iter + 1):
        order = sorted(range(n + 1), key=lambda k: values[k])
        simplex = [simplex[k] for k in order]
        values = [values[k] for k in order]
        if abs(values[-1] - values[0]) < tol:
            return OptResult(simplex[0], values[0], iteration, True, "单纯形收敛")
        centroid = [sum(simplex[k][i] for k in range(n)) / n for i in range(n)]
        reflected = [centroid[i] + (centroid[i] - simplex[-1][i]) for i in range(n)]
        f_reflected = f(reflected)
        if f_reflected < values[0]:
            expanded = [centroid[i] + 2.0 * (centroid[i] - simplex[-1][i]) for i in range(n)]
            f_expanded = f(expanded)
            if f_expanded < f_reflected:
                simplex[-1], values[-1] = expanded, f_expanded
            else:
                simplex[-1], values[-1] = reflected, f_reflected
        elif f_reflected < values[-2]:
            simplex[-1], values[-1] = reflected, f_reflected
        else:
            contracted = [centroid[i] + 0.5 * (simplex[-1][i] - centroid[i]) for i in range(n)]
            f_contracted = f(contracted)
            if f_contracted < values[-1]:
                simplex[-1], values[-1] = contracted, f_contracted
            else:
                for k in range(1, n + 1):
                    simplex[k] = [simplex[0][i] + 0.5 * (simplex[k][i] - simplex[0][i])
                                  for i in range(n)]
                    values[k] = f(simplex[k])
    best = min(range(n + 1), key=lambda k: values[k])
    return OptResult(simplex[best], values[best], max_iter, False, "达到最大迭代")


def simulated_annealing(f: Objective, x0: Sequence[float], *,
                        bounds: Sequence[tuple[float, float]] | None = None,
                        iterations: int = 20000, t_start: float = 1.0,
                        t_end: float = 1e-4, seed: int | None = None) -> OptResult:
    """模拟退火（用于多峰探索；不保证最优，但可复现）。"""
    n = len(x0)
    if n == 0:
        raise ValueError("参数维数必须为正")
    if iterations <= 0:
        raise ValueError("迭代次数必须为正")
    rng = random.Random(seed)
    x = _clip(list(x0), bounds)
    value = f(x)
    best_x, best_value = list(x), value
    for step in range(1, iterations + 1):
        temperature = t_start * (t_end / t_start) ** (step / iterations)
        scale = 0.1 * max(1.0, max(abs(component) for component in x))
        candidate = _clip([x[i] + rng.gauss(0.0, scale) for i in range(n)], bounds)
        candidate_value = f(candidate)
        delta = candidate_value - value
        if delta <= 0 or rng.random() < math.exp(-delta / max(temperature, 1e-12)):
            x, value = candidate, candidate_value
            if value < best_value:
                best_x, best_value = list(x), value
    return OptResult(best_x, best_value, iterations, True, "退火结束")
