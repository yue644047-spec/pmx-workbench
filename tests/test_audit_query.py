# -*- coding: utf-8 -*-
"""审计检索的验收（P1-FE-01 的后端）。

判据：
- 能按对象 / 操作人 / 动作 / 时间筛，且筛出来的确实是那几条；
- 返回里带**哈希链校验结果**——只给列表看不出记录有没有被改过；
- 导出是 CSV，导出动作本身也留痕（谁把审计导走了同样是审计问题）。
"""

from __future__ import annotations

import datetime as dt

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
HEADERS = {"X-User-Id": "admin"}


def _project(client, code: str) -> str:
    response = client.post(f"{BASE}/prj/projects", headers=HEADERS,
                           json={"code": code, "name": f"{code} 项目", "indication": "x",
                                 "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                 "compliance_owner_id": "u-q"})
    return response.json()["data"]["project_id"]


def _events(client, **params) -> dict:
    response = client.get(f"{BASE}/gov/audit", headers=HEADERS, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_返回链校验结果与字段(client):
    _project(client, "P-AUDIT-1")
    body = _events(client)
    assert body["meta"]["chain_ok"] is True
    assert body["meta"]["broken_seq"] is None
    first = body["data"][0]
    for key in ("seq", "occurred_at", "actor_id", "action", "object_type",
                "object_id", "outcome", "chain_hash"):
        assert key in first, f"审计行缺少字段 {key}"


def test_按对象类型与操作人筛选(client):
    pid = _project(client, "P-AUDIT-2")
    by_type = _events(client, object_type="project")
    assert by_type["data"], "应当有 project 类型的审计"
    assert all(item["object_type"] == "project" for item in by_type["data"])
    assert any(pid in (item["object_id"] or "") for item in by_type["data"])
    by_actor = _events(client, actor_id="admin")
    assert by_actor["data"]
    assert {item["actor_id"] for item in by_actor["data"]} == {"admin"}


def test_按时间窗口筛选(client):
    _project(client, "P-AUDIT-3")
    today = dt.date.today().isoformat()
    inside = _events(client, since=today, until=today)
    assert inside["data"], "今天写的审计应当落在当天窗口里"
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    future = _events(client, since=tomorrow)
    assert future["data"] == [], "未来窗口不该有记录"


def test_非法时间边界返回业务错误(client):
    response = client.get(f"{BASE}/gov/audit", headers=HEADERS, params={"since": "  "})
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "COMMON.BUSINESS_RULE"


def test_导出CSV且导出动作留痕(client):
    _project(client, "P-AUDIT-4")
    response = client.get(f"{BASE}/gov/audit/export", headers=HEADERS)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["X-Audit-Chain-Ok"] == "true"
    text = response.content.decode("utf-8-sig")
    header = text.splitlines()[0]
    assert header.startswith("seq,occurred_at,actor_id,action")
    assert "project" in text

    trail = _events(client, action="export", object_type="audit_trail")
    assert trail["data"], "导出动作本身必须留痕"
