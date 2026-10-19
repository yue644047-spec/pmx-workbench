# -*- coding: utf-8 -*-
"""PBBM 基础版的验收测试。

判据是四条可证明的性质，不是"曲线看着像":
  ① 质量守恒在**导数层**成立（各状态导数之和 = 0），且任意时刻"系统内 + 损失汇 = 剂量"；
  ② 溶解充分 + 渗透高 + 无首过时，Fa 接近 1；
  ③ **剂量数效应**：溶解度受限时，剂量越大 Fa 越低（PBBM 的核心机理）；
  ④ 渗透系数为 0 时 Fa = 0。
"""

from __future__ import annotations

import pytest

from pmx.engine.pbbm import PbmmParams, simulate, _build_rhs


def params(**kwargs) -> PbmmParams:
    base = dict(dose=100.0, solubility=50.0, dissolution_rate=2.0, precipitation_rate=0.1,
                permeability=5.0, clearance=0.0, central_volume=10.0)
    base.update(kwargs)
    return PbmmParams(**base)


def test_导数层质量守恒():
    p = params(clearance=0.5, hepatic_clint=2.0)
    rhs = _build_rhs(p)
    states = [
        [100.0] + [0.0] * (2 * len(p.segments) + 2),
        [10.0, 30.0, 20.0, 5.0, 15.0, 0.0, 20.0, 0.0, 0.0],
        [0.0, 0.0, 40.0, 10.0, 0.0, 0.0, 50.0, 0.0, 0.0],
    ]
    for y in states:
        assert abs(sum(rhs(0.0, y))) < 1e-9


def test_任意时刻系统内加损失等于剂量():
    result = simulate(params(clearance=0.5, hepatic_clint=2.0), 48.0)
    for index in (0, len(result.times) // 2, -1):
        assert result.total_accounted(index) == pytest.approx(100.0, abs=1e-6)


def test_完全溶解且高渗透时Fa接近1():
    p = params(solubility=10000.0, dissolution_rate=100.0, permeability=100.0,
               segments=(pbmm_segment("gut", 0.5, 0.0, 1.0),))
    result = simulate(p, 72.0)
    assert result.fraction_absorbed() > 0.99


def test_剂量数效应_剂量越大Fa越低():
    # 让溶解度成为限速环节：溶出快、渗透慢、溶解度低
    low = simulate(params(dose=10.0, solubility=1.0, dissolution_rate=10.0,
                          permeability=0.02), 48.0)
    high = simulate(params(dose=1000.0, solubility=1.0, dissolution_rate=10.0,
                           permeability=0.02), 48.0)
    assert high.fraction_absorbed() < low.fraction_absorbed()


def test_渗透为零时Fa为零():
    result = simulate(params(permeability=0.0), 48.0)
    assert result.fraction_absorbed() == pytest.approx(0.0, abs=1e-9)


def test_中央室先升后降():
    result = simulate(params(clearance=2.0), 48.0)
    central = result.central
    peak_index = central.index(max(central))
    assert peak_index > 0
    assert central[-1] < central[peak_index]


def test_首过降低进入体循环的比例():
    without = simulate(params(clearance=0.0, hepatic_clint=0.0), 48.0)
    with_first_pass = simulate(params(clearance=0.0, hepatic_clint=500.0), 48.0)
    assert with_first_pass.central[-1] < without.central[-1]


def test_非法参数被拒绝():
    for bad in (dict(dose=0.0), dict(solubility=0.0), dict(dissolution_rate=-1.0),
                dict(permeability=-1.0), dict(central_volume=0.0), dict(segments=())):
        with pytest.raises(ValueError):
            params(**bad).validate()


from pmx.engine.pbbm import Segment as pbmm_segment  # noqa: E402
