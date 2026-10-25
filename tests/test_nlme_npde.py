# -*- coding: utf-8 -*-
"""NPDE（W3 第五件）的验收：分布性质 + 个体内去相关。

判据：

1. 设定正确时 NPDE 近似 N(0,1)，且个体内相关性接近 0（去相关真的做了）。
2. 残差设定错了，方差要明显大于 1（NPDE 的核心用途就是看出模型不对）。
3. 明显的离群点要被单独标出来。
4. 固定种子结果可复现。
"""

from __future__ import annotations

import math
import random
import statistics

import pytest

from pmx.ana.nlme import KERNEL_ACTIVE, NlmeMultiConfig
from pmx.ana.nlme_npde import npde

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


def test_设定正确时近似标准正态且个体内去相关():
    result = npde(_simulate(), _config(), n_sim=200, seed=11)
    assert result.n_obs == 96
    assert abs(result.mean) < 0.20, f"均值偏了：{result.mean:.3f}"
    assert 0.75 <= result.variance <= 1.30, f"方差不在 1 附近：{result.variance:.3f}"
    assert abs(result.within_subject_correlation) < 0.15, (
        f"个体内仍有相关（{result.within_subject_correlation:.3f}）：去相关没生效")


def test_残差设定偏大时方差明显放大():
    result = npde(_simulate(sigma=0.16), _config(sigma=0.08), n_sim=200, seed=11)
    assert result.variance > 2.0, f"应明显大于 1，实际 {result.variance:.3f}"


def test_离群点会被标出来():
    subjects = _simulate()
    subjects[0]["obs"][3] *= 1.8
    result = npde(subjects, _config(), n_sim=200, seed=11)
    assert result.outliers >= 1
    spike = [point for point in result.points
             if point.subject == 0 and point.time == TIMES[3]][0]
    assert abs(spike.npde) > 3.0


def test_固定种子结果可复现():
    first = npde(_simulate(), _config(), n_sim=120, seed=5)
    second = npde(_simulate(), _config(), n_sim=120, seed=5)
    assert [round(point.npde, 6) for point in first.points] == \
           [round(point.npde, 6) for point in second.points]


def test_模拟次数太少时报错():
    with pytest.raises(ValueError):
        npde(_simulate(), _config(), n_sim=10)


def test_没有受试者时报错():
    with pytest.raises(ValueError):
        npde([], _config())


def test_说明里写清模拟次数():
    result = npde(_simulate(n=6), _config(), n_sim=80, seed=3)
    assert any("80" in note for note in result.notes)
    assert any("偏少" in note for note in result.notes)
