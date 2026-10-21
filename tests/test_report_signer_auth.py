# -*- coding: utf-8 -*-
"""报告复核 / 批准两步签署的验收（Part 11 / 11.200）。

要守的四条：
  ① 复核与批准是两个独立步骤：没有复核记录不得直接批准；
  ② 签署人由当前登录身份决定，请求体里的同名字段一律忽略（禁止代填）；
  ③ 复核人与批准人必须是不同账号，且都不能是编制人；
  ④ 能力位分开：审阅人能复核但不能批准，批准人才能放行。
"""

from __future__ import annotations

import pytest

from pmx.ana.review import ReviewService
from pmx.api.app import API_VERSION
from pmx.errors import BusinessRule, RoleConflict
from pmx.rep.models import STATE_APPROVED, STATE_REVIEW, STATE_REVIEWED
from pmx.rep.service import ReportService

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
GOOD = {"AUC_inf": 66.667, "Cmax": 10.0}
L3 = {"AUC_inf": {"value": 66.667, "ref": "L3/ana-run-1/AUC_inf"},
      "Cmax": {"value": 10.0, "ref": "L3/ana-run-1/Cmax"}}


def _pending_report(session, store, project, run_id: str):
    """造一份已提交、停在「待复核」的报告。"""
    review = ReviewService(session)
    plan = review.create_plan(project_id=project.id, items={"结论": "与 SAP 一致"},
                              author="u-dm")
    r = review.open_review(run_id=run_id, plan_id=plan.id, author="u-dm")
    review.submit(review_id=r.id, results={"结论": "与 SAP 一致"}, actor="u-dm")
    review.release(review_id=r.id, reviewer="u-qa", approver="u-head")
    rep = ReportService(session, store)
    report = rep.generate(project_id=project.id, template_version="T1", run_id=run_id,
                         values=GOOD, l3=L3, actor="u-dm")
    rep.submit_for_approval(report_id=report.id, actor="u-dm")
    session.commit()
    return report


def _grant(client, user_id: str, role: str) -> None:
    response = client.post(f"{BASE}/gov/users/{user_id}/roles", headers=ADMIN,
                           json={"role": role})
    assert response.status_code == 201, response.text


# ---------------- 领域层 ----------------

def test_未复核不得直接批准(session, store, project):
    report = _pending_report(session, store, project, "ana-s1")
    rep = ReportService(session, store)
    with pytest.raises(BusinessRule) as exc:
        rep.approve_by_signer(report_id=report.id, approver="u-head")
    assert "复核" in str(exc.value)
    assert rep.get(report.id).state == STATE_REVIEW


def test_复核后进入待批准且记录复核人(session, store, project):
    report = _pending_report(session, store, project, "ana-s2")
    rep = ReportService(session, store)
    reviewed = rep.record_review(report_id=report.id, reviewer="u-qa", opinion="数值与 SAP 一致")
    assert reviewed.state == STATE_REVIEWED
    assert reviewed.reviewed_by == "u-qa"
    assert reviewed.reviewed_at is not None
    assert reviewed.review_opinion == "数值与 SAP 一致"


def test_复核人不得批准自己复核的报告(session, store, project):
    report = _pending_report(session, store, project, "ana-s3")
    rep = ReportService(session, store)
    rep.record_review(report_id=report.id, reviewer="u-qa")
    with pytest.raises(RoleConflict):
        rep.approve_by_signer(report_id=report.id, approver="u-qa")
    approved = rep.approve_by_signer(report_id=report.id, approver="u-head")
    assert approved.state == STATE_APPROVED
    assert approved.reviewed_by == "u-qa"


def test_复核签署绑定当前身份且编制人不得自复核(session, store, project):
    report = _pending_report(session, store, project, "ana-s4")
    rep = ReportService(session, store)
    with pytest.raises(RoleConflict):
        rep.record_review(report_id=report.id, reviewer="u-dm")


# ---------------- 接口层：签署人取当前登录身份 ----------------

def test_签署人由登录身份决定而不是请求字段(client, session, store, project):
    report = _pending_report(session, store, project, "ana-s5")
    reviewer = {"X-User-Id": "compliance.officer"}
    response = client.post(f"{BASE}/rep/reports/{report.id}/review", headers=reviewer,
                           json={"reviewer": "u-head", "approver": "admin",
                                 "opinion": "内容可放行"})
    assert response.status_code == 200, response.text
    assert response.json()["data"]["reviewed_by"] == "compliance.officer"

    detail = client.get(f"{BASE}/rep/reports/{report.id}", headers=reviewer)
    assert detail.status_code == 200, detail.text
    data = detail.json()["data"]
    assert data["state"] == STATE_REVIEWED
    assert data["reviewed_by"] == "compliance.officer"
    assert data["reviewed_at"] and data["review_opinion"] == "内容可放行"


def test_审阅人能复核但不能批准(client, session, store, project):
    report = _pending_report(session, store, project, "ana-s6")
    reviewer = {"X-User-Id": "compliance.officer"}
    assert client.post(f"{BASE}/rep/reports/{report.id}/review", headers=reviewer,
                       json={"opinion": "通过"}).status_code == 200

    denied = client.post(f"{BASE}/rep/reports/{report.id}/approve", headers=reviewer,
                         json={"reviewer": "u-qa"})
    assert denied.status_code == 403
    assert client.get(f"{BASE}/rep/reports/{report.id}", headers=reviewer) \
        .json()["data"]["state"] == STATE_REVIEWED


def test_批准人不能把署名改回自己以外的账号(client, session, store, project):
    report = _pending_report(session, store, project, "ana-s7")
    reviewer = {"X-User-Id": "compliance.officer"}
    assert client.post(f"{BASE}/rep/reports/{report.id}/review", headers=reviewer,
                       json={}).status_code == 200

    client.post(f"{BASE}/gov/users", headers=ADMIN,
                json={"user_id": "u-signer", "display_name": "签署人",
                      "department": "临床药理"})
    _grant(client, "u-signer", "批准人")
    added = client.post(f"{BASE}/prj/projects/{project.id}/members", headers=ADMIN,
                        json={"user_id": "u-signer", "role": "项目负责人"})
    assert added.status_code == 201, added.text
    approver = {"X-User-Id": "u-signer"}
    body = {"signer_name": "他人代签", "reviewer": "compliance.officer",
            "approver": "admin"}
    response = client.post(f"{BASE}/rep/reports/{report.id}/approve", headers=approver,
                           json=body)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["state"] == STATE_APPROVED

    signatures = client.get(f"{BASE}/rep/reports/{report.id}/signatures",
                            headers=approver)
    assert signatures.status_code == 200, signatures.text
    latest = signatures.json()["data"][-1]
    assert latest["signer"] == "u-signer"
    assert latest["name"] == "他人代签"             # 展示名可填，账号不可代填

    # 归档同样不能代填历史签署人：请求体怎么写都不影响 QG7 双签的身份
    archived = client.post(f"{BASE}/rep/reports/{report.id}/archive", headers=ADMIN,
                           json={"reviewer": "attacker", "approver": "attacker"})
    assert archived.status_code == 201, archived.text
    rows = client.get(f"{BASE}/rep/reports/{report.id}/signatures",
                      headers=approver).json()["data"]
    dual = [row for row in rows if "项目负责人" in (row.get("meaning") or "")]
    assert dual and dual[-1]["signer"] == "u-signer"
