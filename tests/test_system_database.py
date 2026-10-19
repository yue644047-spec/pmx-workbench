# -*- coding: utf-8 -*-
"""数据库环境信息的验收测试：**不能泄露凭据**。

这条比"能显示"重要得多：连接串里带密码，一旦原样推给浏览器就等于泄露。
"""

from __future__ import annotations

import pytest

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"


def test_返回后端信息且不含凭据(client):
    response = client.get(f"{BASE}/system/database", headers={"X-User-Id": "admin"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["backend"] in ("sqlite", "postgresql")
    assert data["status"] == "connected"
    assert data["credentials_included"] is False
    assert data["table_count"] > 0
    assert data["server_version"]


def test_响应里不得出现任何密码字段或连接串(client):
    body = client.get(f"{BASE}/system/database", headers={"X-User-Id": "admin"}).text
    lowered = body.lower()
    for forbidden in ("password", "pwd", "secret", "db_url", "dsn"):
        assert forbidden not in lowered, f"响应里出现了 {forbidden}"
    # 账号密码形态 user:pass@ 也不该出现
    assert "@" not in lowered or "sqlite" in lowered


def test_需要审计读取能力(client):
    assert client.get(f"{BASE}/system/database").status_code == 401
    client.post(f"{BASE}/gov/users", headers={"X-User-Id": "admin"},
                json={"user_id": "u-scim", "display_name": "科学家", "department": "建模"})
    client.post(f"{BASE}/gov/users/u-scim/roles", headers={"X-User-Id": "admin"},
                json={"role": "建模科学家", "scope": "global"})
    assert client.get(f"{BASE}/system/database",
                      headers={"X-User-Id": "u-scim"}).status_code == 403
