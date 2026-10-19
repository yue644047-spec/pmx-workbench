# -*- coding: utf-8 -*-
"""DAT-02 数据血缘与版本追溯。

回答一个问题：「这个分析结果是由哪份原始数据、经哪版映射规则、哪个引擎版本算出来的」。

对齐 V2.1 验收标准：
  ① 血缘缺链时标注为「外部输入」而不是留空（手工上传的中间文件不能装成有出身）；
  ② 已锁库数据集的血缘记录**不可被后续操作改写**（锁的是数据，也是它的出身）；
  ③ 正查与倒查都能追出数据集版本、映射规则版本与引擎版本；
  ④ 血缘查询受项目权限约束，越权查询被拒。

图结构用关系表表达（文档 3.x 的「以关系表表达图」），查询走两次邻接展开。
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..errors import AuthDenied, BusinessRule
from ..gov.models import utcnow
from ..gov.service import GovernanceService

EXTERNAL_INPUT = "外部输入"
RELATIONS = ("derived_from", "mapped_by", "run_by", "reported_by")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


class LineageEdge(Base):
    __tablename__ = "dat_lineage_edge"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("lin"))
    project_id: Mapped[str] = mapped_column(index=True)
    source_ref: Mapped[str] = mapped_column(index=True)      # 上游：数据集@版本 / 导入 / 外部输入
    target_ref: Mapped[str] = mapped_column(index=True)      # 下游
    relation: Mapped[str] = mapped_column(default="derived_from", index=True)
    mapping_version: Mapped[str] = mapped_column(default="")  # 映射规则版本
    engine_ref: Mapped[str] = mapped_column(default="")       # 引擎版本
    external_input: Mapped[bool] = mapped_column(default=False)  # ① 缺链标注
    note: Mapped[str] = mapped_column(default="")
    frozen: Mapped[bool] = mapped_column(default=False, index=True)  # ② 冻结后不可改写
    created_by: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class LineageService:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)
        self.gov = GovernanceService(session)

    # ---------------- 登记 ----------------

    def record(self, *, project_id: str, source_ref: str, target_ref: str, actor: str,
               relation: str = "derived_from", mapping_version: str = "",
               engine_ref: str = "", note: str = "", trace_id: str = "") -> LineageEdge:
        if relation not in RELATIONS:
            raise BusinessRule(f"未知血缘关系：{relation}（限 {RELATIONS}）")
        if not target_ref:
            raise BusinessRule("血缘登记必须给出目标实体")
        # ② 目标已冻结（例如已锁库数据集）→ 拒绝改写
        frozen = self._frozen_edges(target_ref)
        if frozen:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="lineage",
                                         object_id=target_ref, outcome="deny",
                                         reason="目标实体血缘已冻结（数据集已锁库），不可改写",
                                         trace_id=trace_id)
            raise BusinessRule(f"{target_ref} 的血缘已冻结（数据集已锁库），不可再登记或改写")

        # ① 缺链 → 标注「外部输入」，而不是留空
        external = not source_ref
        edge = LineageEdge(project_id=project_id,
                           source_ref=source_ref or f"{EXTERNAL_INPUT}:{target_ref}",
                           target_ref=target_ref, relation=relation,
                           mapping_version=mapping_version, engine_ref=engine_ref,
                           external_input=external, created_by=actor,
                           note=(note + "；" if note else "") +
                                (f"{EXTERNAL_INPUT}（无上游记录，按规则标注，不伪造出身）"
                                 if external else ""))
        self.session.add(edge)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="lineage",
                          object_id=edge.id, trace_id=trace_id,
                          after={"source": edge.source_ref, "target": target_ref,
                                 "relation": relation, "external_input": external,
                                 "mapping_version": mapping_version, "engine_ref": engine_ref})
        self.session.flush()
        return edge

    def freeze(self, *, dataset_ref: str, actor: str = "system", trace_id: str = "") -> int:
        """锁库时调用：把该实体相关的血缘全部冻结（②）。"""
        count = 0
        for edge in self._edges_touching(dataset_ref):
            if not edge.frozen:
                edge.frozen = True
                count += 1
        self.session.flush()
        if count:
            self.audit.record(actor_id=actor, action="update", object_type="lineage",
                              object_id=dataset_ref, trace_id=trace_id,
                              reason="数据集锁库，血缘随版本冻结", after={"frozen_edges": count})
        return count

    # ---------------- 查询（验收③④） ----------------

    def trace_up(self, *, project_id: str, ref: str, actor: str,
                 trace_id: str = "") -> dict[str, Any]:
        """正查：从结果向上游追到原始数据。"""
        self._assert_access(project_id=project_id, actor=actor, trace_id=trace_id)
        nodes, edges, stack, seen = [], [], [ref], set()
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            for edge in self._incoming(current):
                self._assert_same_project(edge, project_id, actor, trace_id)
                edges.append(self._as_dict(edge))
                nodes.append({"ref": edge.source_ref, "external_input": edge.external_input})
                if not edge.external_input:
                    stack.append(edge.source_ref)
        return {"root": ref, "direction": "up", "nodes": nodes, "edges": edges,
                "external_inputs": [n["ref"] for n in nodes if n["external_input"]]}

    def trace_down(self, *, project_id: str, ref: str, actor: str,
                   trace_id: str = "") -> dict[str, Any]:
        """倒查：从一份原始数据查出所有下游产物（影响分析）。"""
        self._assert_access(project_id=project_id, actor=actor, trace_id=trace_id)
        nodes, edges, stack, seen = [], [], [ref], set()
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            for edge in self._outgoing(current):
                self._assert_same_project(edge, project_id, actor, trace_id)
                edges.append(self._as_dict(edge))
                nodes.append({"ref": edge.target_ref, "external_input": False})
                stack.append(edge.target_ref)
        return {"root": ref, "direction": "down", "nodes": nodes, "edges": edges,
                "versions": self._versions(edges)}

    def missing_links(self, *, project_id: str) -> list[dict[str, Any]]:
        """① 列出所有被标为「外部输入」的节点，供迁移与审计盘点。"""
        return [{"target": e.target_ref, "source": e.source_ref, "note": e.note,
                 "created_by": e.created_by}
                for e in self.session.execute(
                    select(LineageEdge).where(LineageEdge.project_id == project_id,
                                              LineageEdge.external_input.is_(True))).scalars()]

    # ---------------- 内部 ----------------

    @staticmethod
    def _as_dict(edge: LineageEdge) -> dict[str, Any]:
        return {"id": edge.id, "source": edge.source_ref, "target": edge.target_ref,
                "relation": edge.relation, "mapping_version": edge.mapping_version,
                "engine_ref": edge.engine_ref, "external_input": edge.external_input,
                "frozen": edge.frozen}

    @staticmethod
    def _versions(edges: list[dict[str, Any]]) -> dict[str, list[str]]:
        def collect(key: str) -> list[str]:
            return sorted({e[key] for e in edges if e.get(key)})
        return {"dataset_versions": sorted({e["target"] for e in edges} |
                                           {e["source"] for e in edges}),
                "mapping_versions": collect("mapping_version"),
                "engine_refs": collect("engine_ref")}

    def _incoming(self, ref: str) -> list[LineageEdge]:
        return list(self.session.execute(
            select(LineageEdge).where(LineageEdge.target_ref == ref)).scalars())

    def _outgoing(self, ref: str) -> list[LineageEdge]:
        return list(self.session.execute(
            select(LineageEdge).where(LineageEdge.source_ref == ref)).scalars())

    def _edges_touching(self, ref: str) -> list[LineageEdge]:
        return list(self.session.execute(
            select(LineageEdge).where((LineageEdge.target_ref == ref) |
                                      (LineageEdge.source_ref == ref))).scalars())

    def _frozen_edges(self, target_ref: str) -> list[LineageEdge]:
        return [e for e in self._incoming(target_ref) if e.frozen]

    def _assert_access(self, *, project_id: str, actor: str, trace_id: str) -> None:
        """④ 权限：走治理域的能力矩阵（白名单未覆盖即拒）。"""
        self.gov.check(user_id=actor, capability="dat.lineage.read", project_id=project_id,
                       trace_id=trace_id)

    def _assert_same_project(self, edge: LineageEdge, project_id: str, actor: str,
                             trace_id: str) -> None:
        """④ 越权：别的项目的血缘边一律不返回，直接拒绝。"""
        if edge.project_id != project_id:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="lineage",
                                         object_id=edge.id, outcome="deny",
                                         reason=f"越权查询：边属于项目 {edge.project_id}",
                                         trace_id=trace_id)
            raise AuthDenied("越权查询：该血缘记录不属于当前项目")


def lineage_graph(session, project_id: str) -> dict[str, Any]:
    """给运维/审计看的一屏：本项目的血缘边全览。"""
    rows = list(session.execute(
        select(LineageEdge).where(LineageEdge.project_id == project_id)).scalars())
    return {"project_id": project_id, "edges": len(rows),
            "external_inputs": sum(1 for r in rows if r.external_input),
            "frozen": sum(1 for r in rows if r.frozen),
            "pairs": [f"{r.source_ref} --{r.relation}--> {r.target_ref}" for r in rows]}
