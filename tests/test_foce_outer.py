# -*- coding: utf-8 -*-
"""FOCE / FO 外层拟合的验收测试。

**两种模式的行为不同，必须分开测，不能混着说"拟合准"：**

- laplace=False（FO，无 Laplace 项）：在「观测无残余误差 + η 固定」的合成数据上，
  能恢复到 1e-3 相对误差。相当于**条件拟合**（已知个体偏差时的表现）。
- laplace=True（FOCE，含 G·Ω·G'）：目标函数变成边缘似然的近似，
  同一组数据上 CL 估到 1.399（真值 1.5，偏低约 6.8%）。
  **这不是 bug 的判决**，而是"边缘估计 + 8 个个体 + 无重复"这组条件下的预期行为；
  但也不能据此说 FOCE 准 —— **精度需要恢复性研究（多次重复、加入残余误差、更多个体）才能声称**。

本文件断言的是「各模式的既定行为与方向」，不是「FOCE 已达到精度要求」。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engines" / "core" / "build"))

pmx_core = pytest.importorskip("pmx_core", reason="C++ 内核未构建：先跑 engines/core/build.py")

CL_TRUE, V, DOSE = 1.5, 10.0, 100.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]
ETAS = [-0.35, -0.2, -0.1, 0.0, 0.1, 0.2, 0.35, 0.0]


def make_subjects(cl_true: float = CL_TRUE, etas: list[float] = ETAS) -> list[dict]:
    subjects = []
    for eta in etas:
        cl = cl_true * math.exp(eta)
        obs = [(DOSE / V) * math.exp(-(cl / V) * t) for t in TIMES]
        subjects.append({"times": TIMES, "obs": obs, "dose": DOSE, "route": "iv"})
    return subjects


def fit(subjects, *, laplace: bool, **kwargs):
    params = dict(v=V, ka=1.0, f=1.0, tlag=0.0, sigma_prop=0.01, sigma_add=0.0,
                  omega_cl=0.2, lower=0.3, upper=8.0, laplace=laplace)
    params.update(kwargs)
    return pmx_core.nlme_fit_cl(subjects, **params)


def ofv(subjects, cl, *, laplace: bool, **kwargs):
    params = dict(v=V, ka=1.0, f=1.0, tlag=0.0, sigma_prop=0.01, sigma_add=0.0,
                  omega_cl=0.2, laplace=laplace)
    params.update(kwargs)
    return pmx_core.nlme_ofv_at_cl(subjects, cl, **params)


def test_FO模式能精确恢复真值():
    subjects = make_subjects()
    result = fit(subjects, laplace=False)
    assert result["converged"] is True and result["all_inner_converged"] is True
    assert abs(result["cl"] - CL_TRUE) / CL_TRUE < 1e-3, result


def test_FO模式目标函数在拟合值处取极小():
    subjects = make_subjects()
    fitted = fit(subjects, laplace=False)["cl"]
    center = ofv(subjects, fitted, laplace=False)
    for offset in (0.8, 1.2):
        assert ofv(subjects, fitted * offset, laplace=False) > center


def test_FO模式无个体差异时同样恢复():
    result = fit(make_subjects(etas=[0.0] * 6), laplace=False)
    assert abs(result["cl"] - CL_TRUE) / CL_TRUE < 1e-3, result


def test_FO模式改变真值也能恢复():
    result = fit(make_subjects(cl_true=3.0), laplace=False, upper=10.0)
    assert abs(result["cl"] - 3.0) / 3.0 < 1e-3, result


def test_FOCE与FO给出不同估计且仍在真值附近():
    """Laplace 项必须真的影响估计（否则等于没实现），且不应离谱。"""
    subjects = make_subjects()
    fo = fit(subjects, laplace=False)["cl"]
    foce = fit(subjects, laplace=True)["cl"]
    assert abs(foce - fo) > 1e-3, (fo, foce)
    assert 0.7 * CL_TRUE < foce < 1.3 * CL_TRUE, foce


def test_FOCE的偏低是本次数据集的性质而非随机波动():
    """换一档 omega，FOCE 仍应偏低；若时而高时而低，说明实现不稳定。"""
    subjects = make_subjects()
    lows = [fit(subjects, laplace=True, omega_cl=w)["cl"] for w in (0.1, 0.2, 0.4)]
    assert all(cl < CL_TRUE for cl in lows), lows


def test_omega趋零时FOCE与FO的目标值趋于一致():
    """Laplace 项与 omega 成正比：omega 极小时两项应几乎相同。"""
    subjects = make_subjects()
    a = ofv(subjects, CL_TRUE, laplace=True, omega_cl=1e-10)
    b = ofv(subjects, CL_TRUE, laplace=False, omega_cl=1e-10)
    # 目标值本身很大（omega 极小时先验惩罚主导），必须比较**相对差**：
    # 绝对差 0.045 落在 19726 的基数上是 2e-6，属数值噪声。
    assert abs(a - b) / abs(b) < 1e-4, (a, b)


def test_非法搜索区间被拒绝():
    subjects = make_subjects()
    with pytest.raises(Exception):
        fit(subjects, laplace=False, lower=0.0)
    with pytest.raises(Exception):
        fit(subjects, laplace=False, lower=5.0, upper=1.0)


def test_最优落在搜索区间外时如实标不收敛():
    subjects = make_subjects(etas=[5.0] * 4)
    result = fit(subjects, laplace=False, omega_cl=1.0)
    assert result["all_inner_converged"] is False


def test_OFV为有限值():
    assert math.isfinite(ofv(make_subjects(), CL_TRUE, laplace=True))
