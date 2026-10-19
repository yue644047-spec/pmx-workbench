# -*- coding: utf-8 -*-
"""RUN-05 运行日志、监控与通知。

对齐 V2.1 验收标准：
  ① 日志扫描**无明文凭据与患者标识**，命中即视为不合格；
  ② 监控组件故障时任务仍能继续执行并推进状态；
  ③ 通知投递失败不影响任务状态流转，且失败事件留痕；
  ④ 运行日志与运行记录一并归档，可按任务标识检索到完整事件链。

设计取舍：日志**先脱敏再落库**（默认路径就不可能违规），同时提供**独立扫描器**
（`scan_logs`）——因为总有人绕过写入路径（直连数据库、外部组件写日志），
所以「命中即不合格」必须能事后查出来，而不是只靠写入时拦。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from sqlalchemy import JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..gov.models import utcnow
from ..storage import ObjectStore

REDACTED = "[已脱敏]"

# 明文凭据特征（键名 + 值形态）
CREDENTIAL_KEY = re.compile(
    r"(pass(word)?|secret|token|api[_-]?key|authorization|credential|cookie|session[_-]?id)",
    re.I)
CREDENTIAL_VALUE = re.compile(
    r"(sk-[A-Za-z0-9]{8,}|Bearer\s+[A-Za-z0-9._\-]{8,}|AKIA[0-9A-Z]{12,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----)")

# 患者标识特征（键名 + 值形态）
PATIENT_KEY = re.compile(
    r"(patient|subject|受试者|患者|姓名|name|id[_-]?card|身份证|病案号|mrn|"
    r"phone|mobile|手机|telephone|address|住址|email|邮箱)", re.I)
PATIENT_VALUE = re.compile(
    r"(\b\d{15,18}[0-9Xx]\b|\b1[3-9]\d{9}\b|[\w.\-]+@[\w\-]+\.[A-Za-z]{2,})")

# 允许出现在日志里的标识：受试者编号这类**去标识化**的代号
ALLOWED_ID = re.compile(r"^(S\d+|SUBJ[-_]?\d+|受试者编号)$", re.I)

LEVELS = ("debug", "info", "warn", "error")

NotifySink = Callable[[str, str], None]      # (recipient, message) → None；失败即抛


class RunEvent(Base):
    __tablename__ = "run_event"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[str] = mapped_column(index=True, default="")
    project_id: Mapped[str] = mapped_column(index=True, default="")
    stage: Mapped[str] = mapped_column(default="")
    level: Mapped[str] = mapped_column(default="info")
    message: Mapped[str] = mapped_column(default="")
    fields: Mapped[dict] = mapped_column(JSON, default=dict)
    engine_ref: Mapped[str] = mapped_column(default="")
    redacted: Mapped[int] = mapped_column(default=0)     # 本次脱敏了几处
    occurred_at: Mapped[datetime] = mapped_column(default=utcnow)


class NotificationRecord(Base):
    __tablename__ = "run_notification_record"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[str] = mapped_column(index=True, default="")
    recipient: Mapped[str] = mapped_column(default="")
    message: Mapped[str] = mapped_column(default="")
    delivered: Mapped[bool] = mapped_column(default=False)
    error: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class RunLogger:
    def __init__(self, session, store: ObjectStore | None = None,
                 sink: NotifySink | None = None) -> None:
        self.session = session
        self.store = store
        self.sink = sink
        self.audit = AuditTrail(session)

    # ---------------- 日志（① 先脱敏再落库） ----------------

    def log(self, *, task_id: str, stage: str, message: str,
            fields: dict[str, Any] | None = None, level: str = "info",
            project_id: str = "", engine_ref: str = "", trace_id: str = "") -> RunEvent:
        if level not in LEVELS:
            raise ValueError(f"未知日志级别：{level}")
        safe_message, hits_message = redact_text(message)
        safe_fields, hits_fields = redact_fields(fields or {})
        event = RunEvent(task_id=task_id, project_id=project_id, stage=stage, level=level,
                         message=safe_message, fields=safe_fields, engine_ref=engine_ref,
                         redacted=hits_message + hits_fields)
        self.session.add(event)
        self.session.flush()
        return event

    def safe_log(self, **kwargs: Any) -> RunEvent | None:
        """② 监控/日志故障不得影响任务：任何异常都吞掉并降级到标准错误输出。"""
        try:
            return self.log(**kwargs)
        except Exception as exc:                     # pragma: no cover - 故障路径
            print(f"[runlog-degraded] {type(exc).__name__}: {exc}", file=sys.stderr)
            return None

    def timeline(self, *, task_id: str) -> list[dict[str, Any]]:
        """④ 按任务标识检索完整事件链。"""
        rows = list(self.session.execute(
            select(RunEvent).where(RunEvent.task_id == task_id)
            .order_by(RunEvent.occurred_at, RunEvent.id)).scalars())
        return [{"at": r.occurred_at.isoformat(), "stage": r.stage, "level": r.level,
                 "message": r.message, "fields": r.fields, "engine_ref": r.engine_ref,
                 "redacted": r.redacted} for r in rows]

    # ---------------- 扫描器（① 命中即不合格） ----------------

    def scan_logs(self, *, project_id: str | None = None) -> list[dict[str, Any]]:
        stmt = select(RunEvent)
        if project_id:
            stmt = stmt.where(RunEvent.project_id == project_id)
        violations = []
        for row in self.session.execute(stmt).scalars():
            for kind, where, text in _scan_event(row):
                violations.append({"event_id": row.id, "task_id": row.task_id,
                                   "kind": kind, "where": where, "text": text[:80]})
        return violations

    # ---------------- 指标 ----------------

    def metrics(self, *, project_id: str) -> dict[str, Any]:
        """排队时长、执行时长、阶段耗时：给容量复盘与 SLO 用。"""
        events = list(self.session.execute(
            select(RunEvent).where(RunEvent.project_id == project_id)
            .order_by(RunEvent.task_id, RunEvent.occurred_at)).scalars())
        per_task: dict[str, dict[str, Any]] = {}
        for event in events:
            entry = per_task.setdefault(event.task_id, {"stages": {}, "queue_seconds": None,
                                                        "run_seconds": None})
            entry["stages"].setdefault(event.stage, event.occurred_at.isoformat())
            if event.stage == "入队":
                entry["queued_at"] = event.occurred_at
            elif event.stage == "开始" and entry.get("queued_at"):
                entry["queue_seconds"] = (event.occurred_at - entry["queued_at"]).total_seconds()
            elif event.stage in ("完成", "失败") and entry.get("queued_at"):
                entry["run_seconds"] = (event.occurred_at - entry["queued_at"]).total_seconds()
        for entry in per_task.values():
            entry.pop("queued_at", None)
        return {"project_id": project_id, "tasks": len(per_task), "per_task": per_task}

    # ---------------- 通知（③ 失败不影响流转） ----------------

    def notify(self, *, task_id: str, recipient: str, message: str,
               trace_id: str = "") -> NotificationRecord:
        delivered, error = False, ""
        if self.sink is None:
            error = "未配置通知通道"
        else:
            try:
                self.sink(recipient, message)
                delivered = True
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
        record = NotificationRecord(task_id=task_id, recipient=recipient, message=message,
                                    delivered=delivered, error=error)
        self.session.add(record)
        self.session.flush()
        if not delivered:
            # ③ 失败事件留痕，但**不抛错**：任务状态照常推进
            self.audit.record(actor_id="system", action="notify", object_type="notification",
                              object_id=str(record.id), reason=f"投递失败：{error}",
                              after={"task": task_id, "recipient": recipient,
                                     "delivered": False}, trace_id=trace_id)
            self.session.flush()
        return record

    def notifications(self, *, task_id: str) -> list[NotificationRecord]:
        return list(self.session.execute(
            select(NotificationRecord).where(NotificationRecord.task_id == task_id)).scalars())

    # ---------------- 归档（④） ----------------

    def archive(self, *, task_id: str, project_id: str, actor: str = "system",
                task_record: dict[str, Any] | None = None) -> dict[str, Any]:
        """把日志与运行记录一并归档到 L4（内容冻结），供复现与排障取证。"""
        if self.store is None:
            raise RuntimeError("未接对象存储，无法归档运行日志")
        payload = json.dumps({"task_id": task_id,
                              "run_record": task_record or {},
                              "timeline": self.timeline(task_id=task_id)},
                             sort_keys=True, ensure_ascii=False, indent=1).encode("utf-8")
        digest = hashlib.sha256(payload).hexdigest()
        key = f"l4/{project_id}/runlogs/{task_id}/{digest[:12]}.json"
        ref = self.store.put(key, payload, content_type="application/json", lock=True)
        self.audit.record(actor_id=actor, action="export", object_type="run_log_archive",
                          object_id=task_id,
                          after={"object": f"{ref.key}@v{ref.version}",
                                 "content_hash": digest, "events": len(self.timeline(task_id=task_id))})
        self.session.flush()
        return {"object_key": ref.key, "version": ref.version, "content_hash": digest}


# ---------------- 脱敏与扫描 ----------------

def redact_text(text: str) -> tuple[str, int]:
    hits = 0
    for pattern in (CREDENTIAL_VALUE, PATIENT_VALUE):
        text, count = pattern.subn(REDACTED, text)
        hits += count
    return text, hits


def redact_fields(fields: dict[str, Any]) -> tuple[dict[str, Any], int]:
    safe: dict[str, Any] = {}
    hits = 0
    for key, value in fields.items():
        if CREDENTIAL_KEY.search(key):
            safe[key] = REDACTED
            hits += 1
            continue
        if PATIENT_KEY.search(key):
            text = str(value)
            if ALLOWED_ID.match(text.strip()):
                safe[key] = value            # 去标识化代号（S1/受试者编号）允许保留
                continue
            safe[key] = REDACTED
            hits += 1
            continue
        if isinstance(value, str):
            cleaned, count = redact_text(value)
            safe[key], hits = cleaned, hits + count
        elif isinstance(value, dict):
            nested, count = redact_fields(value)
            safe[key], hits = nested, hits + count
        else:
            safe[key] = value
    return safe, hits


def _scan_event(row: RunEvent) -> Iterable[tuple[str, str, str]]:
    """检查一条已落库的事件是否含明文凭据或患者标识。"""
    if CREDENTIAL_VALUE.search(row.message):
        yield "credential_value", "message", row.message
    if PATIENT_VALUE.search(row.message):
        yield "patient_identifier", "message", row.message
    for key, value in (row.fields or {}).items():
        text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
        if CREDENTIAL_KEY.search(key) and text != REDACTED:
            yield "credential_field", key, text
        if PATIENT_KEY.search(key) and text != REDACTED and not ALLOWED_ID.match(text.strip()):
            yield "patient_field", key, text
        if CREDENTIAL_VALUE.search(text) or PATIENT_VALUE.search(text):
            yield "sensitive_value", key, text
