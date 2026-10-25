# -*- coding: utf-8 -*-
"""群体 PK-PD（两阶段法）的验收。

判据：

1. 用已知的群体分布造数据，中位数要能找回来。
2. 拟合不上的曲线要**排除并计数**，不能拉低或污染汇总。
3. 不足 3 条可用曲线时直接拒绝，不给一个看着像结果的数。
4. 口径必须自曝其短：两阶段法不做收缩，结果里要说清楚。
"""

from __future__ import annotations

import math
import random

import pytest

from pmx.ana.pd import PdConfig
from pmx.ana.pd_population import fit_population_pd


def _subjects(n: int = 10, seed: int = 5) -> list[dict]:
    rng = random.Random(seed)
    subjects = []
    for index in range(n):
        e0 = rng.gauss(10, 1.0)
        emax = rng.gauss(40, 5)
        ec50 = math.exp(rng.gauss(math.log(2.0), 0.25))
        concentrations = [0.2, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0]
        effects = [e0 + emax * c / (ec50 + c) * (1 + rng.gauss(0, 0.03))
                   for c in concentrations]
        subjects.append({"id": f"S{index + 1}", "concentrations": concentrations,
                         "effects": effects})
    return subjects


def test_群体中位数能找回真值():
    result = fit_population_pd(_subjects(), config=PdConfig(hill=False))
    assert result.n_used == 10
    assert result.params["e0"]["median"] == pytest.approx(10.0, rel=0.15)
    assert result.params["emax"]["median"] == pytest.approx(40.0, rel=0.15)
    assert result.params["ec50"]["median"] == pytest.approx(2.0, rel=0.30)
    # Hill 固定为 1 时个体间变异为 0，只查其余三个参数
    assert all(result.between_subject_cv[name] > 0 for name in ("e0", "emax", "ec50"))


def test_拟合不上的曲线被排除并计数():
    subjects = _subjects()
    subjects.append({"id": "BAD", "concentrations": [0.2, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0],
                     "effects": [5.0, 50.0, 3.0, 60.0, 2.0, 55.0, 1.0]})
    result = fit_population_pd(subjects, config=PdConfig(hill=False))
    assert result.n_subjects == 11
    assert result.n_used < 11
    assert any(item["id"] == "BAD" for item in result.failures)
    assert result.notes


def test_不足三条可用曲线时拒绝():
    subjects = _subjects(2)
    with pytest.raises(ValueError):
        fit_population_pd(subjects, config=PdConfig(hill=False))


def test_口径自曝其短():
    result = fit_population_pd(_subjects(), config=PdConfig(hill=False))
    assert any("两阶段" in note for note in result.notes)
    assert any("shrinkage" in note for note in result.notes)


def test_每人结果都带拟合优度():
    result = fit_population_pd(_subjects(), config=PdConfig(hill=False))
    assert all("r2" in item and item["r2"] > 0.5 for item in result.per_subject)
    assert len(result.per_subject) == result.n_used
