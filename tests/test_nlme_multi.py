# -*- coding: utf-8 -*-
"""多参数群体拟合（fit_clvka）的恢复性与边界测试。

恢复性基准：一室口服解析解，已知 CL=3.0 L/h、V=30 L、Ka=1.5 /h，
个体间变异 eta ~ N(0, 0.15)、比例残差 8%。拟合应把三个参数拉回真值附近。
"""

from __future__ import annotations

import math
import random

import pytest

from pmx.ana.nlme import NlmeMultiConfig, fit_clvka

CL, V, KA, DOSE = 3.0, 30.0, 1.5, 300.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]


def one_comp_oral(t: float, dose: float, cl: float, v: float, ka: float) -> float:
    ke = cl / v
    scale = dose * ka / (v * (ka - ke))
    return scale * (math.exp(-ke * t) - math.exp(-ka * t))


def simulate(n: int = 12, sigma: float = 0.08, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    subjects = []
    for _ in range(n):
        cl_i = CL * math.exp(rng.gauss(0.0, 0.15))
        obs = [max(one_comp_oral(t, DOSE, cl_i, V, KA) * (1 + rng.gauss(0.0, sigma)), 0.0)
               for t in TIMES]
        subjects.append({"times": list(TIMES), "obs": obs, "dose": DOSE})
    return subjects


def test_三参数联合拟合能恢复真值():
    subjects = simulate()
    config = NlmeMultiConfig(dose=DOSE, omega_cl=0.15, sigma_prop=0.08)
    fit = fit_clvka(subjects, config)
    assert fit.estimated == ("CL", "V", "Ka")
    assert fit.cl == pytest.approx(CL, rel=0.20), f"CL 恢复偏差过大：{fit.cl}"
    assert fit.v == pytest.approx(V, rel=0.25), f"V 恢复偏差过大：{fit.v}"
    assert fit.ka == pytest.approx(KA, rel=0.35), f"Ka 恢复偏差过大：{fit.ka}"
    assert fit.ofv < 1e8


def test_只估CL时V与Ka保持初值():
    subjects = simulate()
    config = NlmeMultiConfig(dose=DOSE, omega_cl=0.15, sigma_prop=0.08,
                             estimate_v=False, estimate_ka=False,
                             init_v=30.0, init_ka=1.5)
    fit = fit_clvka(subjects, config)
    assert fit.estimated == ("CL",)
    assert fit.v == 30.0
    assert fit.ka == 1.5
    assert fit.cl == pytest.approx(CL, rel=0.20)


def test_固定V时只估CL与Ka():
    subjects = simulate()
    config = NlmeMultiConfig(dose=DOSE, omega_cl=0.15, sigma_prop=0.08,
                             estimate_v=False, init_v=30.0)
    fit = fit_clvka(subjects, config)
    assert fit.estimated == ("CL", "Ka")
    assert fit.v == 30.0


def test_FOCE未显式授权时拒绝执行():
    subjects = simulate(n=3)
    config = NlmeMultiConfig(dose=DOSE, omega_cl=0.15, sigma_prop=0.08)
    with pytest.raises(PermissionError):
        fit_clvka(subjects, config, laplace=True)


def test_显式授权后FOCE可运行且结果可查():
    subjects = simulate(n=3)
    config = NlmeMultiConfig(dose=DOSE, omega_cl=0.15, sigma_prop=0.08)
    fit = fit_clvka(subjects, config, laplace=True, allow_experimental_foce=True)
    assert math.isfinite(fit.ofv)
    assert any("FOCE" in note or "实验" in note or "未与" in note for note in fit.notes)


def test_剂量非法时报错():
    config = NlmeMultiConfig(dose=0.0)
    with pytest.raises(ValueError):
        config.validate()


def test_残差全零时报错():
    config = NlmeMultiConfig(dose=DOSE, sigma_prop=0.0, sigma_add=0.0)
    with pytest.raises(ValueError):
        config.validate()


def test_没有受试者时报错():
    config = NlmeMultiConfig(dose=DOSE)
    with pytest.raises(ValueError):
        fit_clvka([], config)


def test_时间与观测长度不一致时报错():
    config = NlmeMultiConfig(dose=DOSE)
    bad = [{"times": [0.5, 1.0], "obs": [1.0], "dose": DOSE}]
    with pytest.raises(ValueError):
        fit_clvka(bad, config)


def test_吸收滞后为负时报错():
    config = NlmeMultiConfig(dose=DOSE, tlag=-0.1)
    with pytest.raises(ValueError):
        config.validate()
