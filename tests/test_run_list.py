# -*- coding: utf-8 -*-
"""运行列表与诊断的验收测试。

判据：① 列表只返回本项目的运行；② 没有诊断数据时**返回空并说明原因**，不编造散点；
③ 需要 run.task.read 与项目成员身份。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"


def make_project(client, code: str) -> str:
    response = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                           json={"code": code, "name": f"{code} 项目", "indication": "x",
                                 "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                 "compliance_owner_id": "u-q"})
    return response.json()["data"]["project_id"]


def add_run(project_id: str, *, task_id: str, with_diagnostics: bool = False) -> None:
    from pmx.db import get_engine, session_scope
    from pmx.run.models import RunTask

    params = {"dose": 100.0}
    if with_diagnostics:
        params["diagnostics"] = [{"dv": 9.28, "pred": 9.10}, {"dv": 8.61, "pred": 8.70}]
    with session_scope(get_engine()) as session:
        session.add(RunTask(id=task_id, project_id=project_id, task_type="NCA",
                            engine_code="nca", engine_version="1.0.0",
                            dataset_code="DS-X", dataset_version=1,
                            params=params, priority="生产", status="完成",
                            fingerprint="fp-" + task_id, submitted_by="u-dm"))


def test_运行列表只含本项目(client):
    pid_a = make_project(client, "P-RUN-A")
    pid_b = make_project(client, "P-RUN-B")
    add_run(pid_a, task_id="task-a")
    add_run(pid_b, task_id="task-b")
    data = client.get(f"{BASE}/run/runs", headers={"X-User-Id": "admin"},
                      params={"project_id": pid_a}).json()["data"]
    assert [item["task_id"] for item in data] == ["task-a"]
    assert data[0]["engine"] == "nca@1.0.0"


def test_没有诊断数据时返回空并说明(client):
    pid = make_project(client, "P-RUN-C")
    add_run(pid, task_id="task-c")
    body = client.get(f"{BASE}/run/tasks/task-c/diagnostics",
                      headers={"X-User-Id": "admin"}).json()
    assert body["data"]["points"] == []
    assert "未回传" in body["meta"]["reason"]


def test_有诊断数据时返回点集(client):
    pid = make_project(client, "P-RUN-D")
    add_run(pid, task_id="task-d", with_diagnostics=True)
    body = client.get(f"{BASE}/run/tasks/task-d/diagnostics",
                      headers={"X-User-Id": "admin"}).json()
    assert len(body["data"]["points"]) == 2
    assert body["data"]["points"][0]["dv"] == 9.28


def test_运行不存在时给业务错误(client):
    response = client.get(f"{BASE}/run/tasks/nope/diagnostics",
                          headers={"X-User-Id": "admin"})
    assert response.status_code == 409


def test_需要认证(client):
    assert client.get(f"{BASE}/run/runs", params={"project_id": "x"}).status_code == 401
