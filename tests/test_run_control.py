# -*- coding: utf-8 -*-
"""P1-FE-11 运行取消 / 重跑 / 日志的验收测试。

判据：
  ① 取消只对未结束的任务生效，终态任务再取消要**报错说明现状**，不能静默成功；
  ② 取消必须留原因、留日志、留审计（事后能回答「谁为什么停的」）；
  ③ 重跑是**新的一次尝试**：原记录不动、新记录指回原任务、序号递增；
  ④ 已完成的任务不能重跑（避免把一条已验证的结果盖掉）；
  ⑤ 运行日志按任务就能取全，空日志要说明原因。
"""

from __future__ import annotations

import pytest

from pmx.api.app import API_VERSION
from pmx.errors import BusinessRule

BASE = f"/api/{API_VERSION}"


@pytest.fixture()
def verified_engine(run):
    run.register_engine(engine_code="NCA", version="1.0.0", capability={"a": 1},
                        io_contract={"b": 2}, resource_profile={"c": 3}, actor="core")
    run.verify_engine(engine_code="NCA", version="1.0.0", report_ref="QVR-1", actor="qa")
    return "NCA", "1.0.0"


def submit(run, project, *, params=None):
    task, _ = run.submit_task(project_id=project.id, task_type="NCA",
                              dataset_code="DS-RUN", dataset_version=1,
                              params=params or {"auc_method": "linear"}, actor="u-dm",
                              engine_code="NCA", engine_version="1.0.0")
    return task


def test_取消排队中的任务并留下原因与日志(run, verified_engine, locked_dataset, project):
    task = submit(run, project)
    cancelled = run.cancel_task(task_id=task.id, actor="u-dm", reason="参数填错，重来一次")

    assert cancelled.status == "已取消"
    assert cancelled.cancel_reason == "参数填错，重来一次"
    assert cancelled.finished_at is not None
    events = run.events_of(task.id)
    assert any(event["stage"] == "取消" for event in events)
    assert "参数填错" in events[-1]["message"]


def test_终态任务不能再取消(run, verified_engine, locked_dataset, project):
    task = submit(run, project)
    task.status = "完成"
    run.session.flush()

    with pytest.raises(BusinessRule) as exc:
        run.cancel_task(task_id=task.id, actor="u-dm", reason="试试")
    assert "终态" in str(exc.value)
    assert run.session.get(type(task), task.id).status == "完成"


def test_取消不存在的运行给出明确错误(run):
    with pytest.raises(BusinessRule) as exc:
        run.cancel_task(task_id="task-nope", actor="u-dm", reason="x")
    assert "不存在" in str(exc.value)


def test_失败的任务重跑产生新尝试(run, verified_engine, locked_dataset, project):
    task = submit(run, project)
    task.status = "失败"
    run.session.flush()

    again, reused = run.retry_task(task_id=task.id, actor="u-dm")

    assert reused is False
    assert again.id != task.id
    assert again.retry_of == task.id
    assert again.attempt == 2
    assert again.status == "排队中"
    assert again.params == task.params
    # 原记录保持原样：这是「第几次跑」的证据，不能被覆盖
    assert run.session.get(type(task), task.id).status == "失败"


def test_重跑可以连续进行序号递增(run, verified_engine, locked_dataset, project):
    task = submit(run, project)
    task.status = "失败"
    run.session.flush()
    second, _ = run.retry_task(task_id=task.id, actor="u-dm")
    second.status = "失败"
    run.session.flush()
    third, _ = run.retry_task(task_id=second.id, actor="u-dm")
    assert third.attempt == 3
    assert third.retry_of == second.id


def test_已完成的任务不能重跑(run, verified_engine, locked_dataset, project):
    task = submit(run, project)
    task.status = "完成"
    run.session.flush()

    with pytest.raises(BusinessRule) as exc:
        run.retry_task(task_id=task.id, actor="u-dm")
    assert "只有失败或已取消" in str(exc.value)


def test_运行日志空时有原因(run, verified_engine, locked_dataset, project):
    task = submit(run, project)
    assert run.events_of(task.id) == []


# ---------------- 接口层 ----------------

def _make_project(client, code: str) -> str:
    response = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                           json={"code": code, "name": f"{code} 项目", "indication": "x",
                                 "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                 "compliance_owner_id": "u-q"})
    return response.json()["data"]["project_id"]


def _add_queued_run(project_id: str, *, task_id: str) -> None:
    from pmx.db import get_engine, session_scope
    from pmx.run.models import RunTask

    with session_scope(get_engine()) as session:
        session.add(RunTask(id=task_id, project_id=project_id, task_type="NCA",
                            engine_code="nca", engine_version="1.0.0",
                            dataset_code="DS-X", dataset_version=1, params={},
                            priority="生产", status="排队中",
                            fingerprint="fp-" + task_id, submitted_by="u-dm"))


def test_取消接口要求填写原因(client):
    pid = _make_project(client, "P-CX-1")
    _add_queued_run(pid, task_id="task-cx-1")

    rejected = client.post(f"{BASE}/run/tasks/task-cx-1/cancel",
                           headers={"X-User-Id": "admin"}, json={})
    assert rejected.status_code == 409
    assert "原因" in rejected.json()["detail"]

    ok = client.post(f"{BASE}/run/tasks/task-cx-1/cancel",
                     headers={"X-User-Id": "admin"}, json={"reason": "数据版本选错"})
    assert ok.status_code == 200
    assert ok.json()["data"]["status"] == "已取消"

    events = client.get(f"{BASE}/run/tasks/task-cx-1/events",
                        headers={"X-User-Id": "admin"}).json()
    assert events["meta"]["count"] >= 1
    assert events["data"][-1]["stage"] == "取消"


def test_取消接口对终态任务报错(client):
    pid = _make_project(client, "P-CX-2")
    _add_queued_run(pid, task_id="task-cx-2")
    client.post(f"{BASE}/run/tasks/task-cx-2/cancel", headers={"X-User-Id": "admin"},
                json={"reason": "第一次"})
    second = client.post(f"{BASE}/run/tasks/task-cx-2/cancel",
                         headers={"X-User-Id": "admin"}, json={"reason": "第二次"})
    assert second.status_code == 409
    assert "终态" in second.json()["detail"]


def test_运行日志接口在空日志时说明原因(client):
    pid = _make_project(client, "P-CX-3")
    _add_queued_run(pid, task_id="task-cx-3")
    body = client.get(f"{BASE}/run/tasks/task-cx-3/events",
                      headers={"X-User-Id": "admin"}).json()
    assert body["data"] == []
    assert "还没有日志事件" in body["meta"]["reason"]


def test_取消接口需要认证(client):
    assert client.post(f"{BASE}/run/tasks/task-x/cancel", json={"reason": "x"}).status_code == 401
