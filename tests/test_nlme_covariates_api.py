# -*- coding: utf-8 -*-
"""协变量筛查端点的验收：能排序、能给判据、缺候选时给业务提示。"""

from __future__ import annotations

import math
import random

from pmx.ana.nlme import KERNEL_ACTIVE
from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
CL, V, KA, DOSE = 3.0, 30.0, 1.5, 300.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]


def _subjects(with_covariates: bool = True) -> list[dict]:
    rng = random.Random(7)
    out = []
    for _ in range(12):
        weight = rng.uniform(45.0, 110.0)
        cl_i = CL * math.exp(rng.gauss(0.0, math.sqrt(0.05))) * (weight / 70.0) ** 2.0
        ke = cl_i / V
        scale = DOSE * KA / (V * (KA - ke))
        obs = [max(scale * (math.exp(-ke * t) - math.exp(-KA * t))
                   * (1 + rng.gauss(0.0, 0.05)), 0.0) for t in TIMES]
        subject = {"times": list(TIMES), "obs": obs, "dose": DOSE}
        if with_covariates:
            subject["covariates"] = {"WT": weight, "NOISE": rng.uniform(0.0, 1.0)}
        out.append(subject)
    return out


def _payload(**overrides) -> dict:
    body = {"subjects": _subjects(),
            "config": {"dose": DOSE, "omega_cl": 0.05, "sigma_prop": 0.05}}
    body.update(overrides)
    return body


def test_筛查接口返回排序后的候选(client):
    if not KERNEL_ACTIVE:
        import pytest
        pytest.skip("NLME 只有 C++ 内核，未构建则跳过")
    response = client.post(f"{BASE}/ana/nlme/covariates", headers={"X-User-Id": "admin"},
                           json=_payload())
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    names = [item["name"] for item in data["candidates"]]
    assert names == ["WT", "NOISE"], names
    wt = data["candidates"][0]
    assert wt["significant"] is True
    assert wt["direction"] == "协变量越大 CL 越高"
    assert 1.0 <= wt["exponent"] <= 2.6
    # 无关候选是否"恰好"显著取决于这份抽样的运气，这里只锁「排序」这条硬性质：
    # 真实效应的降幅必须明显压过噪声候选（12 人时 p 值本身会抖）
    assert wt["delta_ofv"] > data["candidates"][1]["delta_ofv"] * 5
    assert data["notes"] and any("one-at-a-time" in note for note in data["notes"])


def test_指定候选时只算这些(client):
    if not KERNEL_ACTIVE:
        import pytest
        pytest.skip("NLME 只有 C++ 内核，未构建则跳过")
    response = client.post(f"{BASE}/ana/nlme/covariates", headers={"X-User-Id": "admin"},
                           json=_payload(covariates=["NOISE"]))
    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()["data"]["candidates"]] == ["NOISE"]


def test_没有候选时返回业务错误(client):
    if not KERNEL_ACTIVE:
        import pytest
        pytest.skip("NLME 只有 C++ 内核，未构建则跳过")
    response = client.post(f"{BASE}/ana/nlme/covariates", headers={"X-User-Id": "admin"},
                           json=_payload(subjects=_subjects(with_covariates=False)))
    assert response.status_code == 409
    assert response.json()["code"] == "COMMON.BUSINESS_RULE"


def test_covariates参数类型不对时拒绝(client):
    response = client.post(f"{BASE}/ana/nlme/covariates", headers={"X-User-Id": "admin"},
                           json=_payload(covariates="WT"))
    assert response.status_code == 409


def test_需要认证(client):
    assert client.post(f"{BASE}/ana/nlme/covariates", json=_payload()).status_code == 401
