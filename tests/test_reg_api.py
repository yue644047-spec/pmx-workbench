# -*- coding: utf-8 -*-
"""REG 端点验收：ADaM 构建、申报包生成、权限边界。

判据：
- 构建 ADPC 返回的变量与内容能对上；
- 打包返回的 base64 能解成 zip，且 sha256 与包里内容一致（防篡改）；
- 没有 `reg.package.build` 的角色一律 403——申报包代表公司口径，不是谁都能生成。
"""

from __future__ import annotations

import base64
import hashlib
import io
import zipfile

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
ROWS = [
    {"USUBJID": "S1", "TIME": 0, "CONC": 0.0, "DOSE": 100},
    {"USUBJID": "S1", "TIME": 1, "CONC": 8.2, "DOSE": 100},
    {"USUBJID": "S2", "TIME": 4, "CONC": 5.1, "DOSE": 100},
]


def _project(client, code: str) -> str:
    response = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                           json={"code": code, "name": f"{code} 项目", "indication": "x",
                                 "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                 "compliance_owner_id": "u-q"})
    return response.json()["data"]["project_id"]


def test_构建ADPC返回结构与内容(client):
    response = client.post(f"{BASE}/reg/adam/adpc", headers={"X-User-Id": "admin"},
                           json={"study_id": "PMX-001", "rows": ROWS, "unit": "ug/mL"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["name"] == "ADPC" and data["row_count"] == 3
    assert data["columns"][:5] == ["STUDYID", "USUBJID", "PARAMCD", "PARAM", "AVAL"]
    assert data["rows"][0]["AVALU"] == "ug/mL"
    assert data["rows"][0]["USUBJID"] == "S1"


def test_申报包可解压且哈希一致(client):
    pid = _project(client, "P-REG-1")
    response = client.post(f"{BASE}/reg/packages", headers={"X-User-Id": "admin"},
                           json={"project_id": pid, "study_id": "PMX-002",
                                 "study_name": "示例研究", "adpc": {"rows": ROWS}})
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    payload = base64.b64decode(data["content_base64"])
    assert hashlib.sha256(payload).hexdigest() == data["sha256"]
    assert data["size"] == len(payload)
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = set(archive.namelist())
    assert {"define.xml", "README.txt", "checksums.sha256",
            "datasets/adpc.xpt"} <= names


def test_没有申报权限的角色被拒(client):
    client.post(f"{BASE}/gov/users", headers={"X-User-Id": "admin"},
                json={"user_id": "u-guest", "display_name": "访客", "department": "外"})
    client.post(f"{BASE}/gov/users/u-guest/roles", headers={"X-User-Id": "admin"},
                json={"role": "只读访客", "scope": "global"})
    response = client.post(f"{BASE}/reg/packages", headers={"X-User-Id": "u-guest"},
                           json={"study_id": "X", "adpc": {"rows": ROWS}})
    assert response.status_code == 403, response.text


def test_项目ID不是成员时被拒(client):
    """全局角色天然算「成员」；这里给的是**只属于另一个项目**的角色。"""
    pid = _project(client, "P-REG-2")
    other = _project(client, "P-REG-OTHER")
    client.post(f"{BASE}/gov/users", headers={"X-User-Id": "admin"},
                json={"user_id": "u-other", "display_name": "外部", "department": "外"})
    client.post(f"{BASE}/gov/users/u-other/roles", headers={"X-User-Id": "admin"},
                json={"role": "建模科学家", "scope": "project", "project_id": other})
    response = client.post(f"{BASE}/reg/packages", headers={"X-User-Id": "u-other"},
                           json={"project_id": pid, "study_id": "X", "adpc": {"rows": ROWS}})
    assert response.status_code == 403, response.text
