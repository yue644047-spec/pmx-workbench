# -*- coding: utf-8 -*-
"""NLME 接口的验收测试：口径闸门、错误映射与数值结果。"""

from __future__ import annotations

import math

import pytest

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
CL_TRUE, V, DOSE = 1.5, 10.0, 100.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]
ETAS = [-0.3, -0.15, 0.0, 0.15, 0.3]


def subjects():
    out = []
    for eta in ETAS:
        cl = CL_TRUE * math.exp(eta)
        out.append({"times": TIMES,
                    "obs": [(DOSE / V) * math.exp(-(cl / V) * t) for t in TIMES],
                    "dose": DOSE})
    return out


def payload(**overrides):
    body = {"subjects": subjects(),
            "config": {"v": V, "dose": DOSE, "route": "iv", "sigma_prop": 0.01,
                       "omega_cl": 0.2, "lower": 0.3, "upper": 8.0}}
    body.update(overrides)
    return body


def test_默认FO拟合成功并返回恢复性研究说明(client):
    response = client.post(f"{BASE}/ana/nlme/fit", headers={"X-User-Id": "admin"},
                           json=payload())
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert abs(data["cl"] - CL_TRUE) / CL_TRUE < 0.02
    assert data["experimental"] is False
    assert any("FO 偏差" in note for note in data["notes"])


def test_拟合结果同时给出标准误与逐点残差(client):
    """界面要一次拿到「点估计 ± 标准误」和残差图需要的逐点数据。"""
    response = client.post(f"{BASE}/ana/nlme/fit", headers={"X-User-Id": "admin"},
                           json=payload())
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["cl_se"] > 0
    assert 0.0 < data["cl_rse"] < 100.0
    residuals = data["residuals"]
    assert residuals["available"] is True, residuals.get("notes")
    assert residuals["n_obs"] == len(subjects()) * len(TIMES)
    assert len(residuals["points"]) == residuals["n_obs"]
    assert set(residuals["points"][0]) == {"time", "obs", "pred", "pred_population", "cwres"}


def test_FOCE未经允许被业务拒绝(client):
    response = client.post(f"{BASE}/ana/nlme/fit", headers={"X-User-Id": "admin"},
                           json=payload(laplace=True))
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "COMMON.BUSINESS_RULE"
    assert "参考实现" in body["detail"]


def test_显式允许后FOCE结果标记为实验性(client):
    response = client.post(f"{BASE}/ana/nlme/fit", headers={"X-User-Id": "admin"},
                           json=payload(laplace=True, allow_experimental_foce=True))
    assert response.status_code == 200, response.text
    assert response.json()["data"]["experimental"] is True


def test_非法配置返回平台错误(client):
    bad = payload()
    bad["config"]["v"] = 0.0
    response = client.post(f"{BASE}/ana/nlme/fit", headers={"X-User-Id": "admin"}, json=bad)
    assert response.status_code == 409 or response.status_code == 422


def test_空受试者被拒绝(client):
    response = client.post(f"{BASE}/ana/nlme/fit", headers={"X-User-Id": "admin"},
                           json=payload(subjects=[]))
    assert response.status_code in (409, 422)


def test_需要认证(client):
    assert client.post(f"{BASE}/ana/nlme/fit", json=payload()).status_code == 401


def test_缺少能力被拒绝(client):
    """没有 ana.nca.run 的账号不能拟合。"""
    client.post(f"{BASE}/gov/users", headers={"X-User-Id": "admin"},
                json={"user_id": "u-viewer", "display_name": "访客", "department": "外"} )
    client.post(f"{BASE}/gov/users/u-viewer/roles", headers={"X-User-Id": "admin"},
                json={"role": "只读访客", "scope": "global"})
    response = client.post(f"{BASE}/ana/nlme/fit", headers={"X-User-Id": "u-viewer"},
                           json=payload())
    assert response.status_code == 403
