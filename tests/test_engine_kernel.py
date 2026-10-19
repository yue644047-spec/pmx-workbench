# -*- coding: utf-8 -*-
"""共享求解器内核的验收测试：C++20 第一实现 vs Python 参考实现（双实现交叉验证）。

对照口径来自 V2.1 §4.4：解轨迹相对误差 ≤ 1e-6 量级、双实现交叉验证通过。
扩展未构建时自动跳过（CI 无 C++ 工具链的机器不应该因此变红），
构建命令：`python engines/core/build.py`。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engines" / "core" / "build"))

pmx_core = pytest.importorskip("pmx_core", reason="C++ 内核未构建：先跑 engines/core/build.py")

from pmx.engine.solver import rk4 as py_rk4, rk45 as py_rk45  # noqa: E402

DECAY = lambda t, y: [-2.0 * y[0]]                       # noqa: E731
EXACT = lambda t: math.exp(-2.0 * t)                     # noqa: E731


def test_rk4双实现相对偏差在容差内():
    cpp = pmx_core.rk4(DECAY, [1.0], 0.0, 1.0, 0.001)
    py = py_rk4(DECAY, [1.0], 0.0, 1.0, 0.001)
    cpp_final, py_final = cpp["states"][-1][0], py.states[-1][0]
    assert abs(cpp_final - py_final) / abs(py_final) <= 1e-6


def test_rk45双实现一致且步数相同():
    cpp = pmx_core.rk45(DECAY, [1.0], 0.0, 1.0, 1e-10, 1e-12, 0.0, 100000)
    py = py_rk45(DECAY, [1.0], 0.0, 1.0, rtol=1e-10, atol=1e-12)
    assert abs(cpp["states"][-1][0] - py.states[-1][0]) / abs(py.states[-1][0]) <= 1e-6
    assert cpp["steps"] == py.steps          # 步长控制逻辑必须同源，否则「交叉验证」没意义


def test_对解析解的精度():
    cpp = pmx_core.rk45(DECAY, [1.0], 0.0, 1.0, 1e-10, 1e-12, 0.0, 100000)
    assert abs(cpp["states"][-1][0] - EXACT(1.0)) < 1e-8


def test_轨迹长度与时间轴对齐():
    cpp = pmx_core.rk4(DECAY, [1.0], 0.0, 0.5, 0.01)
    assert len(cpp["times"]) == len(cpp["states"]) == cpp["steps"] + 1
    assert cpp["times"][0] == 0.0 and abs(cpp["times"][-1] - 0.5) < 1e-12


def test_负步长被拒绝():
    with pytest.raises(Exception):      # C++ 抛 std::invalid_argument → pybind11 转 ValueError
        pmx_core.rk4(DECAY, [1.0], 0.0, 1.0, -0.1)


def test_超大状态维度被拒绝():
    """共享内核只处理小系统；大系统走 BLAS/LAPACK（§4.1 的能力边界）。"""
    big = [1.0] * 70
    with pytest.raises(Exception):
        pmx_core.rk4(lambda t, y: [-v for v in y], big, 0.0, 1.0, 0.1)


def test_维数正确传递():
    """三维线性系统：各自独立衰减，末值应与解析解逐个吻合。"""
    rates = [1.0, 2.0, 3.0]
    f = lambda t, y: [-r * v for r, v in zip(rates, y)]   # noqa: E731
    cpp = pmx_core.rk45(f, [1.0, 1.0, 1.0], 0.0, 1.0, 1e-10, 1e-12, 0.0, 100000)
    for rate, value in zip(rates, cpp["states"][-1]):
        assert abs(value - math.exp(-rate)) < 1e-8
