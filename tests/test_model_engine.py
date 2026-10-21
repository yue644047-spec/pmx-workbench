# -*- coding: utf-8 -*-
"""房室模型模拟引擎的验收：不是「画出一条曲线」，而是与解析解逐点对齐。

覆盖：
  ① 一室静推：C = C0·e^(−kt)；
  ② 一室口服：Bateman 双指数；
  ③ 二室静推：双指数解析解（由微观常数推 α/β 与系数）；
  ④ 静脉输注：输注结束时的解析式与停止后的衰减；
  ⑤ 多次给药：与单次给药叠加结果一致（蓄积不是凭空来的）；
  ⑥ 效应室：ke0 小则效应峰值滞后；
  ⑦ 参数校验：未知字段、非法剂量、结束时间早于给药都要拒绝。
"""

from __future__ import annotations

import math

import pytest

from pmx.api.app import API_VERSION
from pmx.engine.model import Dose, ModelSpec, Regimen, simulate


def _grid(t_end: float, points: int = 241) -> list[float]:
    return [t_end * i / (points - 1) for i in range(points)]


def _at(result, t: float) -> float:
    index = min(range(len(result.times)), key=lambda i: abs(result.times[i] - t))
    return result.central[index]


# ---------------- ① 一室静推 ----------------

def test_一室静推与解析解一致():
    spec = ModelSpec(v1=35.0, cl=2.8)
    result = simulate(spec, Regimen(doses=(Dose(amount=300.0),), t_end=48.0, points=97))
    k = spec.cl / spec.v1
    for t, c in zip(result.times, result.central):
        assert c == pytest.approx(300.0 / 35.0 * math.exp(-k * t), rel=1e-4, abs=1e-9)
    assert result.cmax == pytest.approx(300.0 / 35.0, rel=1e-6)
    assert result.tmax == pytest.approx(0.0)


# ---------------- ② 一室口服 ----------------

def test_一室口服与Bateman方程一致():
    spec = ModelSpec(v1=30.0, cl=4.0, route="oral", ka=1.5)
    result = simulate(spec, Regimen(doses=(Dose(amount=200.0),), t_end=24.0, points=121))
    k = spec.cl / spec.v1
    for t, c in zip(result.times, result.central):
        expected = 200.0 / 30.0 * spec.ka / (spec.ka - k) * (math.exp(-k * t) - math.exp(-spec.ka * t))
        assert c == pytest.approx(expected, rel=1e-4, abs=1e-8)
    # 峰不是 0 时刻：口服有吸收过程
    assert result.tmax > 0


# ---------------- ③ 二室静推 ----------------

def test_二室静推与双指数解析解一致():
    v1, cl, v2, q, dose = 20.0, 1.6, 40.0, 2.0, 100.0
    spec = ModelSpec(v1=v1, cl=cl, compartments=2, v2=v2, q=q)
    result = simulate(spec, Regimen(doses=(Dose(amount=dose),), t_end=24.0, points=121))

    k10, k12, k21 = cl / v1, q / v1, q / v2
    total = k10 + k12 + k21
    alpha = 0.5 * (total + math.sqrt(total**2 - 4 * k10 * k21))
    beta = 0.5 * (total - math.sqrt(total**2 - 4 * k10 * k21))
    a = dose / v1 * (alpha - k21) / (alpha - beta)
    b = dose / v1 * (k21 - beta) / (alpha - beta)
    for t, c in zip(result.times, result.central):
        assert c == pytest.approx(a * math.exp(-alpha * t) + b * math.exp(-beta * t),
                                  rel=1e-4, abs=1e-9)


# ---------------- ④ 静脉输注 ----------------

def test_静脉输注与解析解一致():
    spec = ModelSpec(v1=20.0, cl=2.0, route="iv_infusion")
    dose = 200.0
    duration = 2.0
    result = simulate(spec, Regimen(doses=(Dose(amount=dose, duration=duration),),
                                    t_end=12.0, points=121))
    k = spec.cl / spec.v1
    during = lambda t: dose / duration / spec.v1 / k * (1 - math.exp(-k * t))
    for t in (0.5, 1.0, 2.0):
        assert _at(result, t) == pytest.approx(during(t), rel=1e-4)
    after = during(duration) * math.exp(-k * 4.0)
    assert _at(result, 6.0) == pytest.approx(after, rel=1e-4)


# ---------------- ⑤ 多次给药 ----------------

def test_多次给药等于单次给药叠加():
    spec = ModelSpec(v1=25.0, cl=2.5)
    doses = (Dose(amount=100.0, time=0.0), Dose(amount=100.0, time=12.0),
             Dose(amount=100.0, time=24.0))
    result = simulate(spec, Regimen(doses=doses, t_end=48.0, points=97))
    k = spec.cl / spec.v1
    single = lambda amount, t: amount / 25.0 * math.exp(-k * t)
    for t in (0.0, 6.0, 12.0, 18.0, 24.0, 36.0):
        elapsed = [t - d.time for d in doses if d.time <= t]
        expected = sum(single(d.amount, e) for d, e in zip(doses, elapsed))
        assert _at(result, t) == pytest.approx(expected, rel=1e-4, abs=1e-9)
    # 第三次给药后的峰值高于第一次
    assert max(result.central) > 100.0 / 25.0


# ---------------- ⑥ 效应室 ----------------

def test_效应室峰值滞后于血药峰值():
    spec = ModelSpec(v1=20.0, cl=2.0, ke0=0.2)
    result = simulate(spec, Regimen(doses=(Dose(amount=100.0),), t_end=24.0, points=241))
    blood_peak = result.times[result.central.index(max(result.central))]
    effect_peak = result.times[result.effect.index(max(result.effect))]
    assert effect_peak > blood_peak
    # 效应室浓度不会超过血药峰浓度
    assert max(result.effect) <= max(result.central) + 1e-9


# ---------------- ⑦ 校验与参数映射 ----------------

def test_非法输入被拒绝():
    with pytest.raises(ValueError, match="至少需要一个给药事件"):
        Regimen(doses=()).validate()
    with pytest.raises(ValueError, match="剂量必须为正"):
        Regimen(doses=(Dose(amount=0.0),)).validate()
    with pytest.raises(ValueError, match="结束时间必须晚于最后一次给药"):
        Regimen(doses=(Dose(amount=10.0, time=24.0),), t_end=24.0).validate()
    with pytest.raises(ValueError, match="二室模型必须给出正的 v2 与 q"):
        ModelSpec(v1=10.0, cl=1.0, compartments=2).validate()
    with pytest.raises(ValueError, match="口服途径的 ka 必须为正"):
        ModelSpec(v1=10.0, cl=1.0, route="oral").validate()


def test_未知模型参数不会被静默忽略():
    from pmx.engine.model import spec_from_params

    with pytest.raises(ValueError, match="未知模型参数"):
        spec_from_params({"v1": 10.0, "cl": 1.0, "clearance": 2.0})


# ---------------- 接口 ------------

def test_统一任务接口可跑模型模拟(client):
    payload = {
        "task_id": "model-api", "task_type": "模型模拟", "engine_ref": "model@1.0.0",
        "dataset_ref": "DS-X@1",
        "params": {"model": {"v1": 35.0, "cl": 2.8, "compartments": 2, "v2": 20.0, "q": 1.5},
                   "regimen": {"doses": [{"amount": 300.0}], "t_end": 24.0, "points": 25}},
    }
    response = client.post(f"{f'/api/{API_VERSION}'}/engine/tasks",
                           headers={"X-User-Id": "admin"}, json=payload)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "成功"
    params = data["parameters"]
    assert params["points"] == 25
    assert len(params["central"]) == 25
    assert params["cmax"] > 0
