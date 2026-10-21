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
from sqlalchemy import select, text

from pmx.api.app import API_VERSION
from pmx.audit import AuditEvent
from pmx.db import get_engine, session_scope
from pmx.gov.auth import reset_tokens

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
STRONG = "CorrectHorse9Battery"


def create_user(client, user_id: str = "u-pwd", password: str = STRONG) -> None:
    response = client.post(f"{BASE}/gov/users", headers=ADMIN, json={
        "user_id": user_id, "display_name": user_id, "department": "临床药理",
        "password": password})
    assert response.status_code == 201, response.text


def login_with(client, user_id: str, password: str = STRONG):
    return client.post(f"{BASE}/auth/login",
                       json={"user_id": user_id, "password": password})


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


# ---------------- 口令（Part 11 / 11.100 / 11.300） ----------------

def test_初始口令必须先修改才能访问业务接口(client):
    create_user(client)
    response = login_with(client, "u-pwd")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["must_change_password"] is True and data["scope"] == "password_change"
    restricted = {"Authorization": f"Bearer {data['token']}"}
    # 受限令牌只能看自己、改口令、登出
    assert client.get(f"{BASE}/auth/me", headers=restricted).status_code == 200
    assert client.get(f"{BASE}/console/navigation", headers=restricted).status_code == 403

    changed = client.post(f"{BASE}/auth/password", headers=restricted,
                          json={"old_password": STRONG,
                                "new_password": "AnotherGoodPass7"})
    assert changed.status_code == 200, changed.text
    full = {"Authorization": f"Bearer {changed.json()['data']['token']}"}
    assert client.get(f"{BASE}/console/navigation", headers=full).status_code == 200
    # 旧口令立即失效
    assert login_with(client, "u-pwd", STRONG).status_code == 401
    assert login_with(client, "u-pwd", "AnotherGoodPass7").status_code == 200


def test_连续失败锁定且锁定期内正确口令也被拒(client):
    create_user(client, "u-lock")
    for _ in range(4):
        assert login_with(client, "u-lock", "WrongPass1234").status_code == 401
    fifth = login_with(client, "u-lock", "WrongPass1234")
    assert fifth.status_code == 429
    assert login_with(client, "u-lock", STRONG).status_code == 429

    # 模拟管理员等待/解锁后重新登录（直接清锁定字段，不改口令）
    with get_engine().begin() as connection:
        connection.execute(text("UPDATE gov_user SET locked_until = NULL, "
                                "failed_attempts = 0 WHERE id = 'u-lock'"))
    assert login_with(client, "u-lock", STRONG).status_code == 200


def test_强制口令环境下未设口令的账号不能登录(client, monkeypatch):
    monkeypatch.setenv("PMX_REQUIRE_PASSWORD", "1")
    response = client.post(f"{BASE}/auth/login", json={"user_id": "admin"})
    assert response.status_code == 401
    assert "未设置口令" in response.json()["detail"]


def test_口令强度不足被拒(client):
    response = client.post(f"{BASE}/gov/users", headers=ADMIN, json={
        "user_id": "u-weak", "display_name": "弱口令", "department": "x",
        "password": "short"})
    assert response.status_code == 409

    create_user(client, "u-strong")
    reset = client.post(f"{BASE}/gov/users/u-strong/password", headers=ADMIN,
                        json={"password": "onlylowercaseletters"})
    assert reset.status_code == 409


def test_管理员重置后旧口令失效且首登须改(client):
    create_user(client, "u-reset")
    first = login_with(client, "u-reset")
    assert first.status_code == 200
    token = {"Authorization": f"Bearer {first.json()['data']['token']}"}
    assert client.post(f"{BASE}/auth/password", headers=token,
                       json={"old_password": STRONG,
                             "new_password": "MyOwnPassword88"}).status_code == 200

    reset = client.post(f"{BASE}/gov/users/u-reset/password", headers=ADMIN,
                        json={"password": "ResetByAdmin99"})
    assert reset.status_code == 200
    assert login_with(client, "u-reset", "MyOwnPassword88").status_code == 401
    again = login_with(client, "u-reset", "ResetByAdmin99")
    assert again.status_code == 200
    assert again.json()["data"]["must_change_password"] is True


def test_口令不进入审计(client):
    create_user(client, "u-audit-pwd")
    assert login_with(client, "u-audit-pwd").status_code == 200
    with session_scope(get_engine()) as session:
        events = list(session.execute(select(AuditEvent)).scalars())
    assert events
    for event in events:
        blob = f"{event.reason}{event.after_json}{event.before_json}"
        assert STRONG not in blob, "审计里出现了明文口令"
