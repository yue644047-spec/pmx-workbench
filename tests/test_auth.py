# -*- coding: utf-8 -*-
"""登录与令牌的验收测试。

守四条：
  ① 登录拿到令牌后，`/auth/me` 能返回**真实身份与角色**，并标明凭据来源；
  ② 坏令牌、过期、登出后一律 401；
  ③ DEV 的 X-User-Id 仍可用，但来源标为 header-dev（审计能区分「自称」与「登录」）；
  ④ 令牌优先于 X-User-Id：两者同时给时，以令牌身份为准（防止用一个头覆盖身份）。
"""

from __future__ import annotations

import pytest

from pmx.api.app import API_VERSION
from pmx.gov.auth import reset_tokens

BASE = f"/api/{API_VERSION}"


@pytest.fixture(autouse=True)
def _clean_tokens():
    reset_tokens()
    yield
    reset_tokens()


def login(client, user_id: str = "admin") -> str:
    response = client.post(f"{BASE}/auth/login", json={"user_id": user_id})
    assert response.status_code == 200, response.text
    return response.json()["data"]["token"]


def test_登录后能拿到身份与角色(client):
    token = login(client)
    response = client.get(f"{BASE}/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["user_id"] == "admin"
    assert data["auth_source"] == "login"
    assert data["roles"]


def test_坏令牌被拒绝(client):
    assert client.get(f"{BASE}/auth/me",
                      headers={"Authorization": "Bearer not-a-token"}).status_code == 401


def test_登出后令牌失效(client):
    token = login(client)
    assert client.post(f"{BASE}/auth/logout",
                       headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.get(f"{BASE}/auth/me",
                      headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_DEV头仍可用但标明来源(client):
    response = client.get(f"{BASE}/auth/me", headers={"X-User-Id": "compliance.officer"})
    assert response.status_code == 200
    assert response.json()["data"]["auth_source"] == "header-dev"


def test_令牌优先于DEV头(client):
    """同时给令牌与 X-User-Id 时以令牌为准——否则谁都能用一个头覆盖身份。"""
    token = login(client, "compliance.officer")
    response = client.get(f"{BASE}/auth/me",
                          headers={"Authorization": f"Bearer {token}",
                                   "X-User-Id": "admin"})
    assert response.json()["data"]["user_id"] == "compliance.officer"


def test_不存在或停用的账号不能登录(client):
    assert client.post(f"{BASE}/auth/login",
                       json={"user_id": "nobody"}).status_code == 401
    assert client.post(f"{BASE}/auth/login", json={"user_id": ""}).status_code == 409


def test_过期令牌被拒绝(client):
    from pmx.gov.auth import STORE

    token = STORE.issue("admin", ttl=-1)
    assert client.get(f"{BASE}/auth/me",
                      headers={"Authorization": f"Bearer {token.value}"}).status_code == 401
