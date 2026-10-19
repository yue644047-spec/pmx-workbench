# -*- coding: utf-8 -*-
"""优化算法库的验收测试：用有已知答案的题目，而不是"跑完没报错"。

题目选择理由：
  - Rosenbrock：弯曲峡谷，考验线搜索与 Hessian 近似（BFGS 的经典考题）；
  - 病态二次型：条件数 1e4，考验是否被曲率拉偏；
  - 边界最优：最优在箱约束外，考验是否老实停在边界上；
  - 双井多峰：退火是否落到全局而非卡在局部。
"""

from __future__ import annotations

import math

import pytest

from pmx.engine.optimize import (bfgs, nelder_mead, numerical_gradient,
                                 simulated_annealing)

ROSENBROCK = lambda v: (1 - v[0]) ** 2 + 100 * (v[1] - v[0] ** 2) ** 2   # noqa: E731


def test_BFGS在Rosenbrock上收敛到一():
    result = bfgs(ROSENBROCK, [-1.2, 1.0], max_iter=2000)
    assert result.converged is True
    assert abs(result.x[0] - 1.0) < 1e-4 and abs(result.x[1] - 1.0) < 1e-4


def test_NelderMead在Rosenbrock上收敛到一():
    result = nelder_mead(ROSENBROCK, [-1.2, 1.0], max_iter=6000)
    assert result.converged is True
    assert abs(result.x[0] - 1.0) < 1e-2 and abs(result.x[1] - 1.0) < 1e-2


def test_病态二次型不被曲率拉偏():
    def ill(v):
        return 1e4 * (v[0] - 1.0) ** 2 + (v[1] - 2.0) ** 2

    result = bfgs(ill, [0.0, 0.0], max_iter=5000)
    assert abs(result.x[0] - 1.0) < 1e-3 and abs(result.x[1] - 2.0) < 1e-3


def test_最优在边界外时停在边界():
    """f = (x-5)^2 在 [0,2] 上的最优是 x=2（边界点）。"""
    result = bfgs(lambda v: (v[0] - 5.0) ** 2, [0.5], bounds=[(0.0, 2.0)])
    assert result.x[0] == pytest.approx(2.0, abs=1e-6)


def test_不收敛时如实报告():
    result = bfgs(ROSENBROCK, [-1.2, 1.0], max_iter=1)
    assert result.converged is False
    assert result.message


def test_数值梯度与解析梯度一致():
    analytic = [-2 * (1 - 3.0) - 400 * 3.0 * (2.0 - 9.0), 200 * (2.0 - 9.0)]
    numeric = numerical_gradient(ROSENBROCK, [3.0, 2.0])
    for got, expected in zip(numeric, analytic):
        assert got == pytest.approx(expected, rel=1e-5, abs=1e-5)


def test_退火可复现且能找到全局():
    """双井函数：全局最优在 x=1（值 0），局部最优在 x=-1（值 1）。"""
    def well(v):
        return (v[0] - 1.0) ** 2 if v[0] >= 0 else (v[0] + 1.0) ** 2 + 1.0

    first = simulated_annealing(well, [0.9], bounds=[(-3.0, 3.0)], iterations=20000, seed=3)
    second = simulated_annealing(well, [0.9], bounds=[(-3.0, 3.0)], iterations=20000, seed=3)
    assert first.x == second.x
    assert first.f < 0.05


def test_非法输入被拒绝():
    with pytest.raises(ValueError):
        bfgs(ROSENBROCK, [])
    with pytest.raises(ValueError):
        bfgs(ROSENBROCK, [0.0, 0.0], bounds=[(0.0, 1.0)])
    with pytest.raises(ValueError):
        nelder_mead(ROSENBROCK, [])
    with pytest.raises(ValueError):
        simulated_annealing(lambda v: v[0] ** 2, [0.0], iterations=0)
