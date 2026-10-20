# -*- coding: utf-8 -*-
"""通知中心（P1-FE-12）的接口验收。

守四条：
  ① 站内通知（排队超时）与投递记录合并成一条时间线，计数与记录一致；
  ② 通道未配置时如实标出，不伪造「已送达」；
  ③ 重投走同一条 notify 路径，失败也留痕（新增记录 + 审计）；
  ④ 只有能读运行的人能看，只有能调度的人能重投。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}


def _project(client, code: str = "P-NTF") -> str:
    response = client.post(f"{BASE}/prj/projects", headers=ADMIN, json={
        "code": code, "name": f"{code} 项目", "indication": "实体瘤", "region": "NMPA",
        "data_class": "受控", "owner_id": "u-owner", "compliance_owner_id": "u-qa"})
    assert response.status_code == 201, response.text
    return response.json()["data"]["project_id"]


def _seed(project_id: str) -> None:
    """造一条排队超时通知 + 一条投递失败记录（关联到同一任务）。"""
    from pmx.db import get_engine, session_scope
    from pmx.run.models import RunTask
    from pmx.run.observability import NotificationRecord
    from pmx.run.scheduler import TaskNotification

    with session_scope(get_engine()) as session:
        session.add(RunTask(id="task-ntf-1", project_id=project_id, task_type="NCA",
                            engine_code="nca", engine_version="1.0.0",
                            dataset_code="DS-NTF", dataset_version=1, params={},
                            priority="生产", status="排队中",
                            fingerprint="fp-ntf-1", submitted_by="admin"))
        session.add(TaskNotification(id="ntf-1", task_id="task-ntf-1",
                                     project_id=project_id, recipient="u-owner",
                                     kind="queue_timeout",
                                     message="任务 task-ntf-1 已排队超过 60 分钟"))
        session.add(NotificationRecord(task_id="task-ntf-1", recipient="u-owner",
                                       message="任务 task-ntf-1 已排队超过 60 分钟",
                                       delivered=False, error="未配置通知通道"))


def test_通知中心合并站内与投递记录(client):
    project_id = _project(client, "P-NTF-1")
    _seed(project_id)

    body = client.get(f"{BASE}/run/notifications", headers=ADMIN,
                      params={"project_id": project_id}).json()
    items = body["data"]
    assert len(items) == 2
    assert {item["source"] for item in items} == {"queue_timeout", "delivery"}
    assert body["meta"] == {"total": 2, "queue_timeout": 1, "delivery_failures": 1,
                            "channel_configured": False}
    failure = next(item for item in items if item["source"] == "delivery")
    assert failure["status"] == "投递失败"
    assert failure["error"] == "未配置通知通道"


def test_重投失败也留痕(client, audit_reader):
    project_id = _project(client, "P-NTF-2")
    _seed(project_id)
    before = client.get(f"{BASE}/run/notifications", headers=ADMIN,
                        params={"project_id": project_id}).json()
    failure = next(item for item in before["data"] if item["source"] == "delivery")

    response = client.post(f"{BASE}/run/notifications/{failure['record_id']}/retry",
                           headers=ADMIN)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["delivered"] is False
    assert "未配置通知通道" in data["error"]
    assert data["retry_of"] == failure["record_id"]

    after = client.get(f"{BASE}/run/notifications", headers=ADMIN,
                       params={"project_id": project_id}).json()
    assert after["meta"]["total"] == 3, "重投应当新增一条尝试记录，而不是改旧记录"
    assert after["meta"]["delivery_failures"] == 2
    assert any("投递失败" in (event.reason or "")
               for event in audit_reader(object_type="notification"))


def test_无权角色看不到也重投不了(client):
    project_id = _project(client, "P-NTF-3")
    _seed(project_id)
    reviewer = {"X-User-Id": "compliance.officer"}
    assert client.get(f"{BASE}/run/notifications", headers=reviewer,
                      params={"project_id": project_id}).status_code == 403

    body = client.get(f"{BASE}/run/notifications", headers=ADMIN,
                      params={"project_id": project_id}).json()["data"]
    failure = next(item for item in body if item["source"] == "delivery")
    assert client.post(f"{BASE}/run/notifications/{failure['record_id']}/retry",
                       headers=reviewer).status_code == 403


def test_重投不存在的记录返回业务错误(client):
    response = client.post(f"{BASE}/run/notifications/999999/retry", headers=ADMIN)
    assert response.status_code == 409
    assert "通知记录不存在" in response.json()["detail"]
