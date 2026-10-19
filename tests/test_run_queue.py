# -*- coding: utf-8 -*-
"""RUN-02 任务优先级与排队的验收测试。

四条验收：① 已运行任务不被中断 ② 同优先级按项目配额公平分配、超限只排队不拒绝
③ 排队超时通知项目负责人并留痕 ④ 优先级调整有可查审计。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pmx.errors import BusinessRule
from pmx.run.scheduler import QUEUE_SLA, Scheduler
from pmx.run.service import RunService


@pytest.fixture()
def scheduler(session) -> Scheduler:
    return Scheduler(session)


@pytest.fixture()
def verified_engine(run):
    run.register_engine(engine_code="NCA", version="1.0.0", capability={"a": 1},
                        io_contract={"b": 2}, resource_profile={"c": 3}, actor="core")
    run.verify_engine(engine_code="NCA", version="1.0.0", report_ref="QVR-1", actor="qa")
    return "NCA", "1.0.0"


def submit(run, project, *, task_type="NCA", priority="生产", params=None, dataset="DS-RUN"):
    task, _ = run.submit_task(project_id=project.id, task_type=task_type,
                              dataset_code=dataset, dataset_version=1,
                              params=params or {}, actor="u-dm", engine_code="NCA",
                              engine_version="1.0.0", priority=priority)
    return task


def test_优先级高的排在前面(scheduler, run, verified_engine, locked_dataset, project):
    """生产 > 验证 > 探索。"""
    low = submit(run, project, priority="探索", params={"auc_method": "linear"})
    high = submit(run, project, priority="生产", params={"auc_method": "lin_up_log_down"})
    order = [item["task"] for item in scheduler.dispatch_order()]
    assert order.index(high.id) < order.index(low.id)


def test_同优先级按提交时间排队(scheduler, run, verified_engine, locked_dataset, project):
    first = submit(run, project, params={"auc_method": "linear"})
    second = submit(run, project, params={"auc_method": "lin_up_log_down"})
    order = [item["task"] for item in scheduler.dispatch_order()]
    assert order.index(first.id) < order.index(second.id)


def test_已开始运行的任务不被高优先级打断(scheduler, run, verified_engine, locked_dataset, project):
    """验收①。"""
    running_task = submit(run, project, params={"auc_method": "linear"})
    assert scheduler.dispatch(actor="scheduler", limit=1) == [running_task.id]
    urgent = submit(run, project, priority="生产", params={"auc_method": "lin_up_log_down"})
    scheduler.dispatch(actor="scheduler")
    assert run.session.get(type(running_task), running_task.id).status == "运行中"
    assert run.session.get(type(urgent), urgent.id).status == "运行中"      # 新任务照常起


def test_项目配额超限只排队不拒绝(scheduler, run, verified_engine, locked_dataset, project):
    """验收②：超限进排队，请求本身不被拒。"""
    scheduler.set_quota(project_id=project.id, max_running=1, actor="u-pm")
    first = submit(run, project, params={"auc_method": "linear"})
    second = submit(run, project, params={"auc_method": "lin_up_log_down"})
    started = scheduler.dispatch(actor="scheduler")
    assert started == [first.id]
    assert run.session.get(type(second), second.id).status == "排队中"
    held = [i for i in scheduler.dispatch_order() if i["task"] == second.id][0]
    assert held["dispatchable"] is False and "配额已满" in held["held_reason"]


def test_同优先级下多项目公平轮转(scheduler, run, verified_engine, locked_dataset, project, prj, session):
    """验收②：不被单个项目独占，两个项目交替出现。"""
    other = prj.create_project({"code": "P-OTHER", "name": "另一个项目", "indication": "x",
                                "region": "NMPA", "data_class": "受控", "owner_id": "u-owner",
                                "compliance_owner_id": "u-qa"}, actor="u-pm")
    prj.approve_qg0(project_id=other.id, approver="u-approver")
    session.flush()
    a1 = submit(run, project, params={"auc_method": "linear"})
    b1 = submit(run, other, params={"auc_method": "linear"})
    order = [i["project"] for i in scheduler.dispatch_order()]
    assert order[0] != order[1]          # 交替，而不是一个项目连出两条


def test_排队超时通知项目负责人且留痕(scheduler, run, verified_engine, locked_dataset, project):
    """验收③。"""
    task = submit(run, project, params={"auc_method": "linear"})
    scheduler.set_quota(project_id=project.id, max_running=1, actor="u-pm")
    later = submit(run, project, params={"auc_method": "lin_up_log_down"})
    long_ago = datetime.now(timezone.utc) - QUEUE_SLA - timedelta(minutes=5)
    run.session.get(type(later), later.id).created_at = long_ago
    run.session.flush()

    notified = scheduler.notify_overdue()
    assert len(notified) == 1 and notified[0]["task"] == later.id
    assert notified[0]["recipient"] == project.owner_id        # 通知到项目负责人
    notes = scheduler.notifications(project_id=project.id)
    assert len(notes) == 1 and "排队超过" in notes[0].message
    assert scheduler.notify_overdue() == []                    # 不重复通知
    assert task.id != later.id


def test_优先级调整产生可查审计(scheduler, run, verified_engine, locked_dataset, project):
    """验收④。"""
    task = submit(run, project, priority="探索", params={"auc_method": "linear"})
    scheduler.adjust_priority(task_id=task.id, priority="生产", actor="u-pm",
                              reason="临床急需出结果")
    history = scheduler.priority_history(task.id)
    assert history and "生产" in history[0]["after"]
    assert history[0]["reason"] == "临床急需出结果"


def test_配额调整同样留审计(scheduler, run, verified_engine, locked_dataset, project):
    scheduler.set_quota(project_id=project.id, max_running=5, actor="u-pm")
    scheduler.set_quota(project_id=project.id, max_running=2, actor="u-pm")
    from pmx.audit import read_events
    events = [e for e in read_events(run.session, object_type="project_quota")]
    assert len(events) == 2
    assert any('"max_running":2' in (e.after_json or "") for e in events)


def test_非法优先级与非法配额被拒(scheduler, run, verified_engine, locked_dataset, project):
    task = submit(run, project, params={"auc_method": "linear"})
    with pytest.raises(BusinessRule):
        scheduler.adjust_priority(task_id=task.id, priority="特急", actor="u-pm", reason="x")
    with pytest.raises(BusinessRule):
        scheduler.set_quota(project_id=project.id, max_running=0, actor="u-pm")
