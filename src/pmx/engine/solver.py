# -*- coding: utf-8 -*-
"""共享 ODE/DAE 求解器的 **Python 参考实现**（第二实现）。

为什么先写 Python 这一份：V2.1 §4.4 的验收要求是「**双实现交叉验证** + 对标公开基准问题集，
解轨迹相对误差 ≤ 1e-6 量级」。C++20 内核（第一实现）本机没有编译器，动不了；
但第二实现可以先落，并且**能独立验证**：用有解析解的问题集验收敛阶、验精度、
验刚性问题的处理，等内核就绪后直接拿它当对照组。

这里实现的是：
  * 经典四阶 Runge–Kutta（固定步长）—— 收敛阶应约为 4；
  * Dormand–Prince RK45（自适应步长，嵌入 4(5) 阶误差估计）—— 用于非刚性问题；
  * 隐式梯形法 + 牛顿迭代 —— 用于刚性问题（对齐 DASSL/IDA 的定位，但不替代它们）。

**不做的事**：不声称已达到 SUNDIALS/SciPy 的全部能力（事件检测、带状雅可比、DAE 指标约简
仍未实现），这些在缺口清单里写明。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

Derivative = Callable[[float, list[float]], list[float]]


@dataclass
class SolverResult:
    times: list[float]
    states: list[list[float]]
    steps: int
    rejected: int = 0
    method: str = ""

    @property
    def final(self) -> list[float]:
        return self.states[-1] if self.states else []


def rk4(f: Derivative, y0: list[float], t0: float, t1: float, h: float) -> SolverResult:
    """经典四阶 Runge–Kutta（固定步长）。收敛阶应为 4。"""
    if h <= 0:
        raise ValueError("步长必须为正")
    n = max(1, int(round((t1 - t0) / h)))
    step = (t1 - t0) / n
    times, states = [t0], [list(y0)]
    y = list(y0)
    t = t0
    for _ in range(n):
        k1 = f(t, y)
        k2 = f(t + step / 2, [a + step / 2 * b for a, b in zip(y, k1)])
        k3 = f(t + step / 2, [a + step / 2 * b for a, b in zip(y, k2)])
        k4 = f(t + step, [a + step * b for a, b in zip(y, k3)])
        y = [a + step / 6 * (b1 + 2 * b2 + 2 * b3 + b4)
             for a, b1, b2, b3, b4 in zip(y, k1, k2, k3, k4)]
        t += step
        times.append(t)
        states.append(list(y))
    return SolverResult(times=times, states=states, steps=n, method="rk4")


# Dormand–Prince 4(5) 系数
_DP_C = [0, 1 / 5, 3 / 10, 4 / 5, 8 / 9, 1.0, 1.0]
_DP_A = [
    [],
    [1 / 5],
    [3 / 40, 9 / 40],
    [44 / 45, -56 / 15, 32 / 9],
    [19372 / 6561, -25360 / 2187, 64448 / 6561, -212 / 729],
    [9017 / 3168, -355 / 33, 46732 / 5247, 49 / 176, -5103 / 18656],
    [35 / 384, 0, 500 / 1113, 125 / 192, -2187 / 6784, 11 / 84],
]
_DP_B5 = [35 / 384, 0, 500 / 1113, 125 / 192, -2187 / 6784, 11 / 84, 0]
_DP_B4 = [5179 / 57600, 0, 7571 / 16695, 393 / 640, -92097 / 339200, 187 / 2100, 1 / 40]


def rk45(f: Derivative, y0: list[float], t0: float, t1: float, *,
         rtol: float = 1e-8, atol: float = 1e-10, h0: float | None = None,
         h_max: float | None = None, max_steps: int = 100000) -> SolverResult:
    """自适应步长 RK45（Dormand–Prince）。非刚性问题用它。"""
    h = h0 or (t1 - t0) / 100
    h_max = h_max or abs(t1 - t0)
    t, y = t0, list(y0)
    times, states = [t], [list(y)]
    steps = rejected = 0
    while t < t1 - 1e-15:
        if steps > max_steps:
            raise RuntimeError(f"步数超过上限 {max_steps}，疑似刚性问题或不收敛")
        h = min(h, h_max, t1 - t)
        k = []
        for stage in range(7):
            # 逐级累加：yy = y + h * Σ a_ij * k_j（不要拿状态分量去和导数向量配对）
            yy = list(y)
            for j, coef in enumerate(_DP_A[stage]):
                yy = [v + h * coef * kv for v, kv in zip(yy, k[j])]
            k.append(f(t + _DP_C[stage] * h, yy))
        # 按状态分量合成：y[i] + h * Σ_j B[j] * k[j][i]（k[j] 是第 j 级的导数向量）
        n_comp = len(y)
        y5 = [y[i] + h * sum(_DP_B5[j] * k[j][i] for j in range(7)) for i in range(n_comp)]
        y4 = [y[i] + h * sum(_DP_B4[j] * k[j][i] for j in range(7)) for i in range(n_comp)]
        error = max((abs(a - b) / max(atol, rtol * max(abs(b), abs(a)))
                     for a, b in zip(y4, y5)), default=0.0)
        steps += 1
        if error <= 1.0 or h <= 1e-14:
            t += h
            y = y5
            times.append(t)
            states.append(list(y))
        else:
            rejected += 1
        # error 可能恰为 0（这一步误差下溢），此时不能直接取负幂，否则除零；
        # C++ 内核用 max(error, 1e-16) 保护，这里与之对齐。
        h *= min(5.0, max(0.2, 0.9 * max(error, 1e-16) ** -0.2))
    return SolverResult(times=times, states=states, steps=steps, rejected=rejected,
                        method="rk45")


def implicit_trapezoid(f: Derivative, y0: list[float], t0: float, t1: float, h: float,
                       *, tol: float = 1e-12, max_iter: int = 50) -> SolverResult:
    """隐式梯形 + 牛顿迭代（刚性问题的最小可用实现）。"""
    n = max(1, int(round((t1 - t0) / h)))
    step = (t1 - t0) / n
    t, y = t0, list(y0)
    times, states = [t], [list(y)]
    for _ in range(n):
        guess = [a + step * b for a, b in zip(y, f(t, y))]
        for _ in range(max_iter):
            fi = f(t + step, guess)
            # 数值雅可比（对角近似 + 邻域差分）：小系统够用，大系统须换解析雅可比
            residual = [g - a - step / 2 * (b + c)
                        for g, a, b, c in zip(guess, y, f(t, y), fi)]
            if max(abs(r) for r in residual) < tol:
                break
            jac = _numeric_jacobian(f, t + step, guess)
            delta = _solve_linear([[1 - step / 2 * jac[i][j] for j in range(len(guess))]
                                   for i in range(len(guess))], residual)
            guess = [g - d for g, d in zip(guess, delta)]
        t += step
        y = guess
        times.append(t)
        states.append(list(y))
    return SolverResult(times=times, states=states, steps=n, method="implicit_trapezoid")


def _numeric_jacobian(f: Derivative, t: float, y: list[float], eps: float = 1e-8):
    base = f(t, y)
    jac = []
    for i in range(len(y)):
        shifted = list(y)
        shifted[i] += eps
        jac.append([(a - b) / eps for a, b in zip(f(t, shifted), base)])
    return jac


def _solve_linear(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """高斯消元（带部分主元）。小系统足够；大系统须走 BLAS/LAPACK。"""
    n = len(rhs)
    a = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-300:
            raise ValueError("矩阵奇异：牛顿迭代无法继续")
        a[col], a[pivot] = a[pivot], a[col]
        for row in range(col + 1, n):
            factor = a[row][col] / a[col][col]
            for k in range(col, n + 1):
                a[row][k] -= factor * a[col][k]
    x = [0.0] * n
    for row in reversed(range(n)):
        total = a[row][n] - sum(a[row][k] * x[k] for k in range(row + 1, n))
        x[row] = total / a[row][row]
    return x


def convergence_order(f: Derivative, exact: Callable[[float], list[float]],
                      y0: list[float], t1: float, steps: list[int],
                      method: str = "rk4") -> dict[str, Any]:
    """对解析解问题集测收敛阶：阶数应接近方法的理论阶（rk4 → 4）。"""
    errors, rates = [], []
    for n in steps:
        if method == "rk4":
            result = rk4(f, y0, 0.0, t1, t1 / n)
        elif method == "implicit_trapezoid":
            result = implicit_trapezoid(f, y0, 0.0, t1, t1 / n)
        else:
            raise ValueError(f"未知方法：{method}")
        target = exact(t1)
        errors.append(max(abs(a - b) for a, b in zip(result.final, target)))
    for i in range(1, len(errors)):
        if errors[i] == 0:
            rates.append(float("inf"))
        else:
            rates.append(_log2(errors[i - 1] / errors[i]))
    return {"method": method, "steps": steps, "errors": errors, "orders": rates,
            "estimated_order": rates[-1] if rates else 0.0}


def _log2(value: float) -> float:
    import math

    return math.log(value, 2)
