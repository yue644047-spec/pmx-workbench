# -*- coding: utf-8 -*-
"""引擎目录与统一任务接口的 API 测试。"""

from __future__ import annotations

import math

import pytest

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 8.0]


def test_引擎目录列出全部引擎(client):
    response = client.get(f"{BASE}/engine/catalog", headers={"X-User-Id": "admin"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert len(data) == 8
    refs = {item["engine"] for item in data}
    assert refs == {"nca@1.0.0", "nlme@1.0.0", "pbpk@1.0.0", "pbbm@1.0.0",
                    "bayes@1.0.0", "qsp@1.0.0", "optimize@1.0.0", "model@1.0.0"}
    for item in data:
        assert item["verified"] is True
        assert item["kernel_build"]


def test_调度QSP任务成功(client):
    response = client.post(f"{BASE}/engine/tasks", headers={"X-User-Id": "admin"},
                           json={"task_id": "api-task-1", "task_type": "QSP",
                                 "engine_ref": "qsp@1.0.0", "dataset_ref": "DS-X@1",
                                 "params": {"dose": 50.0, "t_end": 400.0}})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "成功"
    assert data["parameters"]["receptor_final"] == pytest.approx(10.0, rel=1e-3)


def test_未注册引擎返回业务规则错误(client):
    response = client.post(f"{BASE}/engine/tasks", headers={"X-User-Id": "admin"},
                           json={"task_id": "t-x", "task_type": "QSP",
                                 "engine_ref": "nope@9.9.9", "params": {}})
    assert response.status_code == 409
    assert response.json()["code"] == "COMMON.BUSINESS_RULE"


def test_能力不匹配返回业务规则错误(client):
    response = client.post(f"{BASE}/engine/tasks", headers={"X-User-Id": "admin"},
                           json={"task_id": "t-y", "task_type": "NLME",
                                 "engine_ref": "nca@1.0.0", "params": {}})
    assert response.status_code == 409


def test_任务字段缺失返回业务规则错误(client):
    response = client.post(f"{BASE}/engine/tasks", headers={"X-User-Id": "admin"},
                           json={"task_type": "QSP", "engine_ref": "qsp@1.0.0"})
    assert response.status_code == 409


def test_执行失败仍返回结构化结果(client):
    response = client.post(f"{BASE}/engine/tasks", headers={"X-User-Id": "admin"},
                           json={"task_id": "t-fail", "task_type": "QSP",
                                 "engine_ref": "qsp@1.0.0",
                                 "params": {"volume": 0.0}})
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "失败"


def test_需要认证与能力(client):
    assert client.get(f"{BASE}/engine/catalog").status_code == 401
    client.post(f"{BASE}/gov/users", headers={"X-User-Id": "admin"},
                json={"user_id": "u-view2", "display_name": "访客2", "department": "外"})
    client.post(f"{BASE}/gov/users/u-view2/roles", headers={"X-User-Id": "admin"},
                json={"role": "只读访客", "scope": "global"})
    assert client.get(f"{BASE}/engine/catalog",
                      headers={"X-User-Id": "u-view2"}).status_code == 403
