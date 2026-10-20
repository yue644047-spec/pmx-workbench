# -*- coding: utf-8 -*-
"""模型比较（MOD-04 最小版）的接口验收。

守四条：
  ① 只并列定义与复现状态，不伪造 OFV/AIC/BIC 判定；
  ② 参数差异逐项标出（不同 / 相同），结构与数据集差异单独给；
  ③ 只允许同项目、2–4 个模型；
  ④ 读权限沿用 mod.param.read，审阅人不能看。
"""

from __future__ import annotations

import math

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
STRUCTURE = {"compartments": "一室", "absorption": "静脉推注"}
CL_TRUE, V, DOSE = 1.5, 10.0, 100.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]
ETAS = [-0.3, -0.15, 0.0, 0.15, 0.3]


def _subjects() -> list[dict]:
    out = []
    for eta in ETAS:
        cl = CL_TRUE * math.exp(eta)
        out.append({"times": TIMES,
                    "obs": [(DOSE / V) * math.exp(-(cl / V) * t) for t in TIMES],
                    "dose": DOSE})
    return out


def _nlme_body(project_id: str = "", model: str = "") -> dict:
    return {"subjects": _subjects(),
            "config": {"v": V, "dose": DOSE, "route": "iv", "sigma_prop": 0.01,
                       "omega_cl": 0.2, "lower": 0.3, "upper": 8.0},
            "project_id": project_id, "model": model}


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


# ---------------- 拟合结果（MOD-04 数据基础） ----------------

def _fit(client, project_id: str, model: str, ofv: float, *, k: int = 3, n: int = 40,
         method: str = "FO", engine: str = "nlme@1.0.0", converged: bool = True):
    return client.post(f"{BASE}/mod/fits", headers=ADMIN, json={
        "project_id": project_id, "model": model, "ofv": ofv, "n_params": k,
        "n_obs": n, "method": method, "engine_ref": engine,
        "converged": converged})


def test_登记拟合结果后比较给出OFV与差值(client, audit_reader):
    project_id = _project(client, "P-FIT-1")
    first = _model(client, project_id, "M1", {"CL": 1.5, "V": 10.0})
    second = _model(client, project_id, "M2", {"CL": 1.8, "V": 10.0})

    assert _fit(client, project_id, first, 120.0).status_code == 201
    assert _fit(client, project_id, second, 118.5).status_code == 201

    body = client.post(f"{BASE}/mod/compare", headers=ADMIN, json={
        "project_id": project_id, "models": [first, second]}).json()
    assert body["meta"]["fit_statistics_available"] is True
    assert body["meta"]["fit_comparable"] is True
    assert body["data"]["comparison"]["fit_comparable"] is True
    deltas = {item["model"]: item["delta"]
              for item in body["data"]["comparison"]["delta_ofv"]}
    assert deltas == {"M1@1": 0.0, "M2@1": -1.5}
    fits = {item["model"]: item["fit_statistics"] for item in body["data"]["models"]}
    assert fits["M1@1"]["ofv"] == 120.0
    assert fits["M1@1"]["n_params"] == 3 and fits["M1@1"]["n_obs"] == 40
    assert fits["M1@1"]["engine_ref"] == "nlme@1.0.0"
    assert body["meta"]["fit_statistics_note"].startswith("ΔOFV")

    events = [event for event in audit_reader(object_type="model_fit")]
    assert len(events) == 2 and all(event.action == "create" for event in events)


def test_方法或数据集不同则OFV不可相减(client):
    project_id = _project(client, "P-FIT-2")
    first = _model(client, project_id, "M1", {"CL": 1.5})
    second = _model(client, project_id, "M2", {"CL": 1.8})
    _fit(client, project_id, first, 120.0, method="FO")
    _fit(client, project_id, second, 90.0, method="FOCE")

    body = client.post(f"{BASE}/mod/compare", headers=ADMIN, json={
        "project_id": project_id, "models": [first, second]}).json()
    assert body["meta"]["fit_statistics_available"] is True
    assert body["meta"]["fit_comparable"] is False
    assert "不可直接相减" in body["meta"]["fit_statistics_note"]
    assert all(item["delta"] is None for item in body["data"]["comparison"]["delta_ofv"])
    assert all(item["reason"] == "数据集/引擎/方法不一致"
               for item in body["data"]["comparison"]["delta_ofv"])


def test_未收敛与非法拟合结果被如实处理(client):
    project_id = _project(client, "P-FIT-3")
    first = _model(client, project_id, "M1", {"CL": 1.5})
    second = _model(client, project_id, "M2", {"CL": 1.8})
    _fit(client, project_id, first, 120.0)
    _fit(client, project_id, second, 119.0, converged=False)

    body = client.post(f"{BASE}/mod/compare", headers=ADMIN, json={
        "project_id": project_id, "models": [first, second]}).json()
    assert body["meta"]["fit_comparable"] is False
    reasons = {item["model"]: item["reason"]
               for item in body["data"]["comparison"]["delta_ofv"]}
    assert reasons["M2@1"] == "拟合未收敛"

    # 观测数少于参数个数、未知方法、非法数值都必须拒绝
    assert _fit(client, project_id, "M1@1", 100.0, k=5, n=3).status_code == 409
    assert _fit(client, project_id, "M1@1", 100.0, method="BOGUS").status_code == 409
    assert _fit(client, project_id, "M1@1", "not-a-number").status_code == 409
    # NaN 不能走 json= 序列化，这里直接发原始 JSON（服务端必须按非有限数拒绝）
    raw = ('{"project_id": "%s", "model": "M1@1", "ofv": NaN, '
           '"n_params": 2, "n_obs": 10}' % project_id)
    assert client.post(f"{BASE}/mod/fits", content=raw,
                       headers={**ADMIN, "Content-Type": "application/json"}
                       ).status_code == 409


def test_拟合结果需要写权限且可查询(client):
    project_id = _project(client, "P-FIT-4")
    model = _model(client, project_id, "M1", {"CL": 1.5})
    assert _fit(client, project_id, model, 110.0).status_code == 201

    listing = client.get(f"{BASE}/mod/fits", headers=ADMIN,
                         params={"project_id": project_id}).json()
    assert listing["meta"]["count"] == 1
    assert listing["data"][0]["model"] == "M1@1"
    assert listing["data"][0]["dataset"] == "@1"

    reviewer = {"X-User-Id": "compliance.officer"}
    assert client.get(f"{BASE}/mod/fits", headers=reviewer,
                      params={"project_id": project_id}).status_code == 403
    assert _fit(client, project_id, model, 100.0).status_code == 201   # admin 可写
    denied = client.post(f"{BASE}/mod/fits", headers=reviewer, json={
        "project_id": project_id, "model": model, "ofv": 100.0,
        "n_params": 2, "n_obs": 10}).status_code
    assert denied == 403


# ---------------- 拟合完成自动回写 ----------------

def test_NLME拟合成功时自动登记拟合结果(client):
    project_id = _project(client, "P-AUTO-1")
    model = _model(client, project_id, "M1", {"CL": 1.5, "V": 10.0})

    response = client.post(f"{BASE}/ana/nlme/fit", headers=ADMIN,
                           json=_nlme_body(project_id, model))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["fit_recorded"] is True and data["fit_id"]
    assert abs(data["cl"] - CL_TRUE) / CL_TRUE < 0.02

    listing = client.get(f"{BASE}/mod/fits", headers=ADMIN,
                         params={"project_id": project_id}).json()["data"]
    assert len(listing) == 1
    fit = listing[0]
    assert fit["model"] == "M1@1"
    assert fit["method"] == "FO" and fit["converged"] is True
    assert fit["n_params"] == 1                      # 当前内核只估 CL
    assert fit["n_obs"] == len(TIMES) * len(ETAS)    # 观测行数按实际传入统计
    assert fit["engine_ref"] == "nlme@1.0.0"
    # 自动登记的数据集来自请求，而不是模型绑定（模型没绑数据集）
    assert fit["dataset"] == "@1"


def test_不关联模型时只算不登记(client):
    project_id = _project(client, "P-AUTO-2")
    response = client.post(f"{BASE}/ana/nlme/fit", headers=ADMIN,
                           json=_nlme_body(project_id, ""))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert "fit_recorded" not in data
    listing = client.get(f"{BASE}/mod/fits", headers=ADMIN,
                         params={"project_id": project_id}).json()
    assert listing["meta"]["count"] == 0


def test_带模型但不给项目直接拒绝(client):
    response = client.post(f"{BASE}/ana/nlme/fit", headers=ADMIN,
                           json=_nlme_body("", "M1@1"))
    assert response.status_code == 409
    assert "project_id" in response.json()["detail"]


def test_登记失败不吞掉拟合结果(client):
    project_id = _project(client, "P-AUTO-3")
    other = _project(client, "P-AUTO-4")
    outsider = _model(client, other, "MX", {"CL": 1.5})

    response = client.post(f"{BASE}/ana/nlme/fit", headers=ADMIN,
                           json=_nlme_body(project_id, outsider))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["fit_recorded"] is False
    assert "不属于该项目" in data["fit_error"]
    # 结果仍然可用，不能因为登记失败把拟合结果丢掉
    assert abs(data["cl"] - CL_TRUE) / CL_TRUE < 0.02
