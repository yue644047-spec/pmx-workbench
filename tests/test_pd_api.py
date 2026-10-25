# -*- coding: utf-8 -*-
"""PK-PD 端点的验收：正常拟合返回参数、非法输入给业务错误。"""

from __future__ import annotations

import pytest

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
CONCENTRATIONS = [0.2, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0]
EFFECTS = [10 + 40 * c / (2.0 + c) for c in CONCENTRATIONS]


def test_激动型拟合返回参数(client):
    response = client.post(f"{BASE}/ana/pd/fit", headers={"X-User-Id": "admin"},
                           json={"concentrations": CONCENTRATIONS, "effects": EFFECTS})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["e0"] == pytest.approx(10.0, abs=0.5)
    assert data["emax"] == pytest.approx(40.0, abs=2.0)
    assert data["ec50"] == pytest.approx(2.0, abs=0.3)
    assert data["r2"] > 0.99
    assert data["converged"] is True


def test_抑制型可以指定(client):
    effects = [80 - 50 * c / (3.0 + c) for c in CONCENTRATIONS]
    body = {"concentrations": CONCENTRATIONS, "effects": effects,
            "config": {"model": "inhibitory"}}
    response = client.post(f"{BASE}/ana/pd/fit", headers={"X-User-Id": "admin"}, json=body)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["model"] == "inhibitory"
    assert data["emax"] == pytest.approx(50.0, abs=3.0)
    assert data["ec50"] == pytest.approx(3.0, abs=0.4)


def test_点数不够时给业务错误(client):
    response = client.post(f"{BASE}/ana/pd/fit", headers={"X-User-Id": "admin"},
                           json={"concentrations": [1.0, 2.0], "effects": [1.0, 2.0]})
    assert response.status_code == 409
    assert response.json()["code"] == "COMMON.BUSINESS_RULE"


def test_浓度与效应长度不一致被拒绝(client):
    response = client.post(f"{BASE}/ana/pd/fit", headers={"X-User-Id": "admin"},
                           json={"concentrations": CONCENTRATIONS, "effects": EFFECTS[:-1]})
    assert response.status_code == 409


def test_负浓度被拒绝(client):
    concentrations = list(CONCENTRATIONS)
    concentrations[0] = -1.0
    response = client.post(f"{BASE}/ana/pd/fit", headers={"X-User-Id": "admin"},
                           json={"concentrations": concentrations, "effects": EFFECTS})
    assert response.status_code == 409


def test_需要认证(client):
    assert client.post(f"{BASE}/ana/pd/fit", json={
        "concentrations": CONCENTRATIONS, "effects": EFFECTS}).status_code == 401
