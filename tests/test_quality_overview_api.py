# -*- coding: utf-8 -*-
"""质量门总览的验收（P1-FE-10 的后端）。

判据：
- **八道门全列出来**，包括一次都没碰过的门（看不见的门会被忘掉）；
- 每门带判据清单与缺项：卡住时要知道缺哪一条证据，而不是只说「没到」；
- 已放行数可数；放行后状态立刻变，缺项清空。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
REVIEWER = {"X-User-Id": "compliance.officer"}


def _project(client, code: str) -> str:
    return client.post(f"{BASE}/prj/projects", headers=ADMIN,
                       json={"code": code, "name": f"{code} 项目", "indication": "示例",
                             "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                             "compliance_owner_id": "u-q"}).json()["data"]["project_id"]


def _overview(client, pid: str) -> dict:
    response = client.get(f"{BASE}/gov/quality/overview", headers=ADMIN,
                          params={"project_id": pid})
    assert response.status_code == 200, response.text
    return response.json()


def test_八道门全列出来_包括没开始的(client):
    pid = _project(client, "P-GATE-1")
    body = _overview(client, pid)
    assert [item["gate"] for item in body["data"]] == [f"QG{i}" for i in range(8)]
    assert body["meta"]["total"] == 8
    assert body["meta"]["released"] == 0
    first = body["data"][0]
    assert first["state"] == "未开始"
    assert first["criteria"], "每道门都必须带判据清单"
    assert first["missing"] == []
    assert first["evidence"] == {}


def test_放行后状态与已放行数同步(client):
    pid = _project(client, "P-GATE-2")
    from pmx.db import get_engine, session_scope
    from pmx.gov.quality import QualityGateService

    with session_scope(get_engine()) as session:
        QualityGateService(session).release_dual(
            gate="QG0", object_type="project", object_id=pid, object_version="1",
            evidence={"立项材料": "CHARTER-1", "合规责任人确认": "u-q"},
            author="u-dm", signatures={"数据管理员": "u-dm", "项目负责人": "u-owner"})

    body = _overview(client, pid)
    qg0 = next(item for item in body["data"] if item["gate"] == "QG0")
    assert qg0["state"] == "已放行"
    assert qg0["released"] == 1
    assert qg0["object"].startswith("project:")
    assert qg0["evidence"]["立项材料"] == "CHARTER-1"
    assert body["meta"]["released"] == 1
    # 没放行的门仍然是未开始，不能因为别处有记录就一起变绿
    qg2 = next(item for item in body["data"] if item["gate"] == "QG2")
    assert qg2["state"] == "未开始"


def test_判据缺项会显示出来(client):
    pid = _project(client, "P-GATE-3")
    from pmx.db import get_engine, session_scope
    from pmx.gov.quality import QualityGateService

    with session_scope(get_engine()) as session:
        service = QualityGateService(session)
        record = service.open_gate(gate="QG0", object_type="project", object_id=pid,
                                   author="admin",
                                   evidence={"立项材料": "CHARTER-1"})
        try:
            service.submit(record.id, actor="admin")
        except Exception:                     # noqa: BLE001 预期缺项被拒
            pass

    body = _overview(client, pid)
    qg0 = next(item for item in body["data"] if item["gate"] == "QG0")
    assert qg0["missing"], "缺项必须落到 missing 里，否则界面只能说「没到」"
    assert "合规责任人确认" in qg0["missing"]


def test_非成员看不到总览(client):
    pid = _project(client, "P-GATE-4")
    other = _project(client, "P-GATE-OTHER")
    client.post(f"{BASE}/gov/users", headers=ADMIN,
                json={"user_id": "u-gate-out", "display_name": "外部", "department": "外"})
    client.post(f"{BASE}/gov/users/u-gate-out/roles", headers=ADMIN,
                json={"role": "审阅人", "scope": "project", "project_id": other})
    response = client.get(f"{BASE}/gov/quality/overview",
                          headers={"X-User-Id": "u-gate-out"}, params={"project_id": pid})
    assert response.status_code == 403, response.text
