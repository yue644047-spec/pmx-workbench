# -*- coding: utf-8 -*-
"""NLME 诊断端点的验收：一次调用同时拿到区间与预测检查。

判据：端点能跑出 bootstrap 区间与 VPC 覆盖，且**次数上限生效**
（诊断要重算很多次，不限次等于给自己留一个 CPU 后门）。
"""

from __future__ import annotations

import math
import random

from pmx.ana.nlme import KERNEL_ACTIVE
from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
DOSE = 300.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 8.0]


def _subjects(n: int = 8) -> list[dict]:
    rng = random.Random(5)
    out = []
    for _ in range(n):
        cl_i = 3.0 * math.exp(rng.gauss(0.0, 0.15))
        ke, ka, v = cl_i / 30.0, 1.5, 30.0
        scale = DOSE * ka / (v * (ka - ke))
        obs = [max(scale * (math.exp(-ke * t) - math.exp(-ka * t)) * (1 + rng.gauss(0.0, 0.08)), 0.0)
               for t in TIMES]
        out.append({"times": list(TIMES), "obs": obs, "dose": DOSE})
    return out


def test_诊断接口返回区间与VPC(client):
    if not KERNEL_ACTIVE:
        import pytest
        pytest.skip("NLME 只有 C++ 内核，未构建则跳过")
    response = client.post(f"{BASE}/ana/nlme/diagnostics", headers={"X-User-Id": "admin"},
                           json={"subjects": _subjects(),
                                 "config": {"dose": DOSE, "omega_cl": 0.15, "sigma_prop": 0.08},
                                 "bootstrap": {"replicates": 20, "seed": 3},
                                 "vpc": {"n_sim": 60, "seed": 3}})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    low, high = data["bootstrap"]["ci"]["CL"]
    assert low < high
    assert data["bootstrap"]["n_success"] > 0
    assert 0.0 <= data["vpc"]["overall_coverage"] <= 1.0
    assert data["vpc"]["bins"], "VPC 至少要有一个时间点"
    assert data["fit"]["estimated"] == ["CL", "V", "Ka"]
    # 一次调用同时给出标准误：报告要写「CL = x ± y」，没有它还得再调一次
    errors = data["standard_errors"]
    assert errors["available"] is True, errors.get("notes")
    assert errors["se"]["CL"] > 0
    assert 0.0 < errors["rse"]["CL"] < 100.0
    assert set(errors["se"]) == {"CL", "V", "Ka"}
    # 残差逐点返回：界面要能画「残差 vs 时间 / vs 预测」，只给汇总数字画不出来
    residuals = data["residuals"]
    assert residuals["available"] is True, residuals.get("notes")
    assert residuals["n_obs"] == 8 * len(TIMES)
    assert len(residuals["points"]) == residuals["n_obs"]
    assert set(residuals["points"][0]) >= {"time", "obs", "pred", "cwres"}
    assert abs(residuals["mean"]) < 0.5


def test_诊断次数被上限截断():
    """上限是纯函数，单独测，不必真跑 2000 次拟合。"""
    from pmx.ana.nlme_diagnostics import (MAX_BOOTSTRAP_REPLICATES, MAX_VPC_SIMULATIONS,
                                          clamp_bootstrap_replicates, clamp_vpc_simulations)

    assert clamp_bootstrap_replicates(99999) == MAX_BOOTSTRAP_REPLICATES
    assert clamp_vpc_simulations(99999) == MAX_VPC_SIMULATIONS
    assert clamp_bootstrap_replicates(1) == 10          # 太少也不行
    assert clamp_vpc_simulations(1) == 50
