# -*- coding: utf-8 -*-
"""运行队列执行器的验收：排队任务要真的被算掉，结果要落库。

守四条：
  ① 提交 → 排队 → 执行 → 完成，任务状态与结果都能从接口查到；
  ② 数据集由执行器自己读，调用方不必把整份数据塞进请求；
  ③ 引擎失败不外抛：状态为失败，原因写进任务与运行事件；
  ④ 引擎在排队期间被停用/撤销验证，执行时仍会拒绝。
"""

from __future__ import annotations

import pytest

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}


@pytest.fixture()
def seeded_engines(seeded):
    """测试库默认不装引擎：需要跑队列的用例显式装一次，避免和注册类用例撞重复。"""
    from pmx.bootstrap import _register_engines

    _register_engines(seeded, {})
    seeded.commit()
    return seeded


def _submit(client, project_id, task_type="NCA", params=None, code="DS-RUN"):
    response = client.post(f"{BASE}/run/tasks", headers=ADMIN, json={
        "project_id": project_id, "task_type": task_type, "dataset_code": code,
        "dataset_version": 1, "params": params or {}, "priority": "生产"})
    assert response.status_code == 201, response.text
    return response.json()["data"]["task_id"]


def test_排队任务被真正执行并落结果(seeded_engines, client, project, locked_dataset):
    task_id = _submit(client, project.id)
    queued = client.get(f"{BASE}/run/runs", headers=ADMIN,
                        params={"project_id": project.id}).json()["data"]
    assert queued[0]["status"] == "排队中"

    dispatch = client.post(f"{BASE}/run/queue/dispatch", headers=ADMIN,
                           json={"limit": 1})
    assert dispatch.status_code == 200, dispatch.text
    done = dispatch.json()["data"][0]
    assert done["task_id"] == task_id
    assert done["status"] == "完成", done
    assert done["result"]["subjects"][0]["subject"] == "S1"

    task = client.get(f"{BASE}/run/tasks/{task_id}", headers=ADMIN).json()["data"]
    assert task["status"] == "完成"
    assert task["result"]["subjects"]
    assert task["failure"] == ""

    events = client.get(f"{BASE}/run/tasks/{task_id}/events", headers=ADMIN).json()["data"]
    stages = [item["stage"] for item in events]
    assert "开始" in stages and "结束" in stages


def test_引擎失败不外抛_状态与原因都落库(seeded_engines, client, project, locked_dataset):
    task_id = _submit(client, project.id, task_type="QSP", params={"volume": 0.0})
    result = client.post(f"{BASE}/run/queue/dispatch", headers=ADMIN,
                         json={"limit": 1}).json()["data"][0]
    assert result["task_id"] == task_id
    assert result["status"] == "失败", result
    assert "volume" in result["failure"] or "必须为正" in result["failure"]
    task = client.get(f"{BASE}/run/tasks/{task_id}", headers=ADMIN).json()["data"]
    assert task["status"] == "失败" and task["failure"]


def test_排队期间引擎被停用_执行时拒绝(seeded_engines, client, project, locked_dataset, session):
    from pmx.run.service import RunService

    task_id = _submit(client, project.id, task_type="NCA")
    RunService(session).disable_engine(engine_code="NCA", version="1.0.0", actor="admin")
    session.commit()

    result = client.post(f"{BASE}/run/queue/dispatch", headers=ADMIN,
                         json={"limit": 1}).json()["data"][0]
    assert result["status"] == "失败", result
    assert "停用" in result["failure"] or "验证" in result["failure"]


def test_worker单轮执行(seeded_engines, project, locked_dataset, session):
    from pmx.run.service import RunService
    from pmx.worker import run_once

    task, _ = RunService(session).submit_task(
        project_id=project.id, task_type="NCA", dataset_code="DS-RUN",
        dataset_version=1, params={}, actor="u-dm")
    session.commit()

    handled = run_once(limit=5)
    assert task.id in handled
    session.expire_all()
    refreshed = RunService(session).task_of(task.id)
    assert refreshed.status == "完成", refreshed.failure_detail
    assert refreshed.result_json["parameters"]["subjects"]

def test_模拟任务不绑定数据集且结果可追溯(seeded_engines, client, project):
    import json

    params = {"model": {"v1": 35.0, "cl": 2.8},
              "regimens": [
                  {"name": "A", "doses": [{"amount": 300.0}], "t_end": 24.0, "points": 25},
                  {"name": "B", "doses": [{"amount": 150.0}], "t_end": 24.0, "points": 25}],
              "simulation": {"subjects": 20, "seed": 3, "omega": {"cl": 0.2},
                             "target": {"metric": "auc", "min": 50.0}}}
    submitted = client.post(f"{BASE}/run/tasks", headers=ADMIN, json={
        "project_id": project.id, "task_type": "模型模拟", "engine_code": "MODEL",
        "params": params, "priority": "生产"})
    assert submitted.status_code == 201, submitted.text
    task_id = submitted.json()["data"]["task_id"]

    executed = client.post(f"{BASE}/run/tasks/{task_id}/execute", headers=ADMIN)
    assert executed.status_code == 200, executed.text
    data = executed.json()["data"]
    assert data["status"] == "完成", data
    assert len(data["result"]["regimens"]) == 2
    assert data["result"]["regimens"][0]["simulation"]["pta"] >= 0

    detail = client.get(f"{BASE}/run/tasks/{task_id}", headers=ADMIN).json()["data"]
    assert detail["status"] == "完成" and detail["dataset"] == ""
    assert detail["result"]["regimens"]

    runs = client.get(f"{BASE}/run/runs", headers=ADMIN,
                      params={"project_id": project.id}).json()["data"]
    assert runs[0]["task_id"] == task_id and runs[0]["status"] == "完成"
    assert runs[0]["dataset"] == ""


def test_数据类任务缺数据集被拒(seeded_engines, client, project):
    rejected = client.post(f"{BASE}/run/tasks", headers=ADMIN, json={
        "project_id": project.id, "task_type": "NCA", "params": {}})
    assert rejected.status_code == 409, rejected.text
    assert "需要锁库数据集" in rejected.text
