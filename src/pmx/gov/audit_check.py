# -*- coding: utf-8 -*-
"""审计链例行校验（P1-COMP-02 / GOV-08 的起点）。

`verify_chain` 只回答「此刻链完不完整」，不留下「谁在什么时候查过、结果如何」。
合规例行检查要的恰恰是后者，所以每次校验都写一条审计事件：
object_type=`audit_check`，action=`verify`，outcome 随结果 allow/deny。

一个必须说清的时序：校验针对的是**追加这条检查记录之前**的链；
检查记录本身也进链，所以 `checked_events` 不含它自己。
"""

from __future__ import annotations

import json
import time

from sqlalchemy import func, select

from ..audit import AuditEvent, AuditTrail, read_events, verify_chain

CHECK_OBJECT = "audit_check"


def run_check(session, *, actor: str = "system", trace_id: str = "") -> dict:
    """执行一次链校验并留痕；返回本次检查结果。"""
    started = time.perf_counter()
    checked = session.execute(select(func.count()).select_from(AuditEvent)).scalar_one()
    ok, broken = verify_chain(session)
    duration_ms = round((time.perf_counter() - started) * 1000, 1)
    result = {"ok": ok, "broken_seq": broken, "checked_events": int(checked),
              "duration_ms": duration_ms}
    AuditTrail(session).record(
        actor_id=actor, action="verify", object_type=CHECK_OBJECT, object_id="chain",
        outcome="allow" if ok else "deny",
        reason="" if ok else f"审计链断裂：首个异常 seq={broken}",
        after=result, trace_id=trace_id)
    session.flush()
    return result


def recent_checks(session, *, limit: int = 20) -> list[dict]:
    """按时间倒序返回历史校验记录（来自审计事件，不另建表）。"""
    events = read_events(session, object_type=CHECK_OBJECT, action="verify", limit=limit)
    results: list[dict] = []
    for event in events:
        try:
            payload = json.loads(event.after_json or "{}")
        except json.JSONDecodeError:
            payload = {}
        results.append({
            "seq": event.seq,
            "checked_at": event.occurred_at_iso,
            "actor": event.actor_id,
            "ok": bool(payload.get("ok")),
            "broken_seq": payload.get("broken_seq"),
            "checked_events": payload.get("checked_events"),
            "duration_ms": payload.get("duration_ms"),
        })
    return results


def main() -> int:
    """命令行入口：供 cron / 计划任务调用。

    退出码就是结论：0=链完整，2=断链（1 留给 Python 自身异常）。
    输出一行 JSON，便于日志系统直接采集。
    """
    import os

    from ..db import get_engine, session_scope

    actor = os.environ.get("PMX_AUDIT_ACTOR", "system:cron")
    with session_scope(get_engine()) as session:
        result = run_check(session, actor=actor)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["ok"] else 2


if __name__ == "__main__":                       # pragma: no cover - CLI 入口
    raise SystemExit(main())
