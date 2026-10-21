# -*- coding: utf-8 -*-
"""锁库逐人签署的验收（Part 11 / 11.200 的最后一条 P0）。

守四条：
  ① 签名人 = 当前登录身份，请求里塞别人的账号不生效；
  ② 每个人只能签自己的角色，两名签署人必须是不同的人（四眼）；
  ③ 两个角色签完当场锁库，签署进度可查（还差谁）；
  ④ VAL/PROD 下旧的一次性锁库接口拒绝「代填他人签名」。
"""

from __future__ import annotations

import base64
import time

from pmx.api.app import API_VERSION
from pmx.gov.totp import code

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
CSV_TEXT = "\ufeff受试者编号,时间,浓度,剂量\nS1,0,0.00,100\nS1,1,8.20,100\n"


def _ready_dataset(client, code_name: str) -> str:
    """建项目 → 上传 → 登记 → 质检，停在「可锁库」。返回项目 id。"""
    project_id = client.post(f"{BASE}/prj/projects", headers=ADMIN, json={
        "code": f"P-{code_name}", "name": "逐人签署验证", "indication": "示例",
        "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
        "compliance_owner_id": "u-q"}).json()["data"]["project_id"]
    client.post(f"{BASE}/prj/projects/{project_id}/qg0/approve",
                headers={"X-User-Id": "compliance.officer"}, json={"comment": "齐备"})
    payload = base64.b64encode(CSV_TEXT.encode("utf-8")).decode("ascii")
    imported = client.post(f"{BASE}/ext/imports/upload", headers=ADMIN,
                           json={"project_id": project_id, "filename": f"{code_name}.csv",
                                 "content_base64": payload, "kind": "csv"})
    object_key = imported.json()["data"]["object_key"]
    client.post(f"{BASE}/dat/datasets", headers=ADMIN,
                json={"dataset_code": code_name, "project_id": project_id, "layer": "L0",
                      "domain": "RAW", "source_object_key": object_key})
    client.post(f"{BASE}/ext/qc", headers=ADMIN,
                json={"project_id": project_id, "dataset_code": code_name,
                      "rows": [{"USUBJID": "S1", "TIME": "0", "CONC": "8.2"}],
                      "spec": {"required": ["USUBJID", "TIME", "CONC"]}})
    _ensure_signer(client, project_id, "u-dm", "数据管理员")
    _ensure_signer(client, project_id, "u-owner", "项目负责人")
    return project_id


def _ensure_signer(client, project_id: str, user_id: str, role: str) -> None:
    """账号与角色都做成幂等的：种子里可能已经有 u-dm / u-owner。"""
    users = client.get(f"{BASE}/gov/users", headers=ADMIN).json()["data"]
    if not any(item["user_id"] == user_id for item in users):
        client.post(f"{BASE}/gov/users", headers=ADMIN,
                    json={"user_id": user_id, "display_name": user_id, "department": "质量"})
    granted = client.post(f"{BASE}/gov/users/{user_id}/roles", headers=ADMIN,
                          json={"role": role, "scope": "project", "project_id": project_id})
    assert granted.status_code in (200, 201, 409), granted.text


def _sign(client, dataset: str, user_id: str, role: str, **extra):
    return client.post(f"{BASE}/dat/datasets/{dataset}/lock/sign",
                       headers={"X-User-Id": user_id},
                       json={"version": 1, "role": role, **extra})


def _progress(client, dataset: str) -> dict:
    return client.get(f"{BASE}/dat/datasets/{dataset}/lock/signatures",
                      headers=ADMIN, params={"version": 1}).json()["data"]


def test_两位签署人各自签署后自动锁库(client):
    _ready_dataset(client, "DS-SIGN")

    first = _sign(client, "DS-SIGN", "u-dm", "数据管理员", comment="已复核")
    assert first.status_code == 200, first.text
    assert first.json()["data"]["locked"] is False
    assert first.json()["data"]["missing"] == ["项目负责人"]
    assert first.json()["data"]["signed"][0]["signer"] == "u-dm"

    second = _sign(client, "DS-SIGN", "u-owner", "项目负责人", comment="同意放行")
    assert second.status_code == 200, second.text
    assert second.json()["data"]["locked"] is True
    assert second.json()["data"]["missing"] == []

    progress = _progress(client, "DS-SIGN")
    assert {item["role"]: item["signer"] for item in progress["signed"]} == {
        "数据管理员": "u-dm", "项目负责人": "u-owner"}


def test_请求里塞别人账号不生效(client):
    """旧漏洞：signatures 里写谁，签名就记谁。现在签名人只取当前身份。"""
    _ready_dataset(client, "DS-SPOOF")
    response = _sign(client, "DS-SPOOF", "u-dm", "数据管理员",
                     signer="u-owner", signatures={"数据管理员": "u-owner"})
    assert response.status_code == 200, response.text
    progress = _progress(client, "DS-SPOOF")
    assert progress["signed"][0]["signer"] == "u-dm"


def test_同一人不能签两个角色(client):
    project_id = _ready_dataset(client, "DS-SAME")
    # 给 u-dm 同时授予两个角色：角色到位，四眼仍然不许
    _ensure_signer(client, project_id, "u-dm", "项目负责人")
    assert _sign(client, "DS-SAME", "u-dm", "数据管理员").status_code == 200
    second = _sign(client, "DS-SAME", "u-dm", "项目负责人")
    assert second.status_code == 409
    assert "四眼" in second.json()["detail"]


def test_角色与身份不符被拒(client):
    _ready_dataset(client, "DS-ROLE")
    response = _sign(client, "DS-ROLE", "u-dm", "项目负责人")
    assert response.status_code == 409
    assert "不具备角色" in response.json()["detail"]


def test_同一角色不能替人改签(client):
    project_id = _ready_dataset(client, "DS-RESIGN")
    _ensure_signer(client, project_id, "u-owner", "数据管理员")
    assert _sign(client, "DS-RESIGN", "u-dm", "数据管理员").status_code == 200
    again = _sign(client, "DS-RESIGN", "u-owner", "数据管理员")
    assert again.status_code == 409
    assert "已由 u-dm 签署" in again.json()["detail"]


def test_签署前要做二次认证_PROD下旧接口拒绝代签(client, monkeypatch):
    """旧的一次性接口在强制口令环境下不再可信：它只能拍下「别人替我签」的名字。"""
    _ready_dataset(client, "DS-PROD-OLD")
    client.post(f"{BASE}/gov/users/admin/password", headers=ADMIN,
                json={"password": "CorrectHorse9Battery"})
    secret = client.post(f"{BASE}/auth/totp/enroll", headers=ADMIN).json()["data"]["secret"]
    assert client.post(f"{BASE}/auth/totp/activate", headers=ADMIN,
                       json={"code": code(secret)}).status_code == 200
    monkeypatch.setenv("PMX_REQUIRE_PASSWORD", "1")

    fresh = code(secret, at=time.time() + 30)
    response = client.post(f"{BASE}/dat/datasets/DS-PROD-OLD/lock", headers=ADMIN,
                           json={"version": 1, "reauth_code": fresh,
                                 "signatures": {"数据管理员": "u-dm",
                                                "项目负责人": "u-owner"}})
    assert response.status_code == 401
    assert "代替他人" in response.json()["detail"]
