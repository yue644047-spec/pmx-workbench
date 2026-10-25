# -*- coding: utf-8 -*-
"""生物等效性端点的验收：返回区间与判定、非法输入给业务提示。"""

from __future__ import annotations

import math
import random

import pytest

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"


def _metrics(ratio: float = 1.0, n: int = 20, seed: int = 7) -> dict:
    rng = random.Random(seed)
    test = [10.0 * ratio * math.exp(rng.gauss(0.0, 0.04)) for _ in range(n)]
    reference = [10.0 * math.exp(rng.gauss(0.0, 0.04)) for _ in range(n)]
    return {"AUC": {"test": test, "reference": reference}}


def test_等效的数据返回区间与判定(client):
    response = client.post(f"{BASE}/ana/be/analyse", headers={"X-User-Id": "admin"},
                           json={"metrics": _metrics()})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["all_equivalent"] is True
    metric = data["metrics"][0]
    assert metric["name"] == "AUC"
    assert metric["n"] == 20
    assert 0.9 < metric["ratio"] < 1.1
    assert metric["ci"][0] <= metric["ratio"] <= metric["ci"][1]
    assert metric["tost_p"] < 0.05
    assert data["limits"] == [0.8, 1.25]


def test_明显不等效的数据判为不等效(client):
    response = client.post(f"{BASE}/ana/be/analyse", headers={"X-User-Id": "admin"},
                           json={"metrics": _metrics(ratio=0.7)})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["all_equivalent"] is False
    assert data["metrics"][0]["equivalent"] is False
    assert any("不等效" in note for note in data["notes"])


def test_可以指定平行设计(client):
    rng = random.Random(11)
    body = {"metrics": {
        "Cmax": {"test": [10.0 * math.exp(rng.gauss(0, 0.05)) for _ in range(15)],
                 "reference": [10.0 * math.exp(rng.gauss(0, 0.05)) for _ in range(14)]}},
        "config": {"design": "parallel"}}
    response = client.post(f"{BASE}/ana/be/analyse", headers={"X-User-Id": "admin"},
                           json=body)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["design"] == "parallel"


def test_方差分析版接收序列标记(client):
    import math
    theta, period = math.log(0.95), math.log(1.10)
    sequences = ["TR", "TR", "TR", "RT", "RT", "RT"]
    test = [10.0 * math.exp(theta + period if s == "TR" else theta - period)
            for s in sequences]
    body = {"metrics": {"AUC": {"test": test, "reference": [10.0] * 6}},
            "sequences": {"AUC": sequences},
            "config": {"design": "crossover_anova"}}
    response = client.post(f"{BASE}/ana/be/analyse", headers={"X-User-Id": "admin"},
                           json=body)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    metric = data["metrics"][0]
    assert metric["ratio"] == pytest.approx(0.95, rel=1e-9)
    assert metric["period_ratio"] == pytest.approx(1.10, rel=1e-9)
    assert metric["residual_df"] == 4


def test_方差分析版缺序列时给业务提示(client):
    body = {"metrics": {"AUC": {"test": [10.0, 10.1, 9.9, 10.2], "reference": [10.0] * 4}},
            "config": {"design": "crossover_anova"}}
    response = client.post(f"{BASE}/ana/be/analyse", headers={"X-User-Id": "admin"},
                           json=body)
    assert response.status_code == 409


def test_缺指标或结构不对时给业务提示(client):
    empty = client.post(f"{BASE}/ana/be/analyse", headers={"X-User-Id": "admin"},
                        json={"metrics": {}})
    assert empty.status_code == 409
    broken = client.post(f"{BASE}/ana/be/analyse", headers={"X-User-Id": "admin"},
                         json={"metrics": {"AUC": {"test": [1.0, 2.0]}}})
    assert broken.status_code == 409


def test_非正浓度被业务拒绝(client):
    body = {"metrics": {"AUC": {"test": [10.0, 0.0], "reference": [10.0, 10.0]}}}
    response = client.post(f"{BASE}/ana/be/analyse", headers={"X-User-Id": "admin"},
                           json=body)
    assert response.status_code == 409
    assert response.json()["code"] == "COMMON.BUSINESS_RULE"


def test_需要认证(client):
    assert client.post(f"{BASE}/ana/be/analyse", json={"metrics": _metrics()}).status_code == 401
