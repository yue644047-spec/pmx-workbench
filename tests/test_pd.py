# -*- coding: utf-8 -*-
"""PK-PD 直接效应拟合的验收。

判据：

1. 用已知真值造数据，能把它找回来（这是唯一算得上的验收）。
2. 抑制型和激动型不能混：符号错了会给出另一条曲线。
3. 数据不足、浓度非法、点数太少 → 拒绝，不硬拟。
4. 浓度范围不够时必须给出「EC50 可能估不准」这类提示，而不是安静地报一个数。
"""

from __future__ import annotations

import math
import random

import pytest

from pmx.ana.pd import PdConfig, fit_pd


def _data(e0=10.0, emax=40.0, ec50=2.0, hill=1.0, noise=0.02, seed=11, model="emax"):
    rng = random.Random(seed)
    concentrations = [0.2, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0]
    effects = []
    for c in concentrations:
        ratio = c ** hill / (ec50 ** hill + c ** hill)
        value = e0 + (emax if model == "emax" else -emax) * ratio
        effects.append(value * (1 + rng.gauss(0, noise)))
    return concentrations, effects


def test_激动型能找回真值():
    concentrations, effects = _data()
    fit = fit_pd(concentrations, effects, config=PdConfig(hill=False))
    assert fit.converged
    assert fit.e0 == pytest.approx(10.0, rel=0.10)
    assert fit.emax == pytest.approx(40.0, rel=0.10)
    assert fit.ec50 == pytest.approx(2.0, rel=0.15)
    assert fit.r2 > 0.98
    assert not fit.notes


def test_抑制型方向不能反():
    concentrations, effects = _data(model="inhibitory")
    fit = fit_pd(concentrations, effects, config=PdConfig(model="inhibitory"))
    assert fit.converged
    assert fit.emax > 0                      # 降幅用正数表示
    assert fit.ec50 == pytest.approx(2.0, rel=0.2)
    assert fit.predict(concentrations[0]) > fit.predict(concentrations[-1])


def test_Hill系数可估():
    concentrations, effects = _data(hill=2.0, noise=0.01)
    fit = fit_pd(concentrations, effects)
    assert fit.hill == pytest.approx(2.0, rel=0.4)
    assert fit.r2 > 0.98


def test_浓度范围不够时给出提示():
    """最高浓度还没到 EC50 的两倍：平台没露出来，EC50 不可信。"""
    concentrations = [0.05, 0.1, 0.2, 0.3, 0.4]
    effects = [10 + 40 * c / (2.0 + c) for c in concentrations]
    fit = fit_pd(concentrations, effects, config=PdConfig(hill=False))
    assert any("EC50" in note for note in fit.notes)


def test_非法输入被拒绝():
    with pytest.raises(ValueError):
        fit_pd([1.0, 2.0, 3.0], [1.0, 2.0, 3.0])
    with pytest.raises(ValueError):
        fit_pd([1.0, 2.0, 3.0, 4.0], [1.0, 2.0])
    with pytest.raises(ValueError):
        fit_pd([-1.0, 2.0, 3.0, 4.0], [1.0, 2.0, 3.0, 4.0])
    with pytest.raises(ValueError):
        fit_pd([0.0, 0.0, 0.0, 0.0], [1.0, 2.0, 3.0, 4.0])
    with pytest.raises(ValueError):
        PdConfig(model="unknown").validate()


def test_同样输入给同样结果():
    concentrations, effects = _data()
    first = fit_pd(concentrations, effects, config=PdConfig(hill=False))
    second = fit_pd(concentrations, effects, config=PdConfig(hill=False))
    assert (first.e0, first.emax, first.ec50) == pytest.approx(
        (second.e0, second.emax, second.ec50))
