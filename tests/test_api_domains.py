# -*- coding: utf-8 -*-
"""接口层分组验收测试（API-02 / API-03）：把五个业务域挂出来的接口逐个打一遍。

覆盖：接口清单（未登记端点不可达）、导入→质检→登记→锁库→分析的链路、
跨域前置拦截（未过 QG2 / 未过 QG5）、能力矩阵（白名单未覆盖即拒）。
"""

from __future__ import annotations

import pytest

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
PROBLEM = "application/problem+json"


def project_body(code="P-API"):
    return {"code": code, "name": "接口层验证项目", "indication": "实体瘤", "region": "NMPA",
            "data_class": "受控", "owner_id": "u-o", "compliance_owner_id": "u-q"}


def make_project(client, code="P-API") -> str:
    r = client.post(f"{BASE}/prj/projects", headers=ADMIN, json=project_body(code))
    assert r.status_code == 201, r.text
    project_id = r.json()["data"]["project_id"]
    client.post(f"{BASE}/prj/projects/{project_id}/qg0/approve",
                headers={"X-User-Id": "compliance.officer"}, json={"comment": "齐备"})
    return project_id


def import_file(client, project_id, tmp_path, name="pc.csv", text="USUBJID,TIME,CONC\nS1,0,10\nS1,1,8.6\n"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    r = client.post(f"{BASE}/ext/imports", headers=ADMIN,
                    json={"project_id": project_id, "path": str(path), "kind": "csv"})
    assert r.status_code == 201, r.text
    return r.json()["data"]


def ensure_signer(client, project_id, user_id, role):
    """把签署人准备好：账号 + 项目范围内角色（双签校验会真的去查角色）。"""
    client.post(f"{BASE}/gov/users", headers=ADMIN,
                json={"user_id": user_id, "display_name": user_id, "department": "质量与合规"})
    client.post(f"{BASE}/gov/users/{user_id}/roles", headers=ADMIN,
                json={"role": role, "scope": "project", "project_id": project_id})


def lock_dataset(client, project_id, object_key, code="DS-API"):
    ensure_signer(client, project_id, "u-dm", "数据管理员")
    ensure_signer(client, project_id, "u-owner", "项目负责人")
    client.post(f"{BASE}/dat/datasets", headers=ADMIN,
                json={"dataset_code": code, "project_id": project_id, "layer": "L0",
                      "source_object_key": object_key})
    client.post(f"{BASE}/ext/qc", headers=ADMIN,
                json={"project_id": project_id, "dataset_code": code,
                      "rows": [{"USUBJID": "S1", "TIME": "0", "CONC": "10"}],
                      "spec": {"required": ["USUBJID", "TIME", "CONC"]}})
    r = client.post(f"{BASE}/dat/datasets/{code}/lock", headers=ADMIN,
                    json={"version": 1, "signatures": {"数据管理员": "u-dm",
                                                      "项目负责人": "u-owner"}})
    assert r.status_code == 200, r.text
    return code


# ---------------- API-02 接口清单 ----------------

def test_未登记端点返回404且为problem_json(client):
    """API-02 验收②：不在接口清单里的端点一律不可达。"""
    r = client.get(f"{BASE}/nope/nothing")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith(PROBLEM)
    assert r.json()["code"] == "API.ENDPOINT_NOT_REGISTERED"


def test_新挂出的分组需要认证(client):
    """无凭据一律 401（无论该端点是否登记）。"""
    calls = [client.post(f"{BASE}/ext/imports", json={"project_id": "p", "path": "x.csv"}),
             client.get(f"{BASE}/dat/datasets/DS-X"),
             client.get(f"{BASE}/run/tasks/T-1"),
             client.get(f"{BASE}/rep/reports/R-1"),
             client.post(f"{BASE}/ana/nca", json={"project_id": "p", "dataset_code": "d"})]
    assert [r.status_code for r in calls] == [401] * len(calls)
    assert all(r.headers["content-type"].startswith(PROBLEM) for r in calls)


# ---------------- 数据链：导入 → 质检 → 登记 → 锁库 ----------------

def test_导入到锁库的接口链路(client, tmp_path):
    project_id = make_project(client, "P-API-1")
    record = import_file(client, project_id, tmp_path)
    assert record["status"] == "imported" and record["object_key"].startswith("l0/")

    lock_dataset(client, project_id, record["object_key"], code="DS-API-1")
    versions = client.get(f"{BASE}/dat/datasets/DS-API-1", headers=ADMIN).json()["data"]
    assert versions and versions[0]["locked"] is True


def test_锁库双签不足则被拒(client, tmp_path):
    project_id = make_project(client, "P-API-2")
    record = import_file(client, project_id, tmp_path, name="pc2.csv")
    client.post(f"{BASE}/dat/datasets", headers=ADMIN,
                json={"dataset_code": "DS-API-2", "project_id": project_id, "layer": "L0",
                      "source_object_key": record["object_key"]})
    client.post(f"{BASE}/ext/qc", headers=ADMIN,
                json={"project_id": project_id, "dataset_code": "DS-API-2",
                      "rows": [{"USUBJID": "S1"}], "spec": {"required": ["USUBJID"]}})
    r = client.post(f"{BASE}/dat/datasets/DS-API-2/lock", headers=ADMIN,
                    json={"version": 1, "signatures": {"数据管理员": "u-dm"}})
    assert r.status_code == 409 and r.json()["code"] == "COMMON.BUSINESS_RULE"


# ---------------- 跨域前置拦截 ----------------

def test_未过QG2的数据集不能跑NCA(client, tmp_path):
    """S1 链的物理顺序：没锁库就不能算。"""
    project_id = make_project(client, "P-API-3")
    record = import_file(client, project_id, tmp_path, name="pc3.csv")
    client.post(f"{BASE}/dat/datasets", headers=ADMIN,
                json={"dataset_code": "DS-API-3", "project_id": project_id, "layer": "L0",
                      "source_object_key": record["object_key"]})
    r = client.post(f"{BASE}/ana/nca", headers=ADMIN,
                    json={"project_id": project_id, "dataset_code": "DS-API-3",
                          "config": {"dose": 100, "route": "IV", "dose_times": [0.0]}})
    assert r.status_code == 403 and r.json()["code"] == "DATA.DATASET_NOT_LOCKED"


def test_未过QG5的分析结果不能生成报告(client, tmp_path):
    project_id = make_project(client, "P-API-4")
    r = client.post(f"{BASE}/rep/reports", headers=ADMIN,
                    json={"project_id": project_id, "template_version": "T1",
                          "run_id": "ana-不存在", "values": {"AUC_inf": 66.667},
                          "l3": {"AUC_inf": {"value": 66.667, "ref": "L3/x"}}})
    assert r.status_code == 403 and r.json()["code"] == "GOV.GATE_NOT_RELEASED"


def test_锁库数据集可跑NCA并返回结果(client, tmp_path):
    """把数据链打通到计算：锁库 → NCA（结果只暴露可报明细）。"""
    project_id = make_project(client, "P-API-5")
    record = import_file(client, project_id, tmp_path, name="pc5.csv",
                         text="USUBJID,TIME,CONC\nS1,0,10\nS1,1,8.6\nS1,2,7.4\nS1,4,5.5\nS1,6,4.1\nS1,8,3.0\nS1,12,1.7\n")
    lock_dataset(client, project_id, record["object_key"], code="DS-API-5")
    r = client.post(f"{BASE}/ana/nca", headers=ADMIN,
                    json={"project_id": project_id, "dataset_code": "DS-API-5",
                          "config": {"dose": 100, "route": "IV", "dose_times": [0.0]}})
    assert r.status_code == 201, r.text
    data = r.json()["data"]
    assert data["subjects"] == 1 and data["reportable"] == 1


# ---------------- 运行域 ----------------

def test_引擎注册与未验证引擎拦截任务(client, tmp_path):
    project_id = make_project(client, "P-API-6")
    record = import_file(client, project_id, tmp_path, name="pc6.csv")
    lock_dataset(client, project_id, record["object_key"], code="DS-API-6")

    r = client.post(f"{BASE}/run/engines", headers=ADMIN,
                    json={"engine_code": "NCA", "version": "1.0.0",
                          "capability": {"analyses": ["AUC"]},
                          "io_contract": {"in": "L1"}, "resource_profile": {"cpu": 2}})
    assert r.status_code == 201, r.text
    assert r.json()["data"]["verified"] is False

    blocked = client.post(f"{BASE}/run/tasks", headers=ADMIN,
                          json={"project_id": project_id, "task_type": "NCA",
                                "dataset_code": "DS-API-6", "engine_code": "NCA",
                                "engine_version": "1.0.0"})
    assert blocked.status_code == 403 and blocked.json()["code"] == "RUN.ENGINE_UNVERIFIED"

    client.post(f"{BASE}/run/engines/NCA/1.0.0/verify", headers=ADMIN,
                json={"report_ref": "QVR-1"})
    ok = client.post(f"{BASE}/run/tasks", headers=ADMIN,
                     json={"project_id": project_id, "task_type": "NCA",
                           "dataset_code": "DS-API-6", "engine_code": "NCA",
                           "engine_version": "1.0.0", "params": {"auc_method": "linear"}})
    assert ok.status_code == 201 and ok.json()["data"]["status"] == "排队中"
    task_id = ok.json()["data"]["task_id"]
    assert client.get(f"{BASE}/run/tasks/{task_id}", headers=ADMIN).json()["data"]["task_id"] == task_id


# ---------------- 能力矩阵 ----------------

def test_只读访客调用导入接口被矩阵拦下(client, tmp_path):
    client.post(f"{BASE}/gov/users", headers=ADMIN,
                json={"user_id": "viewer2", "display_name": "访客", "department": "外部"})
    client.post(f"{BASE}/gov/users/viewer2/roles", headers=ADMIN,
                json={"role": "只读访客", "scope": "global"})
    r = client.post(f"{BASE}/ext/imports", headers={"X-User-Id": "viewer2"},
                    json={"project_id": "prj-x", "path": "whatever.csv"})
    assert r.status_code == 403 and r.json()["code"] == "GOV.MATRIX_NOT_COVERED"
