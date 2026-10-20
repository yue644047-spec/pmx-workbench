# -*- coding: utf-8 -*-
"""导航可见性的验收测试：**由服务端裁定**，且查询可见性不污染审计。

守三条：
  ① 管理员看得到全部入口；审阅人只看到报告与质量门；
  ② 查询可见性**不产生拒绝审计**（否则一个页面加载就写 8 条噪音）；
  ③ 真越权仍然会被 check() 拦（静默判定不等于放开）。
"""

from __future__ import annotations

from sqlalchemy import func, select

from pmx.audit import AuditEvent
from pmx.api.app import API_VERSION
from pmx.db import get_engine, session_scope
from pmx.gov.service import GovernanceService

BASE = f"/api/{API_VERSION}"


def allowed_keys(client, user_id: str) -> list[str]:
    response = client.get(f"{BASE}/console/navigation", headers={"X-User-Id": user_id})
    assert response.status_code == 200, response.text
    return [item["key"] for item in response.json()["data"] if item["allowed"]]


def test_管理员能看到全部入口(client):
    keys = allowed_keys(client, "admin")
    assert set(keys) == {"intake", "chain", "datasets", "mapping", "ocr", "nlme", "runs",
                         "models", "compare", "params", "report", "gates", "export",
                         "reproduce", "quality", "audit", "notifications", "users",
                         "project", "engine"}


def test_审阅人只看得到报告与质量门(client):
    # 质量门总览与「谁签过字」共用 gov.gate.read：审阅人两屏都该看得到；
    # 项目成员与状态是评审上下文的一部分，所以也能看（但改不了，见 test_project_admin）
    keys = allowed_keys(client, "compliance.officer")
    assert set(keys) == {"report", "quality", "gates", "project"}


def test_审计员能看到审计入口(client):
    client.post(f"{BASE}/gov/users", headers={"X-User-Id": "admin"},
                json={"user_id": "u-audit", "display_name": "审计员", "department": "质量"})
    client.post(f"{BASE}/gov/users/u-audit/roles", headers={"X-User-Id": "admin"},
                json={"role": "审计员", "scope": "global"})
    assert "audit" in allowed_keys(client, "u-audit")


def test_查询可见性不写拒绝审计(client):
    engine = get_engine()
    with session_scope(engine) as session:
        before = session.execute(select(func.count()).select_from(AuditEvent)
                                 .where(AuditEvent.outcome == "deny")).scalar_one()
    client.get(f"{BASE}/console/navigation", headers={"X-User-Id": "compliance.officer"})
    with session_scope(engine) as session:
        after = session.execute(select(func.count()).select_from(AuditEvent)
                                .where(AuditEvent.outcome == "deny")).scalar_one()
    assert after == before, "查询可见性不该产生拒绝审计"


def test_静默判定不等于放开(client):
    """is_allowed 说不允许，真去调那个接口仍然 403（且这次会留拒绝审计）。"""
    project = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                          json={"code": "P-NAV", "name": "导航验证", "indication": "x",
                                "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                "compliance_owner_id": "u-q"})
    pid = project.json()["data"]["project_id"]
    nav = client.get(f"{BASE}/console/navigation", headers={"X-User-Id": "compliance.officer"})
    datasets_allowed = next(item["allowed"] for item in nav.json()["data"]
                            if item["key"] == "datasets")
    assert datasets_allowed is False
    response = client.get(f"{BASE}/dat/datasets", headers={"X-User-Id": "compliance.officer"},
                          params={"project_id": pid})
    assert response.status_code == 403


def test_无项目上下文也能判定(client):
    response = client.get(f"{BASE}/console/navigation", headers={"X-User-Id": "admin"})
    assert response.status_code == 200


def test_批准人能看到报告():
    """矩阵里若只有 approve 没有 read，批准人就会"能批准却看不到内容"——等于盲签。"""
    from pmx.bootstrap import BASELINE_CAPABILITIES

    pairs = {(role, cap) for cap, role in BASELINE_CAPABILITIES}
    assert ("批准人", "rep.report.read") in pairs
    assert ("批准人", "rep.report.approve") in pairs
