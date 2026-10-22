# -*- coding: utf-8 -*-
"""给药方案比较与 Monte Carlo 的验收。

守三条：
  ① 解析快速路径必须与数值模拟逐点一致（否则后面几千次模拟都建立在错的曲线上）；
  ② 达标概率必须由目标区间算出来，且同种子可复现、零变异时等于确定性结果；
  ③ 非法输入要拒绝：二室、未知指标、区间颠倒、个体数超上限。
"""

from __future__ import annotations

import math

import pytest

from pmx.api.app import API_VERSION
from pmx.engine.model import Dose, ModelSpec, Regimen, simulate
from pmx.engine.simulation import (Target, Window, compare, metrics, monte_carlo,
                                   one_comp_curve, regimens_from_params,
                                   target_from_params, two_comp_curve)


def _regimen(doses, t_end=24.0, points=121):
    return Regimen(doses=tuple(doses), t_end=t_end, points=points)


# ---------------- ① 解析解 vs 数值解 ----------------

@pytest.mark.parametrize("spec,doses", [
    (ModelSpec(v1=35.0, cl=2.8), (Dose(amount=300.0),)),
    (ModelSpec(v1=30.0, cl=4.0, route="oral", ka=1.5), (Dose(amount=200.0),)),
    (ModelSpec(v1=30.0, cl=4.0, route="oral", ka=1.5, tlag=0.5),
     (Dose(amount=200.0, time=0.0), Dose(amount=200.0, time=12.0))),
    (ModelSpec(v1=20.0, cl=2.0, route="iv_infusion"),
     (Dose(amount=200.0, duration=2.0), Dose(amount=200.0, time=12.0, duration=2.0))),
])
def test_解析解与数值模拟一致(spec, doses):
    regimen = _regimen(doses)
    times, conc = one_comp_curve(spec, regimen)
    numeric = simulate(spec, regimen)
    assert times == numeric.times
    for fast, slow in zip(conc, numeric.central):
        assert fast == pytest.approx(slow, rel=1e-6, abs=1e-9)


def test_零级输注在k为零时退化为线性累积():
    spec = ModelSpec(v1=20.0, cl=0.0)
    times, conc = one_comp_curve(spec, _regimen((Dose(amount=100.0, duration=2.0),),
                                                t_end=4.0, points=41))
    assert conc[times.index(1.0)] == pytest.approx(100.0 / 2.0 / 20.0, rel=1e-9)
    assert conc[-1] == pytest.approx(100.0 / 20.0, rel=1e-9)


# ---------------- ② 方案比较 ----------------

def test_方案比较给出相对最优方案的暴露比例():
    spec = ModelSpec(v1=35.0, cl=2.8)
    rows = compare(spec, [
        ("300 mg qd", _regimen((Dose(amount=300.0),))),
        ("150 mg qd", _regimen((Dose(amount=150.0),))),
    ])
    assert [row["name"] for row in rows] == ["300 mg qd", "150 mg qd"]
    assert rows[0]["auc"] > rows[1]["auc"]
    assert rows[0]["auc_ratio_vs_best"] == pytest.approx(1.0)
    assert rows[1]["auc_ratio_vs_best"] == pytest.approx(0.5, rel=1e-6)
    assert rows[0]["cmax"] == pytest.approx(300.0 / 35.0, rel=1e-6)


# ---------------- ③ Monte Carlo ----------------

def test_同种子结果可复现且零变异等于确定性结果():
    spec = ModelSpec(v1=35.0, cl=2.8)
    regimen = _regimen((Dose(amount=300.0),))
    target = Target(metric="auc", minimum=50.0)
    first = monte_carlo(spec, regimen, subjects=50, seed=7, omega={"cl": 0.3},
                        target=target)
    second = monte_carlo(spec, regimen, subjects=50, seed=7, omega={"cl": 0.3},
                         target=target)
    assert first["pta"] == second["pta"]
    assert first["median"] == second["median"]

    fixed = monte_carlo(spec, regimen, subjects=20, seed=1, omega={}, target=target)
    reference = metrics(spec, regimen)
    assert fixed["median"]["auc"] == pytest.approx(reference["auc"], rel=1e-9)
    assert fixed["p05"]["auc"] == pytest.approx(reference["auc"], rel=1e-9)
    assert fixed["pta"] == 1.0


def test_达标概率随目标区间收紧而下降():
    spec = ModelSpec(v1=35.0, cl=2.8)
    regimen = _regimen((Dose(amount=300.0),))
    loose = monte_carlo(spec, regimen, subjects=200, seed=3, omega={"cl": 0.3},
                        target=Target(metric="auc", minimum=0.0))
    narrow = monte_carlo(spec, regimen, subjects=200, seed=3, omega={"cl": 0.3},
                         target=Target(metric="auc", minimum=0.0, maximum=150.0))
    assert loose["pta"] == 1.0
    assert narrow["pta"] < 1.0


def test_变异让区间有宽度():
    spec = ModelSpec(v1=35.0, cl=2.8)
    regimen = _regimen((Dose(amount=300.0),))
    result = monte_carlo(spec, regimen, subjects=300, seed=11,
                         omega={"cl": 0.3, "v1": 0.2},
                         target=Target(metric="cmax", minimum=0.0))
    assert result["p05"]["cmax"] < result["median"]["cmax"] < result["p95"]["cmax"]


def test_非法输入被拒绝():
    spec = ModelSpec(v1=35.0, cl=2.8)
    regimen = _regimen((Dose(amount=300.0),))
    with pytest.raises(ValueError, match="未知达标指标"):
        Target(metric="half_life", minimum=1.0).validate()
    with pytest.raises(ValueError, match="下限不能大于上限"):
        Target(metric="auc", minimum=10.0, maximum=1.0).validate()
    with pytest.raises(ValueError, match="至少要给出下限或上限"):
        Target(metric="auc").validate()
    with pytest.raises(ValueError, match="不支持的个体间变异参数"):
        monte_carlo(spec, regimen, subjects=10, seed=1, omega={"ka": 0.1},
                    target=Target(metric="auc", minimum=0.0))
    with pytest.raises(ValueError, match="个体数须在"):
        monte_carlo(spec, regimen, subjects=0, seed=1, omega={},
                    target=Target(metric="auc", minimum=0.0))
    with pytest.raises(ValueError, match="二室口服"):
        monte_carlo(ModelSpec(v1=20.0, cl=1.0, compartments=2, v2=20.0, q=1.0,
                              route="oral", ka=1.5),
                    regimen, subjects=10, seed=1, omega={},
                    target=Target(metric="auc", minimum=0.0))


def test_方案参数解析支持缺省名称与结束时间():
    rows = regimens_from_params([{"doses": [{"amount": 100.0}]},
                                 {"name": "B 方案", "doses": [{"amount": 200.0}],
                                  "t_end": 12.0, "points": 25}])
    assert rows[0][0] == "方案1"
    assert rows[1][0] == "B 方案"
    assert rows[1][1].t_end == 12.0 and rows[1][1].points == 25


# ---------------- ④ 接口 ----------------

def test_接口能比较多个方案并给达标概率(client):
    payload = {
        "task_id": "model-compare", "task_type": "模型模拟",
        "engine_ref": "model@1.0.0", "dataset_ref": "DS-X@1",
        "params": {
            "model": {"v1": 35.0, "cl": 2.8},
            "regimens": [
                {"name": "300 qd", "doses": [{"amount": 300.0}], "t_end": 24.0,
                 "points": 25},
                {"name": "150 qd", "doses": [{"amount": 150.0}], "t_end": 24.0,
                 "points": 25},
            ],
            "simulation": {"subjects": 60, "seed": 5, "omega": {"cl": 0.3},
                           "target": {"metric": "auc", "min": 100.0, "max": 500.0}},
        },
    }
    response = client.post(f"{f'/api/{API_VERSION}'}/engine/tasks",
                           headers={"X-User-Id": "admin"}, json=payload)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "成功"
    regimens = data["parameters"]["regimens"]
    assert len(regimens) == 2
    assert regimens[0]["auc"] > regimens[1]["auc"]
    for row in regimens:
        simulation = row["simulation"]
        assert 0.0 <= simulation["pta"] <= 1.0
        assert simulation["p05"]["auc"] <= simulation["median"]["auc"]
        assert simulation["median"]["auc"] <= simulation["p95"]["auc"]

# ---------------- 二室与时间在窗内比例 ----------------

@pytest.mark.parametrize("route,doses", [
    ("iv_bolus", (Dose(amount=300.0),)),
    ("iv_bolus", (Dose(amount=200.0), Dose(amount=200.0, time=12.0))),
    ("iv_infusion", (Dose(amount=300.0, duration=2.0),
                     Dose(amount=300.0, time=12.0, duration=2.0))),
])
def test_二室解析解与数值模拟一致(route, doses):
    spec = ModelSpec(v1=20.0, cl=2.0, compartments=2, v2=20.0, q=3.0, route=route)
    regimen = _regimen(doses, t_end=24.0, points=121)
    times, conc = two_comp_curve(spec, regimen)
    numeric = simulate(spec, regimen)
    assert times == numeric.times
    for fast, slow in zip(conc, numeric.central):
        assert fast == pytest.approx(slow, rel=2e-4, abs=1e-7)


def test_二室口服没有解析解():
    spec = ModelSpec(v1=20.0, cl=2.0, compartments=2, v2=20.0, q=3.0,
                     route="oral", ka=1.5)
    with pytest.raises(ValueError, match="二室口服"):
        two_comp_curve(spec, _regimen((Dose(amount=200.0),)))


def test_二室也能做方案比较与蒙特卡洛():
    spec = ModelSpec(v1=20.0, cl=2.0, compartments=2, v2=20.0, q=3.0)
    rows = compare(spec, [("A", _regimen((Dose(amount=300.0),), t_end=24.0, points=25)),
                          ("B", _regimen((Dose(amount=150.0),), t_end=24.0, points=25))])
    assert rows[0]["auc"] > rows[1]["auc"]
    result = monte_carlo(spec, _regimen((Dose(amount=300.0),), t_end=24.0, points=25),
                         subjects=30, seed=4, omega={"cl": 0.2},
                         target=Target(metric="auc", minimum=0.0))
    assert result["median"]["auc"] > 0
    assert result["pta"] == 1.0


def test_时间在窗内比例覆盖全窗与窗外():
    spec = ModelSpec(v1=35.0, cl=2.8)
    regimen = _regimen((Dose(amount=300.0),))
    assert metrics(spec, regimen, Window(0.0, 1e9))["t_in_range"] == 1.0
    assert metrics(spec, regimen, Window(100.0, 200.0))["t_in_range"] == 0.0


def test_时间在窗内比例介于零到一():
    spec = ModelSpec(v1=35.0, cl=2.8)
    regimen = _regimen((Dose(amount=300.0),))
    share = metrics(spec, regimen, Window(1.0, 5.0))["t_in_range"]
    assert 0.0 < share < 1.0


def test_时间比例的达标概率需要浓度窗():
    spec = ModelSpec(v1=35.0, cl=2.8)
    regimen = _regimen((Dose(amount=300.0),))
    with pytest.raises(ValueError, match="必须给出浓度窗"):
        monte_carlo(spec, regimen, subjects=10, seed=1, omega={},
                    target=Target(metric="t_in_range", minimum=0.5))
    with pytest.raises(ValueError, match="浓度窗上限必须大于下限"):
        Window(5.0, 1.0).validate()

    result = monte_carlo(spec, regimen, subjects=40, seed=2, omega={"cl": 0.3},
                         target=Target(metric="t_in_range", minimum=0.3),
                         window=Window(1.0, 10.0))
    assert "t_in_range" in result["median"]
    assert 0.0 <= result["pta"] <= 1.0
    assert result["window"] == {"min": 1.0, "max": 10.0}


def test_接口支持二室与时间比例(client):
    payload = {
        "task_id": "model-two-comp", "task_type": "模型模拟",
        "engine_ref": "model@1.0.0", "dataset_ref": "DS-X@1",
        "params": {
            "model": {"v1": 20.0, "cl": 2.0, "compartments": 2, "v2": 20.0, "q": 3.0},
            "regimens": [
                {"name": "A", "doses": [{"amount": 300.0}], "t_end": 24.0, "points": 25},
                {"name": "B", "doses": [{"amount": 150.0}], "t_end": 24.0, "points": 25},
            ],
            "simulation": {"subjects": 20, "seed": 5, "omega": {"cl": 0.2},
                           "window": {"min": 1.0, "max": 10.0},
                           "target": {"metric": "t_in_range", "min": 0.3}},
        },
    }
    response = client.post(f"{f'/api/{API_VERSION}'}/engine/tasks",
                           headers={"X-User-Id": "admin"}, json=payload)
    assert response.status_code == 200, response.text
    data = response.json()["data"]["parameters"]
    assert data, response.text
    assert data["model"]["compartments"] == 2
    assert data["window"] == {"min": 1.0, "max": 10.0}
    for row in data["regimens"]:
        assert 0.0 <= row["t_in_range"] <= 1.0
        assert 0.0 <= row["simulation"]["pta"] <= 1.0
        assert "t_in_range" in row["simulation"]["median"]
