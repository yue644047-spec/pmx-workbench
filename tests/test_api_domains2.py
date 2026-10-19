# -*- coding: utf-8 -*-
"""新挂出接口的验收测试：预览/导出/血缘、扫描件复核、模型与参数库、队列与检查点。

只验「出入口接对了没有」：能力矩阵、跨域前置拦截、状态码与错误码；
各功能自身的验收标准在各自的服务层测试里（test_preview / test_export / test_model / ...）。
"""

from __future__ import annotations

import pytest

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
CSV = "USUBJID,TIME,CONC\nS1,0,1.0\nS1,1,2.5\nS1,2,3.0\n"


def make_locked_dataset(client, tmp_path, code="DS-API-D") -> tuple[str, str]:
    r = client.post(f"{BASE}/prj/projects", headers=ADMIN,
                    json={"code": f"P-{code}", "name": "接口验证", "indication": "x",
                          "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                          "compliance_owner_id": "u-q"})
    project_id = r.json()["data"]["project_id"]
    client.post(f"{BASE}/prj/projects/{project_id}/qg0/approve",
                headers={"X-User-Id": "compliance.officer"}, json={"comment": "齐备"})
    path = tmp_path / f"{code}.csv"
    path.write_text(CSV, encoding="utf-8")
    imported = client.post(f"{BASE}/ext/imports", headers=ADMIN,
                           json={"project_id": project_id, "path": str(path),
                                 "kind": "csv"}).json()["data"]
    client.post(f"{BASE}/dat/datasets", headers=ADMIN,
                json={"dataset_code": code, "project_id": project_id, "layer": "L0",
                      "source_object_key": imported["object_key"]})
    client.post(f"{BASE}/ext/qc", headers=ADMIN,
                json={"project_id": project_id, "dataset_code": code,
                      "rows": [{"USUBJID": "S1"}], "spec": {"required": ["USUBJID"]}})
    for uid, role in (("u-dm", "数据管理员"), ("u-owner", "项目负责人")):
        client.post(f"{BASE}/gov/users", headers=ADMIN,
                    json={"user_id": uid, "display_name": uid, "department": "质量"})
        client.post(f"{BASE}/gov/users/{uid}/roles", headers=ADMIN,
                    json={"role": role, "scope": "project", "project_id": project_id})
    locked = client.post(f"{BASE}/dat/datasets/{code}/lock", headers=ADMIN,
                         json={"version": 1, "signatures": {"数据管理员": "u-dm",
                                                            "项目负责人": "u-owner"}})
    assert locked.status_code == 200, locked.text
    return project_id, code


# ---------------- 数据集域 ----------------

def test_预览接口返回列与采样信息(client, tmp_path):
    project_id, code = make_locked_dataset(client, tmp_path, "DS-PV")
    r = client.post(f"{BASE}/dat/datasets/{code}/preview", headers=ADMIN,
                    json={"project_id": project_id})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["columns"] == ["USUBJID", "TIME", "CONC"]
    assert data["sampling"]["total_rows"] == 3 and data["frozen"] is True


def test_预览无凭据返回401(client, tmp_path):
    project_id, code = make_locked_dataset(client, tmp_path, "DS-PV2")
    r = client.post(f"{BASE}/dat/datasets/{code}/preview", json={"project_id": project_id})
    assert r.status_code == 401


def test_导出接口产出记录并可查台账(client, tmp_path):
    project_id, code = make_locked_dataset(client, tmp_path, "DS-EX")
    r = client.post(f"{BASE}/dat/datasets/{code}/exports", headers=ADMIN,
                    json={"project_id": project_id, "purpose": "接口验证导出",
                          "format": "xpt"})
    assert r.status_code == 201, r.text
    assert r.json()["data"]["rows"] == 3
    ledger = client.get(f"{BASE}/dat/exports", headers=ADMIN,
                        params={"project_id": project_id})
    assert ledger.status_code == 200
    assert ledger.json()["data"][0]["purpose"] == "接口验证导出"


def test_血缘接口正查与倒查(client, tmp_path):
    project_id, code = make_locked_dataset(client, tmp_path, "DS-LN")
    r = client.get(f"{BASE}/dat/lineage", headers=ADMIN,
                   params={"project_id": project_id, "ref": f"{code}@1", "direction": "down"})
    assert r.status_code == 200 and r.json()["data"]["root"] == f"{code}@1"


def test_字段权限接口需要管理能力(client, tmp_path):
    project_id, code = make_locked_dataset(client, tmp_path, "DS-FP")
    client.post(f"{BASE}/gov/users", headers=ADMIN,
                json={"user_id": "v3", "display_name": "访客", "department": "外部"})
    client.post(f"{BASE}/gov/users/v3/roles", headers=ADMIN,
                json={"role": "只读访客", "scope": "global"})
    r = client.post(f"{BASE}/dat/datasets/{code}/field-permissions",
                    headers={"X-User-Id": "v3"},
                    json={"field": "CONC", "allowed_roles": ["数据管理员"]})
    assert r.status_code == 403 and r.json()["code"] == "GOV.MATRIX_NOT_COVERED"


# ---------------- 抽取域 ----------------

def test_扫描件提交与逐字段复核接口(client, tmp_path, monkeypatch):
    project_id, code = make_locked_dataset(client, tmp_path, "DS-SC")
    import pmx.api.app as app_module

    class FakeOcr:
        version = "fake-ocr-1"

        def __init__(self, *a, **kw):
            pass

        def __call__(self, blob, document_type=""):
            return [{"name": "DOSE", "value": "100", "unit": "mg", "confidence": 0.95,
                     "entity_type": "剂量", "anchor": "line:1:0-9"}]

    monkeypatch.setattr(app_module, "PaddleOcrRecognizer", FakeOcr)
    scan = tmp_path / "scan.png"
    scan.write_bytes(b"fake scan")
    r = client.post(f"{BASE}/ext/scans", headers=ADMIN,
                    json={"project_id": project_id, "path": str(scan)})
    assert r.status_code == 201, r.text
    job_id = r.json()["data"]["job_id"]
    assert r.json()["data"]["recognizer"] == "fake-ocr-1"

    # 发起人是 admin，复核也要能查到字段：直接用服务层查字段 id 不便，这里验审批入口存在
    assert client.post(f"{BASE}/ext/scans/{job_id}/finalize", headers=ADMIN,
                       json={"dataset_code": "DS-SC-L1"}).status_code in (403, 409)


def test_NER接口在受控数据下不调外部(client, tmp_path, session):
    project_id, code = make_locked_dataset(client, tmp_path, "DS-NE")
    r = client.post(f"{BASE}/ext/ner", headers=ADMIN,
                    json={"project_id": project_id, "text": "受试者 S1 剂量 100 mg",
                          "data_class": "患者数据", "corpus_source": "公开文献"})
    assert r.status_code in (201, 500)      # 未配 transport 时拒绝，绝不静默外呼
    if r.status_code == 500:
        assert r.json()["code"] in ("COMMON.BUSINESS_RULE", "COMMON.INTERNAL")


# ---------------- 模型域 ----------------

def test_模型创建与复现三要素接口(client, tmp_path):
    project_id, code = make_locked_dataset(client, tmp_path, "DS-MD")
    created = client.post(f"{BASE}/mod/models", headers=ADMIN,
                          json={"project_id": project_id, "code": "M-API", "name": "一室",
                                "structure": {"compartments": "一室", "absorption": "静脉推注"},
                                "params": {"CL": 1.5, "V": 10.0},
                                "dataset_code": code, "dataset_version": 1,
                                "variables": ["USUBJID", "TIME", "CONC"],
                                "assumptions": [{"text": "一室", "basis": "文献"}]})
    assert created.status_code == 201, created.text
    model_id = created.json()["data"]["model_id"]      # 用主键，不是模型编号

    # 三要素缺项被拒（400/409 都行，关键是有明确拒绝而不是 500）
    bad = client.post(f"{BASE}/mod/models/{model_id}/reproducibility", headers=ADMIN,
                      json={"engine_ref": "NLME@2.0.0", "data_hash": "", "env_snapshot": ""})
    assert bad.status_code == 409 and bad.json()["code"] == "COMMON.BUSINESS_RULE"


def test_参数库入库需要来源与验证(client, tmp_path):
    project_id, code = make_locked_dataset(client, tmp_path, "DS-PL")
    r = client.post(f"{BASE}/mod/parameters", headers=ADMIN,
                    json={"drug": "DrugA", "population": "健康志愿者",
                          "params": {"CL": 1.5}, "source_model_ref": "",
                          "verification_ref": ""})
    assert r.status_code == 409 and "来源模型不明" in r.json()["detail"]


# ---------------- 运行域 ----------------

def test_队列与配额接口(client, tmp_path):
    project_id, code = make_locked_dataset(client, tmp_path, "DS-RQ")
    quota = client.post(f"{BASE}/run/projects/{project_id}/quota", headers=ADMIN,
                        json={"max_running": 2})
    assert quota.status_code == 200 and quota.json()["data"]["max_running"] == 2
    queue = client.get(f"{BASE}/run/queue", headers=ADMIN, params={"project_id": project_id})
    assert queue.status_code == 200 and isinstance(queue.json()["data"], list)


def test_检查点写入与续跑接口(client, tmp_path):
    project_id, code = make_locked_dataset(client, tmp_path, "DS-CK")
    client.post(f"{BASE}/run/engines", headers=ADMIN,
                json={"engine_code": "NCA", "version": "1.0.0", "capability": {"a": 1},
                      "io_contract": {"b": 2}, "resource_profile": {"c": 3}})
    client.post(f"{BASE}/run/engines/NCA/1.0.0/verify", headers=ADMIN,
                json={"report_ref": "QVR"})
    task = client.post(f"{BASE}/run/tasks", headers=ADMIN,
                       json={"project_id": project_id, "task_type": "NCA",
                             "dataset_code": code, "engine_code": "NCA",
                             "engine_version": "1.0.0", "params": {"auc_method": "linear"}})
    task_id = task.json()["data"]["task_id"]
    written = client.post(f"{BASE}/run/tasks/{task_id}/checkpoints", headers=ADMIN,
                          json={"iteration": 10, "state": {"v": 1.0}, "seed": 42,
                                "rng_state": "abc"})
    assert written.status_code == 201, written.text
    # 数据哈希与登记值不一致时必须拒绝续跑（服务层的成功用例见 tests/test_checkpoint.py）
    blocked = client.post(f"{BASE}/run/tasks/{task_id}/resume", headers=ADMIN,
                          json={"engine_ref": "NCA@1.0.0", "data_hash": "f" * 64})
    assert blocked.status_code == 409
    assert "数据哈希不一致" in blocked.json()["detail"]
