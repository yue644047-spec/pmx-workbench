# -*- coding: utf-8 -*-
"""PBPK 基础版的验收测试。

判据不是"能跑出曲线"，而是三条可证明的性质：
  1. 零清除时**质量严格守恒**（各室药量之和恒定 = 剂量）；
  2. 去掉所有组织后退化为**单室解析解**（可与闭式公式逐点比对）；
  3. 稳态分布容积等于定义式 V_central + Σ Kp·V_tissue。
"""

from __future__ import annotations

import math

import pytest

from pmx.engine.pbpk import PbpkParams, Tissue, simulate, steady_state_volume

TISSUES = (Tissue("liver", 1.8, 1.5, 2.0), Tissue("kidney", 0.3, 1.2, 1.2))


def params(**kwargs) -> PbpkParams:
    base = dict(central_volume=3.0, clearance=1.2, dose=100.0, tissues=TISSUES)
    base.update(kwargs)
    return PbpkParams(**base)


def test_零清除时质量严格守恒():
    result = simulate(params(clearance=0.0), 48.0)
    totals = [sum(row) for row in result.amounts]
    for total in totals:
        assert abs(total - 100.0) < 1e-6


def test_有清除时药量单调不增():
    result = simulate(params(), 48.0)
    totals = [sum(row) for row in result.amounts]
    for earlier, later in zip(totals, totals[1:]):
        assert later <= earlier + 1e-9


def test_无组织时退化为单室解析解():
    p = params(tissues=())
    result = simulate(p, 24.0, rtol=1e-10, atol=1e-14)
    k = p.clearance / p.central_volume
    for t, row in zip(result.times, result.amounts):
        expected = p.dose * math.exp(-k * t)
        assert abs(row[0] - expected) <= 1e-6 * p.dose


def test_稳态分布容积等于定义式():
    p = params()
    assert steady_state_volume(p) == pytest.approx(3.0 + 2.0 * 1.8 + 1.2 * 0.3)


def test_组织分配系数越大蓄积越多():
    """Kp 大 → 平衡时组织中药量占比更高（这是模型该有的方向性）。"""
    low = simulate(params(tissues=(Tissue("liver", 1.8, 1.5, 0.5),)), 6.0)
    high = simulate(params(tissues=(Tissue("liver", 1.8, 1.5, 5.0),)), 6.0)
    low_ratio = low.amounts[-1][1] / sum(low.amounts[-1])
    high_ratio = high.amounts[-1][1] / sum(high.amounts[-1])
    assert high_ratio > low_ratio


def test_口服给药先升后降():
    result = simulate(params(route="oral", ka=1.5), 24.0)
    central = [row[1] for row in result.amounts]     # 口服时状态 0 是吸收室
    peak = max(central)
    assert central[0] == pytest.approx(0.0, abs=1e-9)
    assert peak > central[-1]


def test_非法参数被拒绝():
    for bad in (dict(central_volume=0.0), dict(clearance=-1.0), dict(dose=0.0),
                dict(route="im")):
        with pytest.raises(ValueError):
            params(**bad).validate()
    with pytest.raises(ValueError):
        params(tissues=(Tissue("liver", 0.0, 1.0, 1.0),)).validate()
