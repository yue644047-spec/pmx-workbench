# -*- coding: utf-8 -*-
"""RUN-04 长时任务断点续跑。

对齐 V2.1 验收标准：
  ① 中断后从最近检查点恢复，**续跑结果与一次跑完结果一致**（集成层验证项）；
  ② 检查点损坏时自动回退到上一份并在日志标注回退事件；
  ③ 引擎版本或数据哈希与检查点不一致时续跑被拒绝；
  ④ 随机数种子随检查点保存，续跑可复现。

检查点落对象存储（生产 MinIO，本地文件系统适配），续跑状态落业务库（生产 Redis）。
存储层只负责「放」与「取」，校验逻辑在这里——**不允许凭 row 里的哈希就认为文件没坏**，
每次都从存储读回来重算，否则损坏检测形同虚设。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..errors import BusinessRule, PlatformError
from ..gov.models import utcnow
from ..storage import ObjectStore
from .models import RunTask

CHECKPOINT_PREFIX = "checkpoints"
DEFAULT_KEEP = 3            # 默认保留份数


def _new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


class Checkpoint(Base):
    __tablename__ = "run_checkpoint"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("ckpt"))
    task_id: Mapped[str] = mapped_column(index=True)
    iteration: Mapped[int] = mapped_column(default=0)
    seed: Mapped[int | None] = mapped_column(default=None, nullable=True)
    # 随机数发生器状态（引擎给出、平台原样保存）。
    # **只存种子不够**：重开一个同种子发生器会把随机序列从头再放一遍，
    # 续跑结果就与一次跑完不一致（这条是实测出来的，见 tests/test_checkpoint.py）。
    rng_state: Mapped[str] = mapped_column(default="")
    engine_ref: Mapped[str] = mapped_column(default="")     # 复现三要素之一
    data_hash: Mapped[str] = mapped_column(default="")      # 复现三要素之二
    object_key: Mapped[str] = mapped_column(default="")
    object_version: Mapped[int] = mapped_column(default=1)
    sha256: Mapped[str] = mapped_column(default="")
    size: Mapped[int] = mapped_column(default=0)
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    corrupt: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class CheckpointService:
    def __init__(self, session, store: ObjectStore) -> None:
        self.session = session
        self.store = store
        self.audit = AuditTrail(session)

    # ---------------- 写检查点 ----------------

    def write(self, *, task_id: str, iteration: int, state: dict[str, Any], seed: int | None,
              rng_state: str = "", keep: int = DEFAULT_KEEP, trace_id: str = "") -> Checkpoint:
        task = self.session.get(RunTask, task_id)
        if task is None:
            raise PlatformError(f"任务不存在：{task_id}")
        if seed is None:
            # ④ 没有种子就没有可复现性，宁可不写
            raise BusinessRule("写检查点必须携带随机数种子，否则续跑结果不可复现")

        payload = json.dumps({"task": task_id, "iteration": iteration, "state": state,
                              "seed": seed, "rng_state": rng_state,
                              "engine_ref": task.engine_ref,
                              "data_hash": task.data_hash},
                             sort_keys=True, ensure_ascii=False).encode("utf-8")
        digest = hashlib.sha256(payload).hexdigest()
        key = f"{CHECKPOINT_PREFIX}/{task_id}/iter-{iteration:06d}.json"
        ref = self.store.put(key, payload, content_type="application/json", lock=True)

        row = Checkpoint(task_id=task_id, iteration=iteration, seed=seed, rng_state=rng_state,
                         engine_ref=task.engine_ref, data_hash=task.data_hash,
                         object_key=ref.key, object_version=ref.version, sha256=ref.sha256,
                         size=ref.size, state=state)
        self.session.add(row)
        self.session.flush()
        self.audit.record(actor_id=task.submitted_by or "engine", action="create",
                          object_type="checkpoint", object_id=row.id, trace_id=trace_id,
                          after={"task": task_id, "iteration": iteration, "seed": seed,
                                 "engine_ref": task.engine_ref, "sha256": digest,
                                 "object": f"{ref.key}@v{ref.version}"})
        self._trim(task_id=task_id, keep=keep)
        self.session.flush()
        return row

    def _trim(self, *, task_id: str, keep: int) -> list[str]:
        """保留最近 keep 份，其余清理（保留份数是策略，不是越多越好）。"""
        rows = self.history(task_id)
        dropped = []
        for row in rows[:-keep] if keep > 0 else rows:
            dropped.append(row.id)
            self.session.delete(row)
        return dropped

    # ---------------- 读检查点与校验 ----------------

    def history(self, task_id: str) -> list[Checkpoint]:
        return list(self.session.execute(
            select(Checkpoint).where(Checkpoint.task_id == task_id)
            .order_by(Checkpoint.iteration)).scalars())

    def verify(self, checkpoint: Checkpoint) -> tuple[bool, str]:
        """**从存储读回来重算哈希**：只信文件本身，不信库里的记录。"""
        try:
            blob = self.store.get(checkpoint.object_key, checkpoint.object_version)
        except Exception as exc:                                   # 文件没了也是损坏
            return False, f"检查点对象不可读：{exc}"
        if hashlib.sha256(blob).hexdigest() != checkpoint.sha256:
            return False, "检查点内容与登记哈希不一致（文件损坏或被改）"
        try:
            json.loads(blob.decode("utf-8"))
        except Exception as exc:
            return False, f"检查点内容不是合法 JSON：{exc}"
        return True, "校验通过"

    def latest_valid(self, task_id: str, *, trace_id: str = "") -> tuple[Checkpoint | None, list[dict]]:
        """从最新往回找**第一份完好的**检查点；损坏的逐份标注回退事件（验收②）。"""
        fallbacks: list[dict[str, Any]] = []
        for row in reversed(self.history(task_id)):
            ok, reason = self.verify(row)
            if ok:
                return row, fallbacks
            row.corrupt = True
            fallbacks.append({"checkpoint": row.id, "iteration": row.iteration,
                              "reason": reason})
            self.audit.record(actor_id="engine", action="update", object_type="checkpoint",
                              object_id=row.id, trace_id=trace_id,
                              reason=f"检查点损坏，回退到上一份：{reason}",
                              after={"corrupt": True, "iteration": row.iteration})
        self.session.flush()
        return None, fallbacks

    # ---------------- 续跑 ----------------

    def resume(self, *, task_id: str, engine_ref: str, data_hash: str,
               trace_id: str = "") -> dict[str, Any]:
        checkpoint, fallbacks = self.latest_valid(task_id, trace_id=trace_id)
        if checkpoint is None:
            if fallbacks:
                raise BusinessRule("全部检查点均损坏，无法续跑，须从头重跑")
            raise BusinessRule("该任务没有可用检查点，无法续跑")

        # ③ 引擎版本或数据哈希不一致 → 拒绝续跑（用旧检查点续跑等于伪造结果）
        conflicts = []
        if checkpoint.engine_ref and checkpoint.engine_ref != engine_ref:
            conflicts.append(f"引擎版本不一致：检查点 {checkpoint.engine_ref}，当前 {engine_ref}")
        if checkpoint.data_hash and checkpoint.data_hash != data_hash:
            conflicts.append("数据哈希不一致：输入数据在中断后已变更")
        if conflicts:
            self.audit.record_standalone(actor_id="engine", action="deny",
                                         object_type="checkpoint", object_id=checkpoint.id,
                                         outcome="deny", reason="；".join(conflicts),
                                         trace_id=trace_id)
            raise BusinessRule("续跑被拒绝：" + "；".join(conflicts))

        # ④ 种子必须随检查点带回来
        if checkpoint.seed is None:
            raise BusinessRule("检查点缺少随机数种子，续跑结果不可复现，拒绝续跑")

        task = self.session.get(RunTask, task_id)
        if task is not None:
            task.environment_snapshot = (f"resume-from:{checkpoint.object_key}"
                                         f"@v{checkpoint.object_version};seed={checkpoint.seed}")
            self.session.flush()
        self.audit.record(actor_id="engine", action="update", object_type="checkpoint",
                          object_id=checkpoint.id, trace_id=trace_id, reason="从检查点续跑",
                          after={"iteration": checkpoint.iteration, "seed": checkpoint.seed,
                                 "fallbacks": fallbacks})
        return {"task_id": task_id, "iteration": checkpoint.iteration,
                "state": checkpoint.state, "seed": checkpoint.seed,
                "rng_state": checkpoint.rng_state,
                "engine_ref": checkpoint.engine_ref, "data_hash": checkpoint.data_hash,
                "fallbacks": fallbacks, "checkpoint_id": checkpoint.id}

    # ---------------- 集成层验证：续跑结果与一次跑完一致（验收①） ----------------

    @staticmethod
    def compare(first_run: dict[str, Any], resumed_run: dict[str, Any],
                tolerance: float = 0.0) -> dict[str, Any]:
        """比对两次运行的结果。数值按容差比，其余按等值比。"""
        diffs = []
        for key in sorted(set(first_run) | set(resumed_run)):
            a, b = first_run.get(key), resumed_run.get(key)
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                if abs(a - b) > tolerance:
                    diffs.append({"field": key, "first": a, "resumed": b})
            elif a != b:
                diffs.append({"field": key, "first": a, "resumed": b})
        return {"consistent": not diffs, "differences": diffs}


def new_rng(seed: int):
    import random

    return random.Random(seed)


def dump_rng(rng) -> str:
    """把发生器状态序列化成可存进检查点的字符串。"""
    import base64
    import pickle

    return base64.b64encode(pickle.dumps(rng.getstate())).decode("ascii")


def load_rng(rng_state: str, seed: int | None = None):
    """从检查点里的状态还原发生器；没有状态时退化为「按种子重开」并提醒调用方。"""
    import base64
    import pickle

    if not rng_state:
        if seed is None:
            raise BusinessRule("既没有随机数状态也没有种子，无法复现")
        return new_rng(seed)
    rng = new_rng(seed or 0)
    rng.setstate(pickle.loads(base64.b64decode(rng_state)))
    return rng


def iterate(rng, steps: int, start: float = 0.0) -> float:
    """可续跑的确定性迭代：取一个发生器、跑若干轮、返回结果。

    真实引擎（SAEM、大规模模拟）尚未实现；这里验的是**检查点机制**能否保证
    「续跑 == 一次跑完」，不是引擎数值本身。
    """
    value = start
    for _ in range(steps):
        value = value * 0.5 + rng.random()
    return value


def deterministic_iteration(seed: int, steps: int, start: float = 0.0) -> float:
    return iterate(new_rng(seed), steps, start)
