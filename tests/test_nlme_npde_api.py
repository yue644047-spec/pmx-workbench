# -*- coding: utf-8 -*-
"""NPDE 端点的验收：返回分布统计、逐点分数，模拟次数受上限约束。"""

from __future__ import annotations

import math
import random

from pmx.ana.nlme import KERNEL_ACTIVE
from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
CL, V, KA, DOSE = 3.0, 30.0, 1.5, 300.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 8.0]


def _subjects(n: int = 8) -> list[dict]:
    rng = random.Random(11)
    out = []
    for _ in range(n):
        cl_i = CL * math.exp(rng.gauss(0.0, math.sqrt(0.15)))
        ke = cl_i / V
        scale = DOSE * KA / (V * (KA - ke))
        obs = [max(scale * (math.exp(-ke * t) - math.exp(-KA * t))
                   * (1 + rng.gauss(0.0, 0.08)), 0.0) for t in TIMES]
        out.append({"times": list(TIMES), "obs": obs, "dose": DOSE})
    return out


def _payload(**overrides) -> dict:
    body = {"subjects": _subjects(),
            "config": {"dose": DOSE, "omega_cl": 0.15, "sigma_prop": 0.08},
            "n_sim": 80, "seed": 5}
    body.update(overrides)
    return body


def test_接口返回逐点NPDE与分布统计(client):
    if not KERNEL_ACTIVE:
        import pytest
        pytest.skip("NLME 只有 C++ 内核，未构建则跳过")
    response = client.post(f"{BASE}/ana/nlme/npde", headers={"X-User-Id": "admin"},
                           json=_payload())
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["n_obs"] == 8 * len(TIMES)
    assert len(data["points"]) == data["n_obs"]
    assert set(data["points"][0]) == {"subject", "time", "obs", "pred", "pd", "npde"}
    assert abs(data["mean"]) < 0.5
    assert abs(data["within_subject_correlation"]) < 0.3
    assert data["n_sim"] == 80


def test_模拟次数被下限抬起(client):
    if not KERNEL_ACTIVE:
        import pytest
        pytest.skip("NLME 只有 C++ 内核，未构建则跳过")
    response = client.post(f"{BASE}/ana/nlme/npde", headers={"X-User-Id": "admin"},
                           json=_payload(n_sim=10))
    assert response.status_code == 200, response.text
    assert response.json()["data"]["n_sim"] == 50


def test_空受试者返回业务错误(client):
    if not KERNEL_ACTIVE:
        import pytest
        pytest.skip("NLME 只有 C++ 内核，未构建则跳过")
    response = client.post(f"{BASE}/ana/nlme/npde", headers={"X-User-Id": "admin"},
                           json=_payload(subjects=[]))
    assert response.status_code == 409
    assert response.json()["code"] == "COMMON.BUSINESS_RULE"


def test_需要认证(client):
    assert client.post(f"{BASE}/ana/nlme/npde", json=_payload()).status_code == 401
