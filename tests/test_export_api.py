# -*- coding: utf-8 -*-
"""数据集导出与台账的验收（P1-FE-04 的后端）。

判据：
- 导出必须登记用途（台账要能回答「为什么导」），空用途直接拒；
- 导出包可下载，下载时重算哈希并在响应头里给出结果；
- 冻结包要改只能重新导出，新记录里 `supersedes` 指向原记录，原包不动；
- 越权（非项目成员）一律拒绝。
"""

from __future__ import annotations

import base64
import hashlib

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
CSV_TEXT = "\ufeff受试者编号,时间,浓度,剂量\nS1,0,0.00,100\nS1,1,8.20,100\nS1,4,5.10,100\n"


def _signer(client, project_id: str, user_id: str, role: str) -> None:
    client.post(f"{BASE}/gov/users", headers=ADMIN,
                json={"user_id": user_id, "display_name": user_id, "department": "质量与合规"})
    client.post(f"{BASE}/gov/users/{user_id}/roles", headers=ADMIN,
                json={"role": role, "scope": "project", "project_id": project_id})


def _prepare(client, code: str, dataset_code: str = "DS-EXP") -> str:
    """建项目 → 上传 → 登记 → 质检 → 双签锁库。

    导出只认**已冻结**的版本：没锁库的数据还在变，导出去的包没法作为证据。
    """
    pid = client.post(f"{BASE}/prj/projects", headers=ADMIN,
                      json={"code": code, "name": f"{code} 项目", "indication": "示例",
                            "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                            "compliance_owner_id": "u-q"}).json()["data"]["project_id"]
    client.post(f"{BASE}/prj/projects/{pid}/qg0/approve",
                headers={"X-User-Id": "compliance.officer"}, json={"comment": "齐备"})
    payload = base64.b64encode(CSV_TEXT.encode("utf-8")).decode("ascii")
    imported = client.post(f"{BASE}/ext/imports/upload", headers=ADMIN,
                           json={"project_id": pid, "filename": f"{dataset_code}.csv",
                                 "content_base64": payload, "kind": "csv"})
    object_key = imported.json()["data"]["object_key"]
    client.post(f"{BASE}/dat/datasets", headers=ADMIN,
                json={"dataset_code": dataset_code, "project_id": pid, "layer": "L0",
                      "domain": "RAW", "source_object_key": object_key})
    client.post(f"{BASE}/ext/qc", headers=ADMIN,
                json={"project_id": pid, "dataset_code": dataset_code,
                      "rows": [{"USUBJID": "S1", "TIME": "0", "CONC": "8.2"}],
                      "spec": {"required": ["USUBJID", "TIME", "CONC"]}})
    _signer(client, pid, "u-dm", "数据管理员")
    _signer(client, pid, "u-owner", "项目负责人")
    locked = client.post(f"{BASE}/dat/datasets/{dataset_code}/lock", headers=ADMIN,
                         json={"version": 1,
                               "signatures": {"数据管理员": "u-dm", "项目负责人": "u-owner"}})
    assert locked.status_code == 200, locked.text
    return pid


def _export(client, pid: str, dataset_code: str = "DS-EXP", **extra):
    body = {"project_id": pid, "purpose": "内部评审", "format": "csv"}
    body.update(extra)
    return client.post(f"{BASE}/dat/datasets/{dataset_code}/exports", headers=ADMIN, json=body)


def test_导出成功并进入台账(client):
    pid = _prepare(client, "P-EXP-1")
    response = _export(client, pid)
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["rows"] == 3
    assert data["format"] == "csv"
    assert data["content_hash"]

    ledger = client.get(f"{BASE}/dat/exports", headers=ADMIN, params={"project_id": pid})
    assert ledger.status_code == 200
    rows = ledger.json()["data"]
    assert len(rows) == 1
    assert rows[0]["purpose"] == "内部评审"
    assert rows[0]["dataset"] == "DS-EXP@1"


def test_用途为空被拒(client):
    pid = _prepare(client, "P-EXP-2")
    response = client.post(f"{BASE}/dat/datasets/DS-EXP/exports", headers=ADMIN,
                           json={"project_id": pid, "purpose": "", "format": "csv"})
    assert response.status_code in (409, 400), response.text
    assert "用途" in response.json()["detail"]


def test_下载重算哈希且内容一致(client):
    pid = _prepare(client, "P-EXP-3")
    export_id = _export(client, pid).json()["data"]["export_id"]
    response = client.get(f"{BASE}/dat/exports/{export_id}/download", headers=ADMIN)
    assert response.status_code == 200, response.text
    assert response.headers["X-Hash-OK"] == "true"
    assert hashlib.sha256(response.content).hexdigest() == response.headers["X-Content-SHA256"]
    assert "attachment" in response.headers["content-disposition"]
    assert "受试者编号" in response.content.decode("utf-8-sig")


def test_校验接口报告一致(client):
    pid = _prepare(client, "P-EXP-4")
    export_id = _export(client, pid).json()["data"]["export_id"]
    response = client.post(f"{BASE}/dat/exports/{export_id}/verify", headers=ADMIN)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["valid"] is True
    assert "一致" in response.json()["data"]["message"]


def test_重新导出形成新版本并指向原包(client):
    pid = _prepare(client, "P-EXP-5")
    first = _export(client, pid).json()["data"]["export_id"]
    again = client.post(f"{BASE}/dat/exports/{first}/re-export", headers=ADMIN,
                        json={"purpose": "修订后重新导出"})
    assert again.status_code == 201, again.text
    data = again.json()["data"]
    assert data["export_id"] != first
    assert data["supersedes"] == f"{first}@1"
    ledger = client.get(f"{BASE}/dat/exports", headers=ADMIN, params={"project_id": pid}).json()
    assert len(ledger["data"]) == 2


def test_非成员不能下载(client):
    pid = _prepare(client, "P-EXP-6")
    export_id = _export(client, pid).json()["data"]["export_id"]
    client.post(f"{BASE}/gov/users", headers=ADMIN,
                json={"user_id": "u-out", "display_name": "外部", "department": "外"})
    other = client.post(f"{BASE}/prj/projects", headers=ADMIN,
                        json={"code": "P-EXP-OTHER", "name": "别的项目", "indication": "示例",
                              "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                              "compliance_owner_id": "u-q"}).json()["data"]["project_id"]
    client.post(f"{BASE}/gov/users/u-out/roles", headers=ADMIN,
                json={"role": "建模科学家", "scope": "project", "project_id": other})
    response = client.get(f"{BASE}/dat/exports/{export_id}/download",
                          headers={"X-User-Id": "u-out"})
    assert response.status_code == 403, response.text
