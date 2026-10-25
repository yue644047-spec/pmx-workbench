# -*- coding: utf-8 -*-
"""多维个体间变异（CL / V / Ka）的验收。

判据：

1. **退化一致性**：把 ω_V、ω_Ka 设成 0，多维目标必须与单维目标逐位相同。
   这条最重要——它证明三维实现没有偷改口径，只是把一维向量化了。
2. **恢复性**：给 V、Ka 加个体间变异造数据，三个典型值都要能找回来。
3. **个体估计方向**：V 偏大的受试者，η_V 要为正（EBE 不能是摆设）。
4. 非法配置（负 ω、全零 ω）直接拒绝。
"""

from __future__ import annotations

import math
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engines" / "core" / "build"))

pmx_core = pytest.importorskip("pmx_core", reason="C++ 内核未构建：先跑 engines/core/build.py")

from pmx.ana.nlme import (NlmeIivConfig, fit_clvka_iiv,  # noqa: E402
                          nlme_multi_ebe)

TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 8.0]
TRUE_CL, TRUE_V, TRUE_KA = 3.0, 30.0, 1.5


def _observations(cl: float, v: float, ka: float, dose: float = 300.0) -> list[float]:
    ke = cl / v
    scale = dose * ka / (v * (ka - ke))
    return [scale * (math.exp(-ke * t) - math.exp(-ka * t)) for t in TIMES]


def _simulate(n: int = 10, seed: int = 21) -> list[dict]:
    rng = random.Random(seed)
    subjects = []
    for _ in range(n):
        cl = TRUE_CL * math.exp(rng.gauss(0, 0.3))
        v = TRUE_V * math.exp(rng.gauss(0, 0.2))
        ka = TRUE_KA * math.exp(rng.gauss(0, 0.15))
        obs = [value * (1 + rng.gauss(0, 0.05))
               for value in _observations(cl, v, ka)]
        subjects.append({"times": TIMES, "obs": obs, "dose": 300.0, "route": "oral"})
    return subjects


def test_退化为单维时目标函数完全一致():
    obs = _observations(TRUE_CL, TRUE_V, TRUE_KA)
    eta = 0.2
    single = pmx_core.nlme_subject_objective(
        times=TIMES, obs=obs, dose=300.0, route="oral", cl=TRUE_CL, v=TRUE_V,
        ka=TRUE_KA, sigma_prop=0.1, sigma_add=0.0, omega_cl=0.1, eta=eta, laplace=False)
    multi = pmx_core.nlme_multi_objective(
        times=TIMES, obs=obs, dose=300.0, route="oral", cl=TRUE_CL, v=TRUE_V,
        ka=TRUE_KA, sigma_prop=0.1, sigma_add=0.0, omega_cl=0.1, omega_v=0.0,
        omega_ka=0.0, eta_cl=eta, laplace=False)
    assert multi == pytest.approx(single, rel=1e-12)


def test_三维变异下三个参数都能恢复():
    fit = fit_clvka_iiv(_simulate(),
                        NlmeIivConfig(dose=300.0, omega_cl=0.09, omega_v=0.04,
                                      omega_ka=0.0225))
    assert fit.converged
    assert fit.cl == pytest.approx(TRUE_CL, rel=0.15)
    assert fit.v == pytest.approx(TRUE_V, rel=0.15)
    assert fit.ka == pytest.approx(TRUE_KA, rel=0.15)
    assert any("个体间变异" in note for note in fit.notes)


def test_个体估计方向正确():
    """把 V 放大 1.5 倍的人，η_V 应该为正。"""
    high_v = _observations(TRUE_CL, TRUE_V * 1.5, TRUE_KA)
    base = nlme_multi_ebe(times=TIMES, obs=_observations(TRUE_CL, TRUE_V, TRUE_KA),
                          dose=300.0, route="oral", cl=TRUE_CL, v=TRUE_V, ka=TRUE_KA,
                          sigma_prop=0.1, omega_cl=0.09, omega_v=0.09, omega_ka=0.02)
    shifted = nlme_multi_ebe(times=TIMES, obs=high_v, dose=300.0, route="oral",
                             cl=TRUE_CL, v=TRUE_V, ka=TRUE_KA, sigma_prop=0.1,
                             omega_cl=0.09, omega_v=0.09, omega_ka=0.02)
    assert shifted["eta_v"] > 0
    assert abs(shifted["eta_v"]) > abs(base["eta_v"])
    assert shifted["converged"] and base["converged"]


def test_非法配置被拒绝():
    with pytest.raises(ValueError):
        NlmeIivConfig(dose=300.0, omega_cl=-0.1).validate()
    with pytest.raises(ValueError):
        NlmeIivConfig(dose=300.0, omega_cl=0.0, omega_v=0.0, omega_ka=0.0).validate()
    with pytest.raises(ValueError):
        NlmeIivConfig(dose=-1.0).validate()
    with pytest.raises(ValueError):
        NlmeIivConfig(dose=300.0, sigma_prop=0.0, sigma_add=0.0).validate()


def test_数据充足时不给不可辨识提示():
    fit = fit_clvka_iiv(_simulate(), NlmeIivConfig(dose=300.0, omega_cl=0.09,
                                                   omega_v=0.04, omega_ka=0.0225,
                                                   init_cl=3.0, init_v=30.0, init_ka=1.5))
    assert not any("不可辨识" in note for note in fit.notes)


def test_茶碱真实数据上会提示Ka不可辨识():
    """真实数据是最好的反例：打开 V/Ka 随机效应后 Ka 从 2.07 掉到 1.41。"""
    import csv
    import statistics

    root = Path(__file__).resolve().parents[1]
    rows = [row for row in csv.DictReader(
        open(root / "docs/验证数据/theophylline.csv", encoding="utf-8"))
        if abs(float(row["Time"])) > 1e-9]
    grouped: dict[str, dict] = {}
    for row in rows:
        subject = grouped.setdefault(row["Subject"], {
            "times": [], "obs": [], "route": "oral",
            "dose": float(row["Dose"]) * float(row["Wt"])})
        subject["times"].append(float(row["Time"]))
        subject["obs"].append(float(row["conc"]))
    subjects = list(grouped.values())
    fit = fit_clvka_iiv(subjects, NlmeIivConfig(
        dose=statistics.mean(item["dose"] for item in subjects), omega_cl=0.1,
        omega_v=0.05, omega_ka=0.05, init_cl=2.7, init_v=33.0, init_ka=1.5))
    assert any("不可辨识" in note for note in fit.notes), fit.notes


def test_注册表支持iiv分支():
    from pmx.engine.contracts import TaskSpec
    from pmx.engine.registry import default_registry

    result = default_registry().dispatch(TaskSpec(
        task_id="iiv", task_type="NLME", engine_ref="nlme@1.0.0", dataset_ref="adhoc",
        params={"fit": "clvka_iiv", "subjects": _simulate(8),
                "config": {"dose": 300.0, "route": "oral", "omega_cl": 0.09,
                            "omega_v": 0.04, "omega_ka": 0.0225,
                            "init_cl": 3.0, "init_v": 30.0, "init_ka": 1.5}}))
    assert result.status == "成功"
    assert {"cl", "v", "ka"} <= set(result.parameters)
