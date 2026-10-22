# -*- coding: utf-8 -*-
"""从模拟运行起草报告的验收：QG5 不放行就写不了报告，放行后取值与溯源一致。"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}


def _simulation_params() -> dict:
    return {"model": {"v1": 35.0, "cl": 2.8},
            "regimens": [
                {"name": "300 q12h", "doses": [{"amount": 300.0, "time": 0.0},
                                               {"amount": 300.0, "time": 12.0}],
                 "t_end": 24.0, "points": 25},
                {"name": "300 q24h", "doses": [{"amount": 300.0, "time": 0.0}],
                 "t_end": 24.0, "points": 25}],
            "simulation": {"subjects": 20, "seed": 9, "omega": {"cl": 0.2},
                           "target": {"metric": "auc", "min": 50.0}}}


def _run_simulation(client, project_id: str) -> str:
    submitted = client.post(f"{BASE}/run/tasks", headers=ADMIN, json={
        "project_id": project_id, "task_type": "模型模拟", "engine_code": "MODEL",
        "params": _simulation_params(), "priority": "生产"})
    assert submitted.status_code == 201, submitted.text
    task_id = submitted.json()["data"]["task_id"]
    executed = client.post(f"{BASE}/run/tasks/{task_id}/execute", headers=ADMIN)
    assert executed.status_code == 200, executed.text
    assert executed.json()["data"]["status"] == "完成"
    return task_id


def test_未过QG5不能从运行起草报告(client, seeded_engines, project):
    task_id = _run_simulation(client, project.id)
    blocked = client.post(f"{BASE}/rep/reports/from-run", headers=ADMIN,
                          json={"run_id": task_id})
    assert blocked.status_code == 403, blocked.text
    assert "QG5" in blocked.text


def _grant_signers(gov, session):
    for user_id in ("u-reviewer", "u-approver"):
        try:
            gov.create_user(user_id=user_id, actor="admin")
        except Exception:                       # noqa: BLE001 已存在就复用
            pass
        gov.grant_role(user_id=user_id, role="审阅人", actor="admin", scope="global")
    session.commit()


def test_四眼放行后可起草报告且取值与溯源一致(client, seeded_engines, project, gov, session):
    task_id = _run_simulation(client, project.id)
    plan = client.post(f"{BASE}/ana/plans", headers=ADMIN, json={
        "project_id": project.id, "items": {"方案数": 2}})
    assert plan.status_code == 201, plan.text
    review = client.post(f"{BASE}/ana/reviews", headers=ADMIN, json={
        "run_id": task_id, "plan_id": plan.json()["data"]["plan_id"]})
    assert review.status_code == 201, review.text
    review_id = review.json()["data"]["review_id"]

    submitted = client.post(f"{BASE}/ana/reviews/{review_id}/submit", headers=ADMIN,
                            json={"results": {"方案数": 2}})
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["data"]["state"] == "待复核"

    _grant_signers(gov, session)
    released = client.post(f"{BASE}/ana/reviews/{review_id}/release", headers=ADMIN,
                           json={"reviewer": "u-reviewer", "approver": "u-approver"})
    assert released.status_code == 200, released.text
    assert released.json()["data"]["state"] == "已放行"

    created = client.post(f"{BASE}/rep/reports/from-run", headers=ADMIN,
                          json={"run_id": task_id, "template_version": "simulation-v1"})
    assert created.status_code == 201, created.text

    report = client.get(f"{BASE}/rep/reports/{created.json()['data']['report_id']}",
                        headers=ADMIN)
    assert report.status_code == 200, report.text
    data = report.json()["data"]
    assert data["values"]["运行号"] == task_id
    assert data["values"]["方案一名称"] == "300 q12h"
    assert data["provenance"]["方案一的AUC"].endswith("regimens[0].auc")
    assert data["sections"][0]["title"] == "剂量方案模拟"


def test_结果与SAP不一致时不能放行(client, seeded_engines, project):
    task_id = _run_simulation(client, project.id)
    plan = client.post(f"{BASE}/ana/plans", headers=ADMIN, json={
        "project_id": project.id, "items": {"方案数": 3}})
    review = client.post(f"{BASE}/ana/reviews", headers=ADMIN, json={
        "run_id": task_id, "plan_id": plan.json()["data"]["plan_id"]})
    submitted = client.post(f"{BASE}/ana/reviews/{review.json()['data']['review_id']}/submit",
                            headers=ADMIN, json={"results": {"方案数": 2}})
    assert submitted.status_code == 409, submitted.text
    assert "不一致" in submitted.text

def test_签署人不存在或无权时放行被拒(client, seeded_engines, project, gov, session):
    task_id = _run_simulation(client, project.id)
    plan = client.post(f"{BASE}/ana/plans", headers=ADMIN, json={
        "project_id": project.id, "items": {"方案数": 2}})
    review = client.post(f"{BASE}/ana/reviews", headers=ADMIN, json={
        "run_id": task_id, "plan_id": plan.json()["data"]["plan_id"]})
    review_id = review.json()["data"]["review_id"]
    client.post(f"{BASE}/ana/reviews/{review_id}/submit", headers=ADMIN,
                json={"results": {"方案数": 2}})

    ghost = client.post(f"{BASE}/ana/reviews/{review_id}/release", headers=ADMIN,
                        json={"reviewer": "u-ghost", "approver": "u-ghost2"})
    assert ghost.status_code == 409, ghost.text
    assert "不存在或已停用" in ghost.text

    gov.create_user(user_id="u-nobody", actor="admin")
    session.commit()
    unqualified = client.post(f"{BASE}/ana/reviews/{review_id}/release", headers=ADMIN,
                              json={"reviewer": "u-nobody", "approver": "u-approver"})
    assert unqualified.status_code == 409, unqualified.text
    assert "没有 QG5 放行权限" in unqualified.text
