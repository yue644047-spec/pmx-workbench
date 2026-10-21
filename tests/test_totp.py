# -*- coding: utf-8 -*-
"""TOTP 二次认证与签署前重新认证的验收（Part 11 / 11.200）。

守四条：
  ① 动态码算法符合 RFC 6238（用标准测试向量核对）；
  ② 同一动态码不能重放；
  ③ 启用后，锁库等签署动作必须带有效动态码；未启用时 DEV 可演示、VAL/PROD 拒绝；
  ④ 管理员可重置二次认证，密钥不进入审计。
"""

from __future__ import annotations

import base64
import time

from pmx.api.app import API_VERSION
from pmx.gov.totp import code, verify

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
STRONG = "CorrectHorse9Battery"
CSV_TEXT = "\ufeff受试者编号,时间,浓度,剂量\nS1,0,0.00,100\nS1,1,8.20,100\nS1,4,5.10,100\n"
# RFC 6238 测试密钥（ASCII "12345678901234567890"）
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode("ascii").rstrip("=")


def test_TOTP算法符合RFC6238测试向量():
    assert code(RFC_SECRET, at=59) == "287082"
    assert code(RFC_SECRET, at=1111111109) == "081804"
    ok, step = verify(RFC_SECRET, "287082", at=59, last_step=0)
    assert ok is True and step == 1
    # 同一步重放被拒
    assert verify(RFC_SECRET, "287082", at=59, last_step=step) == (False, 0)
    assert verify(RFC_SECRET, "000000", at=59, last_step=0) == (False, 0)


def _set_admin_password(client) -> None:
    response = client.post(f"{BASE}/gov/users/admin/password", headers=ADMIN,
                           json={"password": STRONG})
    assert response.status_code == 200, response.text


def _enable_totp(client) -> str:
    _set_admin_password(client)
    enrolled = client.post(f"{BASE}/auth/totp/enroll", headers=ADMIN)
    assert enrolled.status_code == 200, enrolled.text
    secret = enrolled.json()["data"]["secret"]
    activated = client.post(f"{BASE}/auth/totp/activate", headers=ADMIN,
                            json={"code": code(secret)})
    assert activated.status_code == 200, activated.text
    me = client.get(f"{BASE}/auth/me", headers=ADMIN).json()["data"]
    assert me["totp_enabled"] is True
    return secret


# ---------------- 签署前重新认证 ----------------

def _locked_ready(client, code_name: str = "DS-TOTP") -> dict:
    """建项目 → 上传 → 登记 → 质检，停在「可锁库」这一步。"""
    pid = client.post(f"{BASE}/prj/projects", headers=ADMIN, json={
        "code": f"P-{code_name}", "name": "二次认证项目", "indication": "示例",
        "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
        "compliance_owner_id": "u-q"}).json()["data"]["project_id"]
    client.post(f"{BASE}/prj/projects/{pid}/qg0/approve",
                headers={"X-User-Id": "compliance.officer"}, json={"comment": "齐备"})
    payload = base64.b64encode(CSV_TEXT.encode("utf-8")).decode("ascii")
    imported = client.post(f"{BASE}/ext/imports/upload", headers=ADMIN,
                           json={"project_id": pid, "filename": f"{code_name}.csv",
                                 "content_base64": payload, "kind": "csv"})
    object_key = imported.json()["data"]["object_key"]
    client.post(f"{BASE}/dat/datasets", headers=ADMIN,
                json={"dataset_code": code_name, "project_id": pid, "layer": "L0",
                      "domain": "RAW", "source_object_key": object_key})
    client.post(f"{BASE}/ext/qc", headers=ADMIN,
                json={"project_id": pid, "dataset_code": code_name,
                      "rows": [{"USUBJID": "S1", "TIME": "0", "CONC": "8.2"}],
                      "spec": {"required": ["USUBJID", "TIME", "CONC"]}})
    for user_id, role in (("u-dm", "数据管理员"), ("u-owner", "项目负责人")):
        client.post(f"{BASE}/gov/users", headers=ADMIN,
                    json={"user_id": user_id, "display_name": user_id, "department": "质量"})
        client.post(f"{BASE}/gov/users/{user_id}/roles", headers=ADMIN,
                    json={"role": role, "scope": "project", "project_id": pid})
    return {"version": 1,
            "signatures": {"数据管理员": "u-dm", "项目负责人": "u-owner"}}


def test_启用后锁库必须带动态码且不能重放(client, audit_reader):
    payload = _locked_ready(client)
    secret = _enable_totp(client)

    missing = client.post(f"{BASE}/dat/datasets/DS-TOTP/lock", headers=ADMIN, json=payload)
    assert missing.status_code == 401, missing.text
    assert "动态码" in missing.json()["detail"]

    # 激活已消耗当前步；用下一步的动态码，避免被防重放拦住
    fresh = code(secret, at=time.time() + 30)
    locked = client.post(f"{BASE}/dat/datasets/DS-TOTP/lock", headers=ADMIN,
                         json={**payload, "reauth_code": fresh})
    assert locked.status_code == 200, locked.text

    events = audit_reader(object_type="reauth")
    assert any(event.outcome == "allow" for event in events)
    assert any(event.action == "deny" for event in events)
    # 审计里不应出现密钥
    assert all(secret not in (event.after_json or "") for event in events)


def test_同一步动态码不能第二次签名(client):
    payload = _locked_ready(client, "DS-TOTP-REPLAY")
    secret = _enable_totp(client)
    fresh = code(secret, at=time.time() + 30)
    first = client.post(f"{BASE}/dat/datasets/DS-TOTP-REPLAY/lock", headers=ADMIN,
                        json={**payload, "reauth_code": fresh})
    assert first.status_code == 200, first.text
    # 数据已锁，第二次即使码新也会撞业务规则；这里只验证重放码先被认证层拒绝
    replay = client.post(f"{BASE}/dat/datasets/DS-TOTP-REPLAY/lock", headers=ADMIN,
                         json={**payload, "reauth_code": fresh})
    assert replay.status_code == 401
    assert "已使用" in replay.json()["detail"]


def test_管理员可重置二次认证(client):
    _enable_totp(client)
    reset = client.post(f"{BASE}/gov/users/admin/totp/reset", headers=ADMIN)
    assert reset.status_code == 200, reset.text
    assert client.get(f"{BASE}/auth/me", headers=ADMIN).json()["data"]["totp_enabled"] is False


def test_强制口令环境下未启用二次认证则不能签署(client, monkeypatch):
    payload = _locked_ready(client, "DS-TOTP-PROD")
    monkeypatch.setenv("PMX_REQUIRE_PASSWORD", "1")
    response = client.post(f"{BASE}/dat/datasets/DS-TOTP-PROD/lock",
                           headers=ADMIN, json=payload)
    assert response.status_code == 401
    assert "必须启用二次认证" in response.json()["detail"]
