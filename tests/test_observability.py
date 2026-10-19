# -*- coding: utf-8 -*-
"""RUN-05 运行日志、监控与通知的验收测试。

① 日志无明文凭据与患者标识（写入脱敏 + 事后扫描） ② 监控故障不影响任务
③ 通知失败不影响流转且留痕 ④ 日志与运行记录一并归档、按任务可检索事件链。
"""

from __future__ import annotations

import pytest

from pmx.errors import PlatformError
from pmx.run.observability import (REDACTED, RunLogger, redact_fields, redact_text)


@pytest.fixture()
def log(session, store) -> RunLogger:
    return RunLogger(session, store)


# ---------------- ① 脱敏与扫描 ----------------

def test_明文凭据在写入前被脱敏(log):
    event = log.log(task_id="t1", stage="调用外部模型", message="使用 key sk-abcdef123456 调用",
                    fields={"api_key": "sk-abcdef123456", "token": "abc12345"})
    assert "sk-abcdef123456" not in event.message and REDACTED in event.message
    assert event.fields["api_key"] == REDACTED and event.fields["token"] == REDACTED
    assert event.redacted >= 3


def test_患者标识在写入前被脱敏(log):
    event = log.log(task_id="t1", stage="数据读取", message="患者 13800138000 的样本",
                    fields={"patient_name": "张三", "身份证": "110101199001011234"})
    assert "13800138000" not in event.message
    assert event.fields["patient_name"] == REDACTED
    assert event.fields["身份证"] == REDACTED


def test_去标识化代号允许保留(log):
    """受试者编号（S1/受试者编号）不是患者标识，日志里必须能保留，否则没法排障。"""
    event = log.log(task_id="t1", stage="分析", message="受试者 S1 拟合完成",
                    fields={"subject_id": "S1", "受试者编号": "S2"})
    assert event.fields["subject_id"] == "S1"
    assert event.fields["受试者编号"] == "S2"
    assert event.redacted == 0


def test_多层嵌套字段同样脱敏():
    safe, hits = redact_fields({"meta": {"db": {"password": "p@ss"}, "note": "张三 13800138000"}})
    assert safe["meta"]["db"]["password"] == REDACTED
    assert "13800138000" not in safe["meta"]["note"]
    assert hits >= 2


def test_扫描器对正常日志零违规(log):
    log.log(task_id="t1", stage="入队", message="任务已入队", project_id="p1",
            fields={"subject_id": "S1", "dataset": "DS-A@1"})
    assert log.scan_logs(project_id="p1") == []


def test_绕过脱敏直写库会被扫描器抓到(log, session):
    """总有人绕过写入路径：所以「命中即不合格」必须能事后查出来。"""
    from pmx.run.observability import RunEvent

    session.add(RunEvent(task_id="t2", project_id="p1", stage="外部组件写入",
                         message="token=sk-leaked999999", fields={"patient_name": "李四"}))
    session.flush()
    violations = log.scan_logs(project_id="p1")
    kinds = {v["kind"] for v in violations}
    assert "credential_value" in kinds and "patient_field" in kinds


# ---------------- ② 监控故障不影响任务 ----------------

def test_监控故障时任务仍能推进(log, monkeypatch):
    def broken(**kwargs):
        raise RuntimeError("日志库不可用")

    monkeypatch.setattr(log, "log", broken)
    assert log.safe_log(task_id="t3", stage="开始", message="x") is None   # 不抛
    log.log.__self__ if False else None                                   # 保持原状
    monkeypatch.undo()
    assert log.log(task_id="t3", stage="完成", message="ok").task_id == "t3"


# ---------------- ③ 通知 ----------------

def test_通知投递成功留记录(session, store):
    sent = []
    logger = RunLogger(session, store, sink=lambda who, msg: sent.append((who, msg)))
    record = logger.notify(task_id="t1", recipient="u-owner", message="任务已完成")
    assert record.delivered is True and sent == [("u-owner", "任务已完成")]


def test_通知投递失败不影响流转且留痕(session, store, audit_reader):
    def broken_sink(who, msg):
        raise ConnectionError("通知网关不可达")

    logger = RunLogger(session, store, sink=broken_sink)
    record = logger.notify(task_id="t1", recipient="u-owner", message="任务已完成")
    assert record.delivered is False and "通知网关不可达" in record.error
    session.commit()
    assert any(e.action == "notify" and e.object_type == "notification"
               for e in audit_reader(object_type="notification"))


def test_未配置通知通道时也不抛错(session, store):
    logger = RunLogger(session, store)
    record = logger.notify(task_id="t1", recipient="u", message="m")
    assert record.delivered is False and "未配置" in record.error


# ---------------- ④ 事件链与归档 ----------------

def test_按任务标识可检索完整事件链(log):
    for stage in ("入队", "开始", "拟合", "完成"):
        log.log(task_id="t9", stage=stage, message=f"{stage}了", project_id="p1",
                engine_ref="NLME@2.1.0")
    chain = log.timeline(task_id="t9")
    assert [e["stage"] for e in chain] == ["入队", "开始", "拟合", "完成"]
    assert all(e["engine_ref"] == "NLME@2.1.0" for e in chain)


def test_指标给出排队与执行时长(log):
    log.log(task_id="t5", stage="入队", message="入队", project_id="p2")
    log.log(task_id="t5", stage="开始", message="开始", project_id="p2")
    log.log(task_id="t5", stage="完成", message="完成", project_id="p2")
    metrics = log.metrics(project_id="p2")
    entry = metrics["per_task"]["t5"]
    assert entry["queue_seconds"] is not None and entry["run_seconds"] is not None
    assert entry["run_seconds"] >= entry["queue_seconds"] >= 0


def test_日志与运行记录一并归档且冻结(log, project):
    log.log(task_id="t7", stage="完成", message="完成", project_id=project.id,
            engine_ref="NCA@1.0.0")
    archived = log.archive(task_id="t7", project_id=project.id,
                           task_record={"status": "成功", "engine_ref": "NCA@1.0.0"})
    assert archived["object_key"].startswith(f"l4/{project.id}/runlogs/t7/")
    refs = log.store.versions(archived["object_key"])
    assert refs and refs[-1].locked            # 归档后内容冻结
    blob = log.store.get(archived["object_key"]).decode("utf-8")
    assert "timeline" in blob and "run_record" in blob


def test_归档未接对象存储时明确报错(session):
    logger = RunLogger(session, None)
    with pytest.raises(RuntimeError):
        logger.archive(task_id="t1", project_id="p1")
