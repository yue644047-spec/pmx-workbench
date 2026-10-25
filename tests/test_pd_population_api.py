# -*- coding: utf-8 -*-
"""群体 PK-PD 端点的验收：汇总结构、排除计数、非法输入。"""

from __future__ import annotations

import math
import random

import pytest

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
CONCENTRATIONS = [0.2, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0]


def _subjects(n: int = 6, seed: int = 9) -> list[dict]:
    rng = random.Random(seed)
    subjects = []
    for index in range(n):
        e0 = rng.gauss(10, 1.0)
        emax = rng.gauss(40, 5)
        ec50 = math.exp(rng.gauss(math.log(2.0), 0.25))
        effects = [e0 + emax * c / (ec50 + c) * (1 + rng.gauss(0, 0.03))
                   for c in CONCENTRATIONS]
        subjects.append({"id": f"S{index + 1}", "concentrations": CONCENTRATIONS,
                         "effects": effects})
    return subjects


def test_群体拟合返回中位数与个体间变异(client):
    response = client.post(f"{BASE}/ana/pd/population", headers={"X-User-Id": "admin"},
                           json={"subjects": _subjects(), "config": {"hill": False}})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["n_subjects"] == 6
    assert data["n_used"] >= 3
    assert data["params"]["ec50"]["median"] == pytest.approx(2.0, rel=0.4)
    assert data["params"]["e0"]["q1"] <= data["params"]["e0"]["median"] <= data["params"]["e0"]["q3"]
    assert data["between_subject_cv"]["emax"] > 0
    assert len(data["per_subject"]) == data["n_used"]
    assert any("两阶段" in note for note in data["notes"])


def test_受试者太少时给业务错误(client):
    response = client.post(f"{BASE}/ana/pd/population", headers={"X-User-Id": "admin"},
                           json={"subjects": _subjects(2)})
    assert response.status_code == 409
    assert response.json()["code"] == "COMMON.BUSINESS_RULE"


def test_坏曲线被排除而不是拉低汇总(client):
    subjects = _subjects()
    subjects.append({"id": "BAD", "concentrations": CONCENTRATIONS,
                     "effects": [5.0, 50.0, 3.0, 60.0, 2.0, 55.0, 1.0]})
    response = client.post(f"{BASE}/ana/pd/population", headers={"X-User-Id": "admin"},
                           json={"subjects": subjects, "config": {"hill": False}})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert any(item["id"] == "BAD" for item in data["failures"])


def test_需要认证(client):
    assert client.post(f"{BASE}/ana/pd/population",
                       json={"subjects": _subjects()}).status_code == 401
