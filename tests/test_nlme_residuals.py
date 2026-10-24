# -*- coding: utf-8 -*-
"""NLME 残差诊断（W3 第二件）的验收：CWRES 的分布性质。

判据不是「能画点」，而是标准化的三条性质：

1. 设定正确时 CWRES 近似 N(0, 1)：均值接近 0、标准差接近 1。
2. 残差设定错了要看得出来：把数据的残差放大两倍而模型仍按原值，CWRES 的标准差应接近 2。
3. 条件修正的方向要对：个体后验方差项是**减**不是加。这一条曾经写反过，
   结果是标准差系统性偏小到 0.89（本文件第一条断言会当场抓住）。
"""

from __future__ import annotations

import math
import random
import statistics

import pytest

from pmx.ana.nlme import KERNEL_ACTIVE, NlmeMultiConfig, fit_clvka
from pmx.ana.nlme_residuals import cwres

pytestmark = pytest.mark.skipif(not KERNEL_ACTIVE, reason="NLME 只有 C++ 内核，未构建则跳过")

CL, V, KA, DOSE = 3.0, 30.0, 1.5, 300.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]
OMEGA_VAR = 0.15


def _simulate(n: int = 12, seed: int = 7, sigma: float = 0.08) -> list[dict]:
    rng = random.Random(seed)
    omega_sd = math.sqrt(OMEGA_VAR)
    subjects = []
    for _ in range(n):
        cl_i = CL * math.exp(rng.gauss(0.0, omega_sd))
        ke = cl_i / V
        scale = DOSE * KA / (V * (KA - ke))
        obs = [max(scale * (math.exp(-ke * t) - math.exp(-KA * t))
                   * (1 + rng.gauss(0.0, sigma)), 0.0) for t in TIMES]
        subjects.append({"times": list(TIMES), "obs": obs, "dose": DOSE})
    return subjects


def _config(sigma: float = 0.08) -> NlmeMultiConfig:
    return NlmeMultiConfig(dose=DOSE, omega_cl=OMEGA_VAR, sigma_prop=sigma)


def test_设定正确时残差近似标准正态():
    subjects = _simulate()
    result = cwres(subjects, _config())
    assert result.n_obs == len(subjects) * len(TIMES)
    assert abs(result.cwres_mean) < 0.10, f"CWRES 均值偏了：{result.cwres_mean:.3f}"
    assert 0.85 <= result.cwres_sd <= 1.15, f"CWRES 标准差不接近 1：{result.cwres_sd:.3f}"


def test_残差设定偏大时CWRES按比例放大():
    subjects = _simulate(sigma=0.16)          # 数据的残差是模型假设的两倍
    worse = cwres(subjects, _config(sigma=0.08))
    assert 1.6 <= worse.cwres_sd <= 2.2, f"应约为 2，实际 {worse.cwres_sd:.3f}"


def test_条件修正让分母变小而不是变大():
    """残差在 η̂ 处算，η̂ 本身由同一批观测决定，所以条件方差是 v − G²·Var(η|y)。

    写反（用加号）时 CWRES 会被压窄：实测标准差从约 0.98 掉到 0.89。
    这里用「条件残差的标准差 > 非条件残差」来锁方向——加号会让它反过来。
    """
    subjects = _simulate()
    result = cwres(subjects, _config())
    iwres = statistics.stdev([point.iwres for point in result.points])
    assert result.cwres_sd > iwres, (
        f"条件残差应比非条件残差更分散（{result.cwres_sd:.3f} vs {iwres:.3f}）；"
        "若反过来，多半是把 G²·Var(η|y) 加进了分母")


def test_离群点会被单独计数():
    subjects = _simulate()
    subjects[0]["obs"][2] *= 1.6               # 第 1 个人在 1 h 处抬高一截
    result = cwres(subjects, _config())
    assert result.n_outliers >= 1
    assert any("|CWRES| > 6" in note for note in result.notes)


def test_个体预测比群体预测更贴观测():
    subjects = _simulate()
    result = cwres(subjects, _config())
    gap_individual = statistics.mean(abs(p.obs - p.pred_individual) for p in result.points)
    gap_population = statistics.mean(abs(p.obs - p.pred_population) for p in result.points)
    assert gap_individual < gap_population


def test_受试者太少时留下提示():
    result = cwres(_simulate(n=4), _config())
    assert any("受试者只有" in note for note in result.notes)


def test_没有受试者时报错():
    with pytest.raises(ValueError):
        cwres([], _config())
