# -*- coding: utf-8 -*-
"""签署有效性显示的验收（P0-4）。

判据：门记录内容一改，之前签的字必须立刻显示失效并说明原因；
界面不能只看 `revoked` 就说「有效」——那只回答「有没有被撤销」，
不回答「签的还是不是当前这一版」。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"


def _project(client, code: str) -> str:
    response = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                           json={"code": code, "name": f"{code} 项目", "indication": "x",
                                 "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                 "compliance_owner_id": "u-q"})
    return response.json()["data"]["project_id"]


def _seals(client, pid: str) -> list[dict]:
    body = client.get(f"{BASE}/gov/quality/records", headers={"X-User-Id": "admin"},
                      params={"project_id": pid}).json()
    return [seal for record in body["data"] for seal in record["signatures"]]


def _release(client, pid: str) -> None:
    from pmx.db import get_engine, session_scope
    from pmx.gov.quality import QualityGateService

    with session_scope(get_engine()) as session:
        QualityGateService(session).release_dual(
            gate="QG0", object_type="project", object_id=pid, object_version="1",
            evidence={"立项材料": "CHARTER-1", "合规责任人确认": "u-q"},
            author="u-dm",
            signatures={"数据管理员": "u-dm", "项目负责人": "u-owner"})


def test_签署绑定当前内容时显示有效(client):
    pid = _project(client, "P-SIG-OK")
    _release(client, pid)
    seals = _seals(client, pid)
    assert seals, "双签放行后应当能读到签署"
    assert all(seal["valid"] for seal in seals)
    assert {seal["validity"] for seal in seals} == {"有效"}


def test_门记录内容变更后签署显示失效(client):
    pid = _project(client, "P-SIG-DRIFT")
    _release(client, pid)

    # 实体内容变了：门记录的 entity_hash 随之更新，签署绑定的是旧版本
    from pmx.db import get_engine, session_scope
    from pmx.gov.quality import QualityGateService

    with session_scope(get_engine()) as session:
        QualityGateService(session).touch_entity(
            object_type="project", object_id=pid,
            evidence={"立项材料": "CHARTER-2", "合规责任人确认": "u-q"},
            actor="u-q")

    seals = _seals(client, pid)
    assert seals
    assert all(not seal["valid"] for seal in seals)
    assert {seal["validity"] for seal in seals} == {"内容已变更"}
    assert all(seal["invalid_reason"] for seal in seals)
