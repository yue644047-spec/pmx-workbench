# -*- coding: utf-8 -*-
"""接口层验收测试：对齐 API-01（统一响应/错误模型、trace_id、不泄露存在性）
与 API-03（认证失败 401、越权 403、限流 429）。"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
PROBLEM = "application/problem+json"


def test_缺少凭据返回401且为problem_json(client):
    r = client.post(f"{BASE}/gov/users", json={"user_id": "u1"})
    assert r.status_code == 401
    assert r.headers["content-type"].startswith(PROBLEM)
    body = r.json()
    assert body["code"] == "API.AUTH_DENIED"
    assert set(body) >= {"type", "title", "status", "detail", "code"}   # RFC 9457


def test_trace_id贯通响应头(client):
    r = client.get(f"{BASE}/prj/projects", headers={"X-User-Id": "admin",
                                                    "X-Trace-Id": "trace-abc"})
    assert r.status_code == 200
    assert r.headers["X-Trace-Id"] == "trace-abc"


def test_未过QG0与项目不存在对外响应一致(client):
    """API-01 验收①：403 不区分「对象不存在」与「无权访问」。"""
    headers = {"X-User-Id": "admin"}
    created = client.post(f"{BASE}/prj/projects", headers=headers, json={
        "code": "P100", "name": "未放行项目", "indication": "x", "region": "NMPA",
        "data_class": "受控", "owner_id": "u-o", "compliance_owner_id": "u-q"})
    assert created.status_code == 201
    project_id = created.json()["data"]["project_id"]

    r1 = client.post(f"{BASE}/prj/projects/{project_id}/datasets", headers=headers, json={"name": "d"})
    r2 = client.post(f"{BASE}/prj/projects/prj-not-exist/datasets", headers=headers, json={"name": "d"})
    assert r1.status_code == r2.status_code == 403
    b1, b2 = r1.json(), r2.json()
    assert b1["detail"] == b2["detail"] == "无权访问"
    assert b1["code"] == b2["code"] == "API.AUTH_DENIED"
    # 审计里能看到真实原因（审计是特权视图）
    audit = client.get(f"{BASE}/gov/audit", headers=headers,
                       params={"object_type": "数据集"})
    reasons = [e["action"] for e in audit.json()["data"]]
    assert audit.json()["meta"]["chain_ok"] is True
    assert reasons.count("deny") >= 2


def test_立项审批全流程与QG0闸门(client):
    headers = {"X-User-Id": "admin"}
    created = client.post(f"{BASE}/prj/projects", headers=headers, json={
        "code": "P200", "name": "可放行项目", "indication": "x", "region": "NMPA",
        "data_class": "受控", "owner_id": "u-o", "compliance_owner_id": "u-q"})
    project_id = created.json()["data"]["project_id"]
    # 编制人自己审批 → 互斥
    denied = client.post(f"{BASE}/prj/projects/{project_id}/qg0/approve", headers=headers,
                         json={"comment": "自审"})
    assert denied.status_code == 409
    assert denied.json()["code"] == "GOV.ROLE_CONFLICT"
    # 换人审批 → 放行
    ok = client.post(f"{BASE}/prj/projects/{project_id}/qg0/approve",
                     headers={"X-User-Id": "compliance.officer"}, json={"comment": "材料齐备"})
    assert ok.status_code == 200
    assert ok.json()["data"]["qg0_state"] == "已放行"
    # 闸门打开
    gate = client.post(f"{BASE}/prj/projects/{project_id}/datasets", headers=headers,
                       json={"name": "d"})
    assert gate.status_code == 201


def test_矩阵未覆盖的能力被拒(client):
    """白名单原则：只读访客查审计 → 403 GOV.MATRIX_NOT_COVERED。"""
    headers = {"X-User-Id": "admin"}
    client.post(f"{BASE}/gov/users", headers=headers,
                json={"user_id": "viewer1", "display_name": "访客", "department": "外部"})
    client.post(f"{BASE}/gov/users/viewer1/roles", headers=headers,
                json={"role": "只读访客", "scope": "global"})
    r = client.get(f"{BASE}/gov/audit", headers={"X-User-Id": "viewer1"})
    assert r.status_code == 403
    assert r.json()["code"] == "GOV.MATRIX_NOT_COVERED"


def test_限流触发返回429(client, monkeypatch):
    monkeypatch.setenv("PMX_RATE_LIMIT_PER_MIN", "2")
    from pmx.api.app import RateLimiter
    limiter = RateLimiter(limit_per_minute=1)
    limiter.check("k")
    import pytest
    from pmx.errors import RateLimited
    with pytest.raises(RateLimited) as exc:
        limiter.check("k")
    assert exc.value.to_problem()["status"] == 429
