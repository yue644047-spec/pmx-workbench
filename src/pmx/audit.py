# -*- coding: utf-8 -*-
"""审计追踪（GOV-06）。

三条设计原则（技术方案 5.3，本模块逐条落实）：
  1. **全量**：创建/读取（敏感）/修改/删除（标记）/导出/签名/权限变更/会话终止/拒绝，一律留痕；
  2. **不可变**：仅追加，ORM 层直接拒绝对审计表的 UPDATE/DELETE，并用哈希链把记录串起来
     （每条含前一条的哈希），`verify_chain()` 做周期性完整性校验；
  3. **先记账后放行**：审计与业务写在同一事务里，审计写不进去就整体回滚，业务动作不静默成功。

审计库在部署期落**独立库表空间**（与业务数据物理隔离）；本地 DEV 适配共库但同样只追加。
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import event, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column

from .db import Base
from .errors import PlatformError

GENESIS = "0" * 64

# 审计动作类型（技术方案 5.3.1 列举的范围；authorize 对应 5.1.3「权限决策日志全量记录」）
ACTIONS = ("create", "read", "update", "delete", "export", "sign", "authorize",
           "permission_change", "session_terminate", "deny", "approve",
           "notify",
           # 引擎调度也是一次需要留痕的动作：谁在何时、用哪个引擎、跑了什么任务
           "engine.dispatch",
           # 取消与重跑：审计要能单独筛出来，而不是混在 update 里
           "cancel", "retry",
           # 审计链例行校验：合规检查本身也要能被筛出来
           "verify",
           # 论文复现：自动跑引擎也得留痕，否则「跑过没跑过」说不清
           "reproduce")


class AuditImmutable(PlatformError):
    """审计记录只读：任何就地修改或删除都被拒绝（GOV-06 验收③）。"""

    code = "GOV.AUDIT_IMMUTABLE"


# DEV 适配：SQLite 同一时刻只允许一个写事务，当调用方还持有未提交的写事务时，
# 独立事务写会被锁住（PostgreSQL 行级锁下不会）。此时把事件放进待写队列，
# 由请求收尾或下一次写入时统一刷盘——保证拒绝事件不丢，也不谎报已落库。
_PENDING: list[dict[str, Any]] = []


def flush_pending() -> int:
    """把待写的拒绝事件补写进库；返回成功写入的条数。"""
    from .db import session_factory

    written = 0
    while _PENDING:
        payload = _PENDING[0]
        try:
            with session_factory().begin() as s:
                _short_busy_timeout(s)
                AuditTrail(s).record(**payload)
            written += 1
            _PENDING.pop(0)
        except Exception:  # 仍被锁住就先留着，下次收尾再试
            break
    return written


def _short_busy_timeout(session: Session) -> None:
    """SQLite 专用：独立写不要按引擎默认值死等（默认 5 秒）。

    调用方往往还持有未提交的写事务，这时独立写必然拿不到锁；等 5 秒再放弃纯属浪费。
    直接缩短到 200 毫秒，拿不到就进待写队列，由请求收尾补写。
    PostgreSQL 上是行级锁，不存在这个问题，这里只是 DEV 适配。
    """
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "sqlite":
        session.execute(text("PRAGMA busy_timeout=200"))


def pending_count() -> int:
    return len(_PENDING)


class AuditEvent(Base):
    __tablename__ = "gov_audit_event"

    id: Mapped[int] = mapped_column(primary_key=True)
    seq: Mapped[int] = mapped_column(unique=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(timezone.utc))
    # 参与哈希的时间戳字符串：不同数据库对带时区时间的往返表示不一致（SQLite 会丢偏移量），
    # 所以哈希只认这份自己写下的规范化字符串，保证「写入即定哈希、读回可复算」。
    occurred_at_iso: Mapped[str] = mapped_column(default="")
    actor_id: Mapped[str] = mapped_column(default="system")
    actor_roles: Mapped[str] = mapped_column(default="")
    action: Mapped[str] = mapped_column(index=True)
    object_type: Mapped[str] = mapped_column(default="")
    object_id: Mapped[str] = mapped_column(default="", index=True)
    outcome: Mapped[str] = mapped_column(default="allow")
    reason: Mapped[str] = mapped_column(default="")
    before_json: Mapped[str] = mapped_column(default="")
    after_json: Mapped[str] = mapped_column(default="")
    trace_id: Mapped[str] = mapped_column(default="")
    prev_hash: Mapped[str] = mapped_column(default=GENESIS)
    payload_hash: Mapped[str] = mapped_column(default="")
    chain_hash: Mapped[str] = mapped_column(default="", index=True)

    def payload(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "occurred_at": self.occurred_at_iso,
            "actor_id": self.actor_id,
            "actor_roles": self.actor_roles,
            "action": self.action,
            "object_type": self.object_type,
            "object_id": self.object_id,
            "outcome": self.outcome,
            "reason": self.reason,
            "before": self.before_json,
            "after": self.after_json,
            "trace_id": self.trace_id,
        }


@event.listens_for(AuditEvent, "before_update")
def _block_update(_mapper, _connection, _target):  # pragma: no cover - 由 ORM 触发
    raise AuditImmutable("审计记录不可修改")


@event.listens_for(AuditEvent, "before_delete")
def _block_delete(_mapper, _connection, _target):  # pragma: no cover - 由 ORM 触发
    raise AuditImmutable("审计记录不可删除")


def canonical(payload: dict[str, Any]) -> str:
    """规范化序列化：键排序、紧凑分隔符，保证同一内容得同一哈希。"""
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def chain_hash(prev_hash: str, payload_hash: str) -> str:
    return digest(f"{prev_hash}:{payload_hash}")


class AuditTrail:
    """审计写入与校验。调用方必须与业务变更共用同一个 Session（同事务）。

    并发取号（2026-10-19 实测踩到）：`seq` 由「读最后一条 + 1」得出。
    两个请求同时读到同一个号、先后提交，第二条撞 `UNIQUE(seq)` 直接 500。
    关键是**号在提交前就分配了**，只在 flush 外面加锁根本不够——
    锁必须一直持有到事务结束，提交顺序才不会和序号错位。

    两条通道各自串行：

    - 单进程（DEV 的 SQLite，也是当前部署形态）：`_WRITE_LOCK` 在 `record()` 里取，
      由 Session 的 `after_commit` / `after_rollback` 释放；
    - PostgreSQL：`pg_advisory_xact_lock`，事务级，天然到提交为止，多实例也成立。

    仍未覆盖：多进程 + SQLite 的部署。那种组合不该存在（生产强制 PostgreSQL，
    见 `pmx.db.make_engine` 的环境护栏），所以不额外做跨进程文件锁。
    """

    #: PostgreSQL 咨询锁的键名（同一把锁串行化所有审计写入）
    _PG_LOCK_KEY = "pmx.audit.chain"
    #: 进程内锁：DEV（SQLite）下把「读号 → 插入 → 提交」串起来
    _WRITE_LOCK = threading.RLock()

    def __init__(self, session: Session) -> None:
        self.session = session

    def record_standalone(self, **kwargs: Any) -> AuditEvent | None:
        """用**独立事务**写一条事件。

        专用于「拒绝」类事件：它们本身是合规证据（技术方案 PRJ-01 验收②、GOV-02 验收①
        都要求拒绝时审计里必须出现一条记录），而请求失败会回滚业务事务——
        两者放同一个事务，拒绝记录就会被一起回滚掉。
        正常事件（创建/审批/授权）仍然与业务同事务，保持「先记账后放行」。
        """
        from .db import session_factory

        flush_pending()
        try:
            # sessionmaker.begin()：成功自动提交，异常自动回滚
            with session_factory().begin() as s:
                _short_busy_timeout(s)
                return AuditTrail(s).record(**kwargs)
        except Exception as exc:  # pragma: no cover - DEV 适配路径
            # 不静默：写不进去要能在日志里看见，并留待收尾时补写
            import sys

            print(f"[audit] 拒绝事件暂存待写：{exc}", file=sys.stderr)
            _PENDING.append(kwargs)
            return None

    def _last(self) -> AuditEvent | None:
        return self.session.execute(
            select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(1)).scalar_one_or_none()

    def record(self, *, actor_id: str, action: str, object_type: str, object_id: str,
               actor_roles: str = "", outcome: str = "allow", reason: str = "",
               before: Any = None, after: Any = None, trace_id: str = "") -> AuditEvent:
        if action not in ACTIONS:
            raise ValueError(f"未知审计动作类型：{action}")
        self._serialize_writers()
        last = self._last()
        seq = (last.seq + 1) if last else 1
        prev = last.chain_hash if last else GENESIS
        now = datetime.now(timezone.utc)
        ev = AuditEvent(
            seq=seq, occurred_at=now, occurred_at_iso=now.isoformat(),  # 哈希要在入库前算定
            actor_id=actor_id, actor_roles=actor_roles, action=action,
            object_type=object_type, object_id=object_id, outcome=outcome, reason=reason,
            before_json=canonical(before) if before is not None else "",
            after_json=canonical(after) if after is not None else "",
            trace_id=trace_id, prev_hash=prev,
        )
        ev.payload_hash = digest(canonical(ev.payload()))
        ev.chain_hash = chain_hash(prev, ev.payload_hash)
        self.session.add(ev)
        self.session.flush()
        return ev

    def _serialize_writers(self) -> None:
        """取号前串行化写者，一直持有到事务结束。

        - PostgreSQL：事务级咨询锁，提交时自动释放，多实例也成立；
        - 其他（DEV 的 SQLite）：进程内锁，由 session 的 after_commit /
          after_rollback 释放（见下方事件监听）。**不能只锁到 flush**——
          号在提交前就分配好了，锁早放一秒，两个事务的提交顺序就可能和序号错位。
        """
        if self.session.get_bind().dialect.name == "postgresql":
            self.session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                                 {"key": self._PG_LOCK_KEY})
            return
        if not self.session.info.get("pmx_audit_locked"):
            self._WRITE_LOCK.acquire()
            self.session.info["pmx_audit_locked"] = True


@event.listens_for(Session, "after_commit")
@event.listens_for(Session, "after_rollback")
def _release_audit_lock(session: Session) -> None:
    """事务收尾时释放审计写锁（失败也要放，否则一次异常就把整个进程卡死）。"""
    if session.info.pop("pmx_audit_locked", False):
        AuditTrail._WRITE_LOCK.release()


def verify_chain(session: Session) -> tuple[bool, int | None]:
    """周期性完整性校验：返回 (是否完整, 首个断链的 seq)。"""
    prev = GENESIS
    for ev in session.execute(select(AuditEvent).order_by(AuditEvent.seq)).scalars():
        payload_hash = digest(canonical(ev.payload()))
        if ev.prev_hash != prev or ev.payload_hash != payload_hash \
                or ev.chain_hash != chain_hash(prev, payload_hash):
            return False, ev.seq
        prev = ev.chain_hash
    return True, None


def _day_bound(value: str, *, end: bool) -> str:
    """把「日期」补成当天的 UTC 边界。

    两条口径，都是被真实问题逼出来的：

    1. **按字符串比而不是按 datetime 比**：`occurred_at` 在不同数据库上时区往返
       表示不一致（SQLite 会丢 +00:00），按它比较会得出「查不到今天的记录」。
       `occurred_at_iso` 是我们自己写下的规范化 UTC 字符串，字典序即时间序。
    2. **日期按服务器本地时区解释**：界面上的日期选择器给的是本地日期，
       直接当 UTC 用会整体错 8 小时——凌晨写的记录会被判成「昨天」。
    """
    text = value.strip()
    if not text:
        raise ValueError("时间边界不能为空")
    if len(text) == 10:                       # YYYY-MM-DD：按本地日解释
        local_zone = datetime.now().astimezone().tzinfo
        day = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=local_zone)
        if end:
            day = day.replace(hour=23, minute=59, second=59, microsecond=999999)
        return day.astimezone(timezone.utc).isoformat()
    return text


def read_events(session: Session, *, actor_id: str | None = None, object_type: str | None = None,
                object_id: str | None = None, action: str | None = None,
                since: str | None = None, until: str | None = None,
                limit: int = 200) -> list[AuditEvent]:
    stmt = select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(limit)
    if actor_id:
        stmt = stmt.where(AuditEvent.actor_id == actor_id)
    if object_type:
        stmt = stmt.where(AuditEvent.object_type == object_type)
    if object_id:
        stmt = stmt.where(AuditEvent.object_id == object_id)
    if since:
        stmt = stmt.where(AuditEvent.occurred_at_iso >= _day_bound(since, end=False))
    if until:
        stmt = stmt.where(AuditEvent.occurred_at_iso <= _day_bound(until, end=True))
    if action:
        stmt = stmt.where(AuditEvent.action == action)
    return list(session.execute(stmt).scalars())
