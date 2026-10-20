# -*- coding: utf-8 -*-
"""模型比较（MOD-04 最小版）的接口验收。

守四条：
  ① 只并列定义与复现状态，不伪造 OFV/AIC/BIC 判定；
  ② 参数差异逐项标出（不同 / 相同），结构与数据集差异单独给；
  ③ 只允许同项目、2–4 个模型；
  ④ 读权限沿用 mod.param.read，审阅人不能看。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
STRUCTURE = {"compartments": "一室", "absorption": "静脉推注"}


def _project(client, code: str = "P-CMP") -> str:
    response = client.post(f"{BASE}/prj/projects", headers=ADMIN, json={
        "code": code, "name": f"{code} 项目", "indication": "实体瘤", "region": "NMPA",
        "data_class": "受控", "owner_id": "u-owner", "compliance_owner_id": "u-qa"})
    assert response.status_code == 201, response.text
    return response.json()["data"]["project_id"]


def _model(client, project_id: str, code: str, params: dict,
           structure: dict | None = None) -> str:
    response = client.post(f"{BASE}/mod/models", headers=ADMIN, json={
        "project_id": project_id, "code": code, "name": code,
        "structure": structure or STRUCTURE, "params": params})
    assert response.status_code == 201, response.text
    return response.json()["data"]["model_id"]


def test_并列参数差异且不伪造拟合统计(client):
    project_id = _project(client, "P-CMP-1")
    first = _model(client, project_id, "M1", {"CL": 1.5, "V": 10.0})
    second = _model(client, project_id, "M2", {"CL": 1.8, "V": 10.0})

    response = client.post(f"{BASE}/mod/compare", headers=ADMIN, json={
        "project_id": project_id, "models": [first, second]})
    assert response.status_code == 200, response.text
    body = response.json()
    data = body["data"]
    assert [item["model"] for item in data["models"]] == ["M1@1", "M2@1"]
    params = {item["name"]: item for item in data["parameters"]}
    assert params["CL"]["changed"] is True
    assert params["CL"]["values"] == [1.5, 1.8]
    assert params["V"]["changed"] is False
    assert data["comparison"]["structure_changed"] is False
    assert data["comparison"]["dataset_changed"] is False
    # 本版没有持久化拟合结果：必须如实说"不可用"，而不是给个假排名
    assert body["meta"]["fit_statistics_available"] is False
    assert body["meta"]["fit_statistics_note"]
    assert all(item["fit_statistics"]["available"] is False for item in data["models"])


def test_结构差异也能看出来(client):
    project_id = _project(client, "P-CMP-2")
    first = _model(client, project_id, "M1", {"CL": 1.5})
    second = _model(client, project_id, "M2", {"CL": 1.5},
                    structure={"compartments": "二室", "absorption": "静脉推注"})
    body = client.post(f"{BASE}/mod/compare", headers=ADMIN, json={
        "project_id": project_id, "models": [first, second]}).json()
    assert body["data"]["comparison"]["structure_changed"] is True


def test_接受模型引用并且限制数量(client):
    project_id = _project(client, "P-CMP-3")
    first = _model(client, project_id, "M1", {"CL": 1.5})
    _model(client, project_id, "M2", {"CL": 1.8})

    # 用 CODE@VERSION 引用也能比较，界面之外的调用方不必先查 ID
    response = client.post(f"{BASE}/mod/compare", headers=ADMIN, json={
        "project_id": project_id, "models": ["M1@1", "M2@1"]})
    assert response.status_code == 200, response.text

    response = client.post(f"{BASE}/mod/compare", headers=ADMIN, json={
        "project_id": project_id, "models": [first]})
    assert response.status_code == 409
    assert "2–4" in response.json()["detail"]


def test_跨项目模型与无权角色都被拒(client):
    project_id = _project(client, "P-CMP-4")
    _model(client, project_id, "M1", {"CL": 1.5})
    _model(client, project_id, "M2", {"CL": 1.8})

    other = _project(client, "P-CMP-5")
    outsider = _model(client, other, "M9", {"CL": 2.0})
    response = client.post(f"{BASE}/mod/compare", headers=ADMIN, json={
        "project_id": project_id, "models": ["M1@1", outsider]})
    assert response.status_code == 409
    assert "不属于该项目" in response.json()["detail"]

    assert client.post(f"{BASE}/mod/compare",
                       headers={"X-User-Id": "compliance.officer"},
                       json={"project_id": project_id,
                             "models": ["M1@1", "M2@1"]}).status_code == 403
