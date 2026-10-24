# -*- coding: utf-8 -*-
"""NLME 协变量筛选（W3 第四件）的验收。

判据：

1. 真实存在的强效应要能被找出来，而且方向、幂次都说得过去。
2. 无关的候选不能显著（否则就是在制造假阳性）。
3. 缺值 / 非正的协变量要跳过并写明原因，不能静默当作 1。

模拟设定：CL 随体重按 2 次幂变化（跨度 45–110 kg），个体间变异压到 5%、
残差 5%——协变量效应必须明显大于噪声，这条才验得住"能不能找出来"；
如果把效应做得很弱，验的就是运气而不是代码。
"""

from __future__ import annotations

import math
import random

import pytest

from pmx.ana.nlme import KERNEL_ACTIVE, NlmeMultiConfig
from pmx.ana.nlme_covariates import screen_covariates

pytestmark = pytest.mark.skipif(not KERNEL_ACTIVE, reason="NLME 只有 C++ 内核，未构建则跳过")

CL, V, KA, DOSE = 3.0, 30.0, 1.5, 300.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]
OMEGA_VAR = 0.05
TRUE_EXPONENT = 2.0


def _simulate(n: int = 12, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    omega_sd = math.sqrt(OMEGA_VAR)
    subjects = []
    for _ in range(n):
        weight = rng.uniform(45.0, 110.0)
        noise = rng.uniform(0.0, 1.0)
        cl_i = CL * math.exp(rng.gauss(0.0, omega_sd)) * (weight / 70.0) ** TRUE_EXPONENT
        ke = cl_i / V
        scale = DOSE * KA / (V * (KA - ke))
        obs = [max(scale * (math.exp(-ke * t) - math.exp(-KA * t))
                   * (1 + rng.gauss(0.0, 0.05)), 0.0) for t in TIMES]
        subjects.append({"times": list(TIMES), "obs": obs, "dose": DOSE,
                         "covariates": {"WT": weight, "NOISE": noise}})
    return subjects


def _config() -> NlmeMultiConfig:
    return NlmeMultiConfig(dose=DOSE, omega_cl=OMEGA_VAR, sigma_prop=0.05)


def test_真实效应被找出且方向幂次合理():
    result = screen_covariates(_simulate(), _config())
    best = result.best
    assert best is not None and best.name == "WT", f"第一名不是体重：{[c.name for c in result.candidates]}"
    assert best.significant and best.p_value < 0.01
    assert best.direction == "协变量越大 CL 越高"
    assert 1.0 <= best.exponent <= 2.6, f"幂次估计 {best.exponent:.2f} 偏离真值 2.0 太多"
    assert best.delta_ofv > 20.0


def test_无关候选不显著():
    result = screen_covariates(_simulate(), _config())
    noise = next(item for item in result.candidates if item.name == "NOISE")
    assert not noise.significant, f"无关协变量被判显著：p={noise.p_value:.4f}"
    assert result.candidates[0].delta_ofv > noise.delta_ofv


def test_候选按OFV降幅排序():
    result = screen_covariates(_simulate(), _config())
    deltas = [item.delta_ofv for item in result.candidates]
    assert deltas == sorted(deltas, reverse=True)


def test_有受试者缺协变量时跳过并说明():
    subjects = _simulate()
    subjects[3]["covariates"] = {"NOISE": 0.5}          # 这个人没有体重
    result = screen_covariates(subjects, _config())
    assert "WT" in result.skipped
    assert "缺这个协变量" in result.skipped["WT"]
    assert all(item.name != "WT" for item in result.candidates)
    assert any("被跳过" in note for note in result.notes)


def test_没有候选协变量时报错():
    subjects = _simulate()
    for subject in subjects:
        subject.pop("covariates")
    with pytest.raises(ValueError):
        screen_covariates(subjects, _config())


def test_只指定部分候选时只算这些():
    result = screen_covariates(_simulate(), _config(), names=["NOISE"])
    assert [item.name for item in result.candidates] == ["NOISE"]
