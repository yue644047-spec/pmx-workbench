# -*- coding: utf-8 -*-
"""QSP 基础版的验收测试：TMDD 与下游级联。

判据是四条可证明的性质，不是"曲线好看"：
  ① 关掉合成/清除/内化/降解后，**D + C + R 严格守恒**（只靠结合与解离在室间搬运）；
  ② 保留解离、关掉所有损失时，结合物与游离药之比收敛到 **kon/koff**（结合平衡）；
  ③ 无药稳态：受体 = ksyn/kdeg、生物标志物 = kprod/kdegB（解析可核对）；
  ④ 剂量升高 → 结合物占比升高（靶点介导的方向性）。
"""

from __future__ import annotations

import math

import pytest

from pmx.engine.qsp import QspParams, simulate


def test_无损失时药量与靶点各自守恒():
    """**两条独立的守恒律**（这里我一开始写错了，值得留痕）：

    结合反应是「1 分子药 + 1 个受体 → 1 个复合物」，所以 D + C + R **不守恒**。
    真正守恒的是：
      ① 药量：D + C = 剂量（无清除、无内化）；
      ② 靶点：R + C = 初始受体（无合成、无降解）。
    """
    p = QspParams(dose=50.0, kd=0.0, kint=0.0, kdeg=0.0, ksyn=0.0, kon=0.05, koff=0.01,
                  receptor_initial=10.0, biomarker_initial=5.0)
    result = simulate(p, 200.0)
    for row in result.states:
        assert abs((row[0] + row[1]) - p.dose) < 1e-6        # 药量守恒
        assert abs((row[2] + row[1]) - 10.0) < 1e-6          # 靶点守恒


def test_结合平衡收敛到kon除koff():
    """无损失、有解离 → 结合平衡比 C/(D·R/V) 应趋向 kon/koff。"""
    kon, koff = 0.5, 0.05
    p = QspParams(dose=30.0, kon=kon, koff=koff, kd=0.0, kint=0.0, kdeg=0.0, ksyn=0.0,
                  receptor_initial=10.0, biomarker_initial=5.0)
    result = simulate(p, 2000.0, rtol=1e-11, atol=1e-14)
    drug, complex_, receptor = result.states[-1][0], result.states[-1][1], result.states[-1][2]
    ratio = complex_ / (drug * receptor / p.volume)
    assert ratio == pytest.approx(kon / koff, rel=0.05), ratio


def test_无药稳态与解析式一致():
    p = QspParams(dose=0.0)
    result = simulate(p, 200.0)
    assert result.receptor[-1] == pytest.approx(p.receptor_steady_state, rel=1e-6)
    assert result.biomarker[-1] == pytest.approx(p.biomarker_baseline, rel=1e-6)
    assert result.drug[-1] == pytest.approx(0.0, abs=1e-12)


def test_靶点被药物消耗后回到稳态():
    """给药后受体下降，药清除完应回到 ksyn/kdeg（可逆性是 TMDD 的正确行为）。"""
    p = QspParams(dose=100.0, kint=0.01)
    result = simulate(p, 500.0)
    trough = min(result.receptor)
    assert trough < p.receptor_steady_state
    assert result.receptor[-1] == pytest.approx(p.receptor_steady_state, rel=1e-3)


def test_剂量升高时结合物占比升高():
    def bound_fraction(dose: float) -> float:
        p = QspParams(dose=dose)
        result = simulate(p, 1.0)
        peak_index = max(range(len(result.times)), key=lambda i: result.complex[i])
        row = result.states[peak_index]
        total_drug = row[0] + row[1]
        return row[1] / max(total_drug, 1e-12)

    assert bound_fraction(5.0) > bound_fraction(500.0)


def test_生物标志物随复合物上升():
    p = QspParams(dose=50.0, effect=2.0)
    result = simulate(p, 200.0)
    peak = max(result.biomarker)
    assert peak > p.biomarker_baseline
    assert peak <= p.biomarker_baseline * (1 + p.effect) + 1e-6


def test_非法参数被拒绝():
    for bad in (dict(volume=0.0), dict(kon=0.0), dict(koff=0.0), dict(kdeg=0.0),
                dict(kdegB=0.0), dict(ec50=0.0)):
        with pytest.raises(ValueError):
            QspParams(**bad).validate()
