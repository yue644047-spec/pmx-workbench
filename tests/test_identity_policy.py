# -*- coding: utf-8 -*-
"""身份来源策略的验收测试（P0-2）。

判据：
- DEV/TEST 可以用 `X-User-Id` 注入身份（本地与测试的便利，审计里标明来源）；
- VAL/PROD 收到 `X-User-Id` 必须 401——否则谁都能伪造成任何账号；
- `X-Trace-Id` 只在「信任网关」时才采信；早先 `or True` 让开关永远失效。

这些用例直接覆盖那个 `or True`：把 PMX_TRUST_GATEWAY_ONLY 设成 0，
如果外部 trace 头仍被采信，说明开关又失效了。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"


def _roles(client, **headers):
    return client.get(f"{BASE}/gov/roles", headers=headers)


def test_dev默认允许身份注入(client):
    assert _roles(client, **{"X-User-Id": "admin"}).status_code == 200


def test_val环境拒收自报身份(client, monkeypatch):
    monkeypatch.setenv("PMX_ENV", "VAL")
    monkeypatch.delenv("PMX_ALLOW_DEV_IDENTITY", raising=False)
    assert _roles(client, **{"X-User-Id": "admin"}).status_code == 401


def test_prod环境拒收自报身份(client, monkeypatch):
    monkeypatch.setenv("PMX_ENV", "PROD")
    monkeypatch.delenv("PMX_ALLOW_DEV_IDENTITY", raising=False)
    response = _roles(client, **{"X-User-Id": "admin"})
    assert response.status_code == 401
    assert "X-User-Id" in response.json()["detail"]


def test_显式开关关掉后dev也拒收(client, monkeypatch):
    monkeypatch.setenv("PMX_ALLOW_DEV_IDENTITY", "0")
    assert _roles(client, **{"X-User-Id": "admin"}).status_code == 401


def test_信任网关时采信外部trace头(client, monkeypatch):
    monkeypatch.setenv("PMX_TRUST_GATEWAY_ONLY", "1")
    response = _roles(client, **{"X-User-Id": "admin", "X-Trace-Id": "gw-123"})
    assert response.status_code == 200
    assert response.headers["X-Trace-Id"] == "gw-123"


def test_不信任网关时外部trace头不被采信(client, monkeypatch):
    """这就是 `or True` 的回归点：开关为 0 时必须自己生成 trace。"""
    monkeypatch.setenv("PMX_TRUST_GATEWAY_ONLY", "0")
    response = _roles(client, **{"X-User-Id": "admin", "X-Trace-Id": "forged"})
    assert response.status_code == 200
    assert response.headers["X-Trace-Id"] != "forged"
