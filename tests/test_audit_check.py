# -*- coding: utf-8 -*-
"""审计链例行校验（P1-COMP-02）的接口验收。

守四条：
  ① 校验结果可追溯：每次 POST 都留下 audit_check 事件（谁、何时、结果、条数）；
  ② GET 只读历史，不触发校验——刷页面不该刷出一串记录；
  ③ 链被篡改时如实报出首个断链 seq，并记 deny；
  ④ 没审计读权限的角色看不到也跑不了。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import func, select, text

from pmx.api.app import API_VERSION
from pmx.audit import AuditEvent
from pmx.db import get_engine, session_scope

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
ROOT = Path(__file__).resolve().parents[1]


def _cli(**overrides: str) -> subprocess.CompletedProcess:
    """用当前测试库跑一次 CLI（模拟 cron 调用）。"""
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"),
           "PMX_DB_URL": str(get_engine().url)}
    env.update(overrides)
    return subprocess.run([sys.executable, "-m", "pmx.gov.audit_check"],
                          capture_output=True, text=True, env=env, cwd=ROOT, timeout=120)


def _max_seq() -> int:
    with session_scope(get_engine()) as session:
        return int(session.execute(select(func.max(AuditEvent.seq))).scalar_one())


def _audit_checks() -> list[AuditEvent]:
    with session_scope(get_engine()) as session:
        return list(session.execute(
            select(AuditEvent).where(AuditEvent.object_type == "audit_check")
            .order_by(AuditEvent.seq)).scalars())


def test_例行校验留下可追溯记录(client):
    response = client.post(f"{BASE}/gov/audit/checks", headers=ADMIN)
    assert response.status_code == 200, response.text
    result = response.json()["data"]
    assert result["ok"] is True and result["broken_seq"] is None
    assert result["checked_events"] >= 1
    assert result["duration_ms"] >= 0

    listing = client.get(f"{BASE}/gov/audit/checks", headers=ADMIN).json()
    assert listing["meta"]["count"] == 1
    latest = listing["meta"]["latest"]
    assert latest["ok"] is True and latest["actor"] == "admin"
    assert latest["checked_events"] == result["checked_events"]

    events = _audit_checks()
    assert len(events) == 1
    assert events[0].action == "verify" and events[0].outcome == "allow"


def test_查询历史不会新增校验记录(client):
    client.post(f"{BASE}/gov/audit/checks", headers=ADMIN)
    before = len(_audit_checks())
    for _ in range(3):
        assert client.get(f"{BASE}/gov/audit/checks", headers=ADMIN).status_code == 200
    assert len(_audit_checks()) == before, "GET 不应触发校验或写记录"


def test_链被篡改时如实报出断链位置(client):
    client.post(f"{BASE}/gov/audit/checks", headers=ADMIN)
    target = _max_seq()
    # 绕过 ORM 的不可改监听，模拟数据库层被直接改动
    with get_engine().begin() as connection:
        connection.execute(text("UPDATE gov_audit_event SET reason = 'tampered' "
                                "WHERE seq = :seq"), {"seq": target})

    response = client.post(f"{BASE}/gov/audit/checks", headers=ADMIN)
    assert response.status_code == 200, response.text
    result = response.json()["data"]
    assert result["ok"] is False
    assert result["broken_seq"] == target

    latest = client.get(f"{BASE}/gov/audit/checks", headers=ADMIN).json()["meta"]["latest"]
    assert latest["ok"] is False and latest["broken_seq"] == target

    denied = [event for event in _audit_checks() if event.outcome == "deny"]
    assert len(denied) == 1
    assert f"seq={target}" in denied[0].reason


def test_无审计读权限的角色被拒(client):
    reviewer = {"X-User-Id": "compliance.officer"}
    assert client.get(f"{BASE}/gov/audit/checks", headers=reviewer).status_code == 403
    assert client.post(f"{BASE}/gov/audit/checks", headers=reviewer).status_code == 403


def test_审计员可以执行例行校验(client):
    client.post(f"{BASE}/gov/users", headers=ADMIN,
                json={"user_id": "u-audit", "display_name": "审计员", "department": "质量"})
    client.post(f"{BASE}/gov/users/u-audit/roles", headers=ADMIN,
                json={"role": "审计员", "scope": "global"})
    response = client.post(f"{BASE}/gov/audit/checks", headers={"X-User-Id": "u-audit"})
    assert response.status_code == 200, response.text
    assert response.json()["data"]["ok"] is True


# ---------------- CLI（cron 入口） ----------------

def test_CLI完整链退出码0并输出JSON(client):
    completed = _cli(PMX_AUDIT_ACTOR="system:nightly")
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout.strip().splitlines()[-1])
    assert payload["ok"] is True and payload["checked_events"] >= 1
    assert any(event.actor_id == "system:nightly" for event in _audit_checks())


def test_CLI断链退出码2(client):
    target = _max_seq()
    with get_engine().begin() as connection:
        connection.execute(text("UPDATE gov_audit_event SET reason = 'tampered' "
                                "WHERE seq = :seq"), {"seq": target})

    completed = _cli()
    assert completed.returncode == 2, completed.stderr
    payload = json.loads(completed.stdout.strip().splitlines()[-1])
    assert payload["ok"] is False and payload["broken_seq"] == target
