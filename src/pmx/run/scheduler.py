# -*- coding: utf-8 -*-
"""RUN-02 任务优先级与排队（含项目配额与排队超时通知）。

对齐 V2.1 验收标准：
  ① 高优先级任务提交后，**已开始运行的任务不被中断**，只影响后续调度顺序；
  ② 同优先级下各项目按配额公平分配，单项目超限时任务**进入排队而非被拒绝**；
  ③ 排队超时的任务向项目负责人发出通知，且通知记录留痕；
  ④ 每次优先级调整都产生一条可查询的审计记录。

队列状态落 Redis（生产），本地为业务库适配；本模块只依赖 RunTask 的状态字段，
所以换成 Redis Stream 时调度语义不用改。
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..errors import BusinessRule, PlatformError
from ..gov.models import utcnow
from ..prj.models import Project
from .models import PRIORITIES, TASK_QUEUED, TASK_RUNNING, Engine, RunTask

DEFAULT_QUOTA = 3                      # 单项目同时运行上限（未配置时的保守默认）
QUEUE_SLA = timedelta(hours=1)         # 排队多久算超时，可调
NOTIFY_KIND = "queue_timeout"


def _new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


class ProjectQuota(Base):
    """单项目并发配额。超限不是拒绝，是排队（验收②）。"""

    __tablename__ = "run_project_quota"

    project_id: Mapped[str] = mapped_column(primary_key=True)
    max_running: Mapped[int] = mapped_column(default=DEFAULT_QUOTA)
    updated_by: Mapped[str] = mapped_column(default="")
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class TaskNotification(Base):
    """排队超时通知记录（验收③：通知本身也要留痕）。"""

    __tablename__ = "run_notification"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("ntf"))
    task_id: Mapped[str] = mapped_column(index=True)
    project_id: Mapped[str] = mapped_column(index=True)
    recipient: Mapped[str] = mapped_column(default="")
    kind: Mapped[str] = mapped_column(default=NOTIFY_KIND)
    message: Mapped[str] = mapped_column(default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Scheduler:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)

    # ---------------- 配额 ----------------

    def set_quota(self, *, project_id: str, max_running: int, actor: str,
                  trace_id: str = "") -> ProjectQuota:
        if max_running < 1:
            raise BusinessRule("项目配额至少为 1；要停止调度请停用项目而不是把配额设为 0")
        quota = self.session.get(ProjectQuota, project_id)
        before = quota.max_running if quota else DEFAULT_QUOTA
        if quota is None:
            quota = ProjectQuota(project_id=project_id, max_running=max_running, updated_by=actor)
            self.session.add(quota)
        else:
            quota.max_running = max_running
            quota.updated_by = actor
            quota.updated_at = utcnow()
        self.audit.record(actor_id=actor, action="update", object_type="project_quota",
                          object_id=project_id, trace_id=trace_id,
                          before={"max_running": before},
                          after={"max_running": max_running})
        self.session.flush()
        return quota

    def quota_of(self, project_id: str) -> int:
        quota = self.session.get(ProjectQuota, project_id)
        return quota.max_running if quota else DEFAULT_QUOTA

    # ---------------- 优先级调整（验收④） ----------------

    def adjust_priority(self, *, task_id: str, priority: str, actor: str, reason: str,
                        trace_id: str = "") -> RunTask:
        if priority not in PRIORITIES:
            raise BusinessRule(f"未知优先级：{priority}（限 {PRIORITIES}）")
        task = self.session.get(RunTask, task_id)
        if task is None:
            raise PlatformError(f"任务不存在：{task_id}")
        before = task.priority
        task.priority = priority
        self.audit.record(actor_id=actor, action="update", object_type="run_task",
                          object_id=task.id, trace_id=trace_id, reason=reason or "调整优先级",
                          before={"priority": before}, after={"priority": priority})
        self.session.flush()
        return task

    def priority_history(self, task_id: str) -> list[dict[str, Any]]:
        """优先级调整的审计记录可查（验收④）。"""
        from ..audit import read_events

        return [{"at": e.occurred_at.isoformat(), "actor": e.actor_id,
                 "before": e.before_json, "after": e.after_json, "reason": e.reason}
                for e in read_events(self.session, object_type="run_task", object_id=task_id)
                if e.action == "update"]

    # ---------------- 调度 ----------------

    def pending(self) -> list[RunTask]:
        """排队中的任务：按优先级、再按提交时间排序。"""
        order = {p: i for i, p in enumerate(PRIORITIES)}
        rows = list(self.session.execute(
            select(RunTask).where(RunTask.status == TASK_QUEUED)).scalars())
        return sorted(rows, key=lambda t: (order.get(t.priority, 99), t.created_at))

    def running(self) -> list[RunTask]:
        return list(self.session.execute(
            select(RunTask).where(RunTask.status == TASK_RUNNING)).scalars())

    def dispatch_order(self) -> list[dict[str, Any]]:
        """给出调度顺序：优先级分层，同层内按项目配额**公平轮转**（验收②）。"""
        order = {p: i for i, p in enumerate(PRIORITIES)}
        running_count: dict[str, int] = {}
        for task in self.running():
            running_count[task.project_id] = running_count.get(task.project_id, 0) + 1

        queue: list[dict[str, Any]] = []
        for priority in PRIORITIES:
            layer = [t for t in self.pending() if t.priority == priority]
            buckets: dict[str, list[RunTask]] = {}
            for task in layer:                     # 层内按项目分桶，桶内保持提交时间序
                buckets.setdefault(task.project_id, []).append(task)
            # 轮转：每轮各项目取一个，保证同优先级下不被单个项目独占
            projects = sorted(buckets, key=lambda p: (order[priority], buckets[p][0].created_at))
            while any(buckets[p] for p in projects):
                for project in projects:
                    if not buckets[project]:
                        continue
                    task = buckets[project].pop(0)
                    used = running_count.get(project, 0)
                    quota = self.quota_of(project)
                    queue.append({
                        "task": task.id, "priority": task.priority,
                        "project": project, "position": len(queue) + 1,
                        "project_running": used, "quota": quota,
                        "dispatchable": used < quota,
                        "held_reason": "" if used < quota else "项目并发配额已满，继续排队（不拒绝）",
                    })
                    if used < quota:               # 占位：同一轮里该项目已被计入
                        running_count[project] = used + 1
        return queue

    def dispatch(self, *, actor: str = "scheduler", limit: int | None = None,
                 trace_id: str = "") -> list[str]:
        """把可调度的排队任务置为「运行中」。**不动已经在跑的任务**（验收①）。"""
        started: list[str] = []
        for item in self.dispatch_order():
            if not item["dispatchable"]:
                continue
            if limit is not None and len(started) >= limit:
                break
            task = self.session.get(RunTask, item["task"])
            if task is None or task.status != TASK_QUEUED:
                continue                              # 状态已被别人改过，跳过
            task.status = TASK_RUNNING
            # 记开始时间：列表里的「用时」只能靠它算，不能拿创建时间凑，
            # 否则排队等待会被算进执行时长，看起来像引擎慢。
            from ..gov.models import utcnow
            task.started_at = task.started_at or utcnow()
            started.append(task.id)
            self.audit.record(actor_id=actor, action="update", object_type="run_task",
                              object_id=task.id, trace_id=trace_id,
                              reason="调度启动", after={"status": TASK_RUNNING,
                                                        "priority": task.priority})
        self.session.flush()
        return started

    # ---------------- 排队超时通知（验收③） ----------------

    def notify_overdue(self, *, sla: timedelta = QUEUE_SLA, actor: str = "scheduler",
                       now: datetime | None = None) -> list[dict[str, Any]]:
        now = now or datetime.now(timezone.utc)
        notified: list[dict[str, Any]] = []
        for task in self.pending():
            stamp = task.created_at if task.created_at.tzinfo else task.created_at.replace(
                tzinfo=timezone.utc)
            if now - stamp <= sla:
                continue
            if self._already_notified(task.id):
                continue
            project = self.session.get(Project, task.project_id)
            owner = project.owner_id if project else ""
            message = (f"任务 {task.id}（{task.task_type}，优先级 {task.priority}）"
                       f"已排队超过 {int(sla.total_seconds() // 60)} 分钟，仍未开始运行")
            note = TaskNotification(task_id=task.id, project_id=task.project_id,
                                    recipient=owner, kind=NOTIFY_KIND, message=message,
                                    meta={"waited_minutes": int((now - stamp).total_seconds() // 60),
                                          "priority": task.priority})
            self.session.add(note)
            self.audit.record(actor_id=actor, action="notify", object_type="run_task",
                              object_id=task.id, reason=message,
                              after={"recipient": owner, "kind": NOTIFY_KIND})
            notified.append({"task": task.id, "recipient": owner, "message": message})
        self.session.flush()
        return notified

    def notifications(self, *, project_id: str | None = None) -> list[TaskNotification]:
        stmt = select(TaskNotification)
        if project_id:
            stmt = stmt.where(TaskNotification.project_id == project_id)
        return list(self.session.execute(stmt.order_by(TaskNotification.created_at)).scalars())

    def _already_notified(self, task_id: str) -> bool:
        return self.session.execute(
            select(TaskNotification).where(TaskNotification.task_id == task_id,
                                           TaskNotification.kind == NOTIFY_KIND)
        ).scalars().first() is not None


def queue_snapshot(session) -> dict[str, Any]:
    """队列快照：给运维与项目管理看的一屏。"""
    scheduler = Scheduler(session)
    return {"running": [{"task": t.id, "project": t.project_id, "priority": t.priority}
                        for t in scheduler.running()],
            "queue": scheduler.dispatch_order()}
