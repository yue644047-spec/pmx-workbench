# -*- coding: utf-8 -*-
"""审计链并发写入的验收。

`seq` 是「读最后一条 + 1」算出来的：两个事务同时读到同一个号、先后提交，
第二条会撞 `UNIQUE(gov_audit_event.seq)`。2026-10-19 在映射屏上真实撞过
（`/ext/mapping/catalog` 与相邻请求并发，直接 500）。

修法是让锁**持有到事务结束**（不是只到 flush）：DEV 用进程内锁，
PostgreSQL 用 `pg_advisory_xact_lock`。这条用例就是那个回归点。
"""

from __future__ import annotations

import threading

from sqlalchemy import select

from pmx.audit import AuditEvent, AuditImmutable, AuditTrail, verify_chain
from pmx.db import create_all, make_engine, session_scope, use_engine


def _engine(tmp_path):
    engine = make_engine(f"sqlite+pysqlite:///{tmp_path / 'audit-race.db'}")
    create_all(engine)
    use_engine(engine)
    return engine


def test_并发写入不撞号且链完整(tmp_path):
    engine = _engine(tmp_path)
    errors: list[BaseException] = []

    def worker(index: int) -> None:
        try:
            with session_scope(engine) as session:
                AuditTrail(session).record(actor_id=f"u{index}", action="read",
                                           object_type="probe", object_id=f"obj-{index}")
        except BaseException as exc:            # noqa: BLE001 记录所有异常给断言看
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == [], f"并发写入出现异常：{errors[:3]}"
    with session_scope(engine) as session:
        rows = list(session.execute(select(AuditEvent)).scalars())
        seqs = sorted(row.seq for row in rows)
        assert len(seqs) == 12
        assert seqs == list(range(1, 13)), f"序号重复或不连续：{seqs}"
        ok, broken = verify_chain(session)
        assert ok, f"哈希链在 seq {broken} 断开"


def test_串行写入时序号连续且链完整(tmp_path):
    """单线程（常态）必须严格连续：这是当前能保证的口径。"""
    engine = _engine(tmp_path)
    with session_scope(engine) as session:
        trail = AuditTrail(session)
        for index in range(6):
            trail.record(actor_id=f"u{index}", action="read",
                         object_type="probe", object_id=f"obj-{index}")
    with session_scope(engine) as session:
        seqs = sorted(row.seq for row in session.execute(select(AuditEvent)).scalars())
        assert seqs == list(range(1, 7))
        ok, broken = verify_chain(session)
        assert ok, f"哈希链在 seq {broken} 断开"


def test_审计记录仍然不可修改(tmp_path):
    engine = _engine(tmp_path)
    with session_scope(engine) as session:
        event = AuditTrail(session).record(actor_id="u1", action="read",
                                           object_type="probe", object_id="x")
    try:
        with session_scope(engine) as session:
            stored = session.get(AuditEvent, event.id)
            stored.reason = "篡改"
            session.flush()
    except AuditImmutable:
        pass
    else:                                      # pragma: no cover - 不该走到
        raise AssertionError("审计记录竟然被修改成功")
