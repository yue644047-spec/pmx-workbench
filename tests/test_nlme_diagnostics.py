# -*- coding: utf-8 -*-
"""NLME 诊断的验收：bootstrap 区间与 VPC 预测检查。

判据不是「跑得出数」，而是**在已知真值的模拟数据上判断得对**：
- 真值必须落在 bootstrap 区间内，且区间有非零宽度；
- 模型设定正确时，VPC 的实测点大部分应落在名义 90% 预测区间内；
- 模型设定错了（例如把真实 CL 变异当 0），VPC 必须看得出来。
"""

from __future__ import annotations

import math
import random

import pytest

from pmx.ana.nlme import KERNEL_ACTIVE, NlmeMultiConfig, fit_clvka
from pmx.ana.nlme_diagnostics import (BootstrapConfig, VpcConfig, bootstrap_ci, vpc)

pytestmark = pytest.mark.skipif(not KERNEL_ACTIVE, reason="NLME 只有 C++ 内核，未构建则跳过")

CL, V, KA, DOSE = 3.0, 30.0, 1.5, 300.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]
OMEGA = 0.15
SIGMA = 0.08


def one_comp_oral(t: float, dose: float, cl: float, v: float, ka: float) -> float:
    ke = cl / v
    scale = dose * ka / (v * (ka - ke))
    return scale * (math.exp(-ke * t) - math.exp(-ka * t))


def simulate(n: int = 12, sigma: float = SIGMA, omega: float = OMEGA, seed: int = 11):
    rng = random.Random(seed)
    subjects = []
    for _ in range(n):
        cl_i = CL * math.exp(rng.gauss(0.0, omega))
        obs = [max(one_comp_oral(t, DOSE, cl_i, V, KA) * (1 + rng.gauss(0.0, sigma)), 0.0)
               for t in TIMES]
        subjects.append({"times": list(TIMES), "obs": obs, "dose": DOSE})
    return subjects


def config(**kwargs) -> NlmeMultiConfig:
    params = dict(dose=DOSE, omega_cl=OMEGA, sigma_prop=SIGMA)
    params.update(kwargs)
    return NlmeMultiConfig(**params)


# ---------------- bootstrap ----------------

def test_bootstrap区间非退化且包含点估计():
    subjects = simulate()
    fit = fit_clvka(subjects, config())
    result = bootstrap_ci(subjects, config(),
                          boot=BootstrapConfig(replicates=40, seed=3), base_fit=fit)
    assert result.n_success >= 30, result.notes
    for name in ("CL", "V", "Ka"):
        low, high = result.ci[name]
        assert low < high, f"{name} 区间退化"
        assert low <= result.estimates[name] <= high, f"点估计不在自己区间内：{name}"
    assert result.estimates["CL"] == pytest.approx(fit.cl)


def test_CL与V的真值落在bootstrap区间内():
    """CL / V 受个体间变异约束、偏差小（实测 +0.4% / +1.8%），真值应被区间覆盖。"""
    subjects = simulate()
    result = bootstrap_ci(subjects, config(), boot=BootstrapConfig(replicates=60, seed=31))
    for name, truth in (("CL", CL), ("V", V)):
        low, high = result.ci[name]
        assert low < truth < high, f"{name} 真值 {truth} 不在 [{low}, {high}]"


def test_Ka在本设计下估得比CL更紧但存在小偏差():
    """Ka 没有个体间变异、又有密集早期采样，区间比 CL 窄；
    但 FO 单 eta 下它有小样本正偏（约 +2.5%），区间窄不等于无偏。"""
    subjects = simulate()
    result = bootstrap_ci(subjects, config(), boot=BootstrapConfig(replicates=40, seed=9))
    width = result.relative_width
    assert width["Ka"] < width["CL"], f"Ka {width['Ka']:.3f} vs CL {width['CL']:.3f}"
    assert abs(result.estimates["Ka"] / KA - 1.0) < 0.10      # 小偏，但不能当无偏


def test_受试者过少时给出警告():
    subjects = simulate(n=4)
    result = bootstrap_ci(subjects, config(), boot=BootstrapConfig(replicates=12, seed=7))
    assert any("受试者只有" in note for note in result.notes)


def test_bootstrap次数过少时拒绝():
    with pytest.raises(ValueError):
        BootstrapConfig(replicates=5).validate()


# ---------------- VPC ----------------

def test_模型设定正确时实测点多数落在预测区间内():
    subjects = simulate(n=15)
    fit = fit_clvka(subjects, config())
    result = vpc(subjects, fit, config(), vpc_config=VpcConfig(n_sim=120, seed=2))
    assert len(result.bins) == len(TIMES)
    assert 0.5 <= result.overall_coverage <= 1.0, f"整体覆盖率 {result.overall_coverage}"
    for item in result.bins:
        low, high = item.simulated_band["p_lo"]
        assert low < item.simulated["p_50"] < high


def test_分位数单调且覆盖率为比例():
    subjects = simulate(n=8)
    fit = fit_clvka(subjects, config())
    result = vpc(subjects, fit, config(), vpc_config=VpcConfig(n_sim=80, seed=4))
    for item in result.bins:
        assert item.observed["p_lo"] <= item.observed["p_50"] <= item.observed["p_hi"]
        assert 0.0 <= item.coverage <= 1.0
        assert item.n_observed == 8


def test_低估变异时VPC能看出来():
    """真实数据有 25% 个体间变异，却只用 5% 拟合：区间会包不住实测。"""
    subjects = simulate(n=15, omega=0.25, seed=13)
    understated = fit_clvka(subjects, config(omega_cl=0.05))
    result = vpc(subjects, understated, config(omega_cl=0.05),
                 vpc_config=VpcConfig(n_sim=120, seed=6))
    assert result.overall_coverage < 0.85, f"覆盖率 {result.overall_coverage} 不该这么高"


def test_VPC模拟次数过少时拒绝():
    with pytest.raises(ValueError):
        VpcConfig(n_sim=10).validate()


def test_没有受试者时报错():
    with pytest.raises(ValueError):
        bootstrap_ci([], config())
