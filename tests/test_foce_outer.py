# -*- coding: utf-8 -*-
"""FOCE / FO 外层拟合的验收测试。

**两种模式的口径不同，必须分开测：**

- laplace=False（FO）：个体目标 = 残差项 + η²/ω 的先验惩罚。
- laplace=True（Laplace）：观测方差不变，目标里**加** log(Σ G²/v + 1/ω) 归一化项。

2026-10-25 之前 laplace=True 是把 G²·ω 加进观测方差、同时又留 η²/ω 的先验惩罚，
等于把随机效应边缘化一次又当固定效应罚一次；压力测试里偏差反而比 FO 大
（CL −8% vs +4%）。改成正确口径后，恢复性研究（engines/core/recovery_study.py，
100 次重复）给出 FOCE 偏差 +0.77% / RMSE 10.3% / 96% 落 ±20% 内，与 FO 相当。

本文件锁的是「新口径的既定性质」：目标值等于 FO 目标 + 信息阵的对数、无残余误差时
两种口径给出几乎相同的估计。FOCE 是否达到生产可用，仍取决于有没有参考实现对照。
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


def test_FOCE同样能恢复真值():
    """无残余误差 + 已知个体偏差时，两种口径都应回到真值附近。"""
    result = fit(make_subjects(), laplace=True)
    assert result["converged"] is True and result["all_inner_converged"] is True
    assert abs(result["cl"] - CL_TRUE) / CL_TRUE < 1e-3, result


def test_新口径下FO与FOCE在这个数据集上几乎一致():
    """记录口径修正后的行为：差别从 6.8% 缩到 1e-5 量级。

    旧口径（G²·ω 进方差）会把估计拉低到 1.399；现在两者都回到 1.5001。
    这条不是为了证明谁更准，而是防止有人把方差修正悄悄加回去。
    """
    subjects = make_subjects()
    fo = fit(subjects, laplace=False)["cl"]
    foce = fit(subjects, laplace=True)["cl"]
    assert abs(foce - fo) / CL_TRUE < 1e-4, (fo, foce)


def test_不同omega下FOCE都接近真值():
    for weight in (0.1, 0.2, 0.4):
        result = fit(make_subjects(), laplace=True, omega_cl=weight)
        assert abs(result["cl"] - CL_TRUE) / CL_TRUE < 2e-3, (weight, result["cl"])


def test_Laplace目标等于FO目标加上信息阵的对数():
    """这是新口径的定义式：obj_laplace − obj_fo = log(1/ω + Σ G²/v)。

    直接按公式复算一遍，能同时抓住「忘了加」和「又改回加方差」两种改坏。
    """
    subject = make_subjects()[0]
    eta, omega, sigma, h = 0.0, 0.2, 0.01, 1e-5

    def objective(laplace: bool) -> float:
        return pmx_core.nlme_subject_objective(
            subject["times"], subject["obs"], subject["dose"], subject["route"],
            CL_TRUE, V, ka=1.0, f=1.0, tlag=0.0, sigma_prop=sigma, sigma_add=0.0,
            omega_cl=omega, eta=eta, laplace=laplace)

    def predictions(value: float) -> list[float]:
        return pmx_core.pk_predict(subject["route"], CL_TRUE * math.exp(value), V,
                                   ka=1.0, f=1.0, tlag=0.0, dose=subject["dose"],
                                   times=subject["times"])

    center = predictions(eta)
    plus = predictions(eta + h)
    minus = predictions(eta - h)
    gradient = [(a - b) / (2.0 * h) for a, b in zip(plus, minus)]
    information = 1.0 / omega + sum(
        g * g / ((sigma * p) ** 2) for g, p in zip(gradient, center))
    assert abs((objective(True) - objective(False)) - math.log(information)) < 1e-8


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
