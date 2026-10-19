# -*- coding: utf-8 -*-
"""AI 知识库检索（RAG）：文档入库、检索、带出处的回答。

对齐 V2.1 AI 能力的几条硬要求：
  * **检索结果必须带出处**（文档、片段、字符区间），无出处的命中一律丢弃；
  * 回答里的每个结论都要能**回溯到原文片段**：引用编号必须在检索集合内，
    编造编号（越界引用）直接拒绝；
  * **未标注引用的句子被显式标出**（`grounded=False`），不静默放过；
  * 含患者隐私/受控的文本**不得进入知识库**（知识库只收公开文献与平台文档）；
  * AI 输出一律初稿，须人工定稿（沿用 AI 网关与 REP-02 的口径）。

**选型说明**：向量库尚未选型（台账里标「待选型」，倾向 pgvector 以少引一套组件）。
这里定义 `VectorIndex` 可注入接口，本地给一个**不引外部模型的**关键词检索实现，
选型定了以后换实现即可，流程与合规约束不变。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..errors import BusinessRule
from ..gov.models import utcnow

# 知识库只收这些来源；受控与患者数据一律不得进入
ALLOWED_CORPUS = ("公开文献", "公开报告数据集", "平台文档")
FORBIDDEN_CORPUS = ("受控", "患者数据")
CHUNK_SIZE = 400
NO_CITATION = "未标注引用"


def _new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


@dataclass
class Hit:
    doc_id: str
    chunk_id: str
    title: str
    source_ref: str
    anchor: str          # 片段在原文中的位置（字符区间）
    text: str
    score: float

    @property
    def has_provenance(self) -> bool:
        return bool(self.source_ref and self.anchor)


class VectorIndex(Protocol):      # pragma: no cover - 接口声明
    def upsert(self, *, chunk_id: str, project_id: str, doc_id: str, text: str,
               meta: dict[str, Any]) -> None: ...
    def search(self, *, project_id: str, query: str, top_k: int) -> list[Hit]: ...


class InMemoryVectorIndex:
    """本地关键词检索（DEV 适配）：按词元重合度打分。

    不引外部嵌入模型，因此**不需要 GPU、也不需要出站**；换 pgvector 时替换本类即可。
    """

    def __init__(self) -> None:
        self._items: list[dict[str, Any]] = []

    def upsert(self, *, chunk_id: str, project_id: str, doc_id: str, text: str,
               meta: dict[str, Any]) -> None:
        self._items = [i for i in self._items if i["chunk_id"] != chunk_id]
        self._items.append({"chunk_id": chunk_id, "project_id": project_id, "doc_id": doc_id,
                            "text": text, "meta": dict(meta)})

    def search(self, *, project_id: str, query: str, top_k: int) -> list[Hit]:
        tokens = _tokens(query)
        scored: list[Hit] = []
        for item in self._items:
            if item["project_id"] != project_id:
                continue                      # 项目隔离：别的项目的文档查不到
            body = _tokens(item["text"])
            overlap = len(tokens & body)
            if not overlap:
                continue
            meta = item["meta"]
            scored.append(Hit(doc_id=item["doc_id"], chunk_id=item["chunk_id"],
                              title=str(meta.get("title", "")),
                              source_ref=str(meta.get("source_ref", "")),
                              anchor=str(meta.get("anchor", "")), text=item["text"],
                              score=overlap / max(len(tokens), 1)))
        return sorted(scored, key=lambda h: -h.score)[:top_k]


class KnowledgeDoc(Base):
    __tablename__ = "ai_knowledge_doc"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("doc"))
    project_id: Mapped[str] = mapped_column(index=True)
    title: Mapped[str] = mapped_column(default="")
    source_ref: Mapped[str] = mapped_column(default="")      # 出处：DOI/URL/文档号
    corpus_source: Mapped[str] = mapped_column(default="")
    data_class: Mapped[str] = mapped_column(default="公开")
    object_key: Mapped[str] = mapped_column(default="")
    chunk_count: Mapped[int] = mapped_column(default=0)
    content_hash: Mapped[str] = mapped_column(default="")
    created_by: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class KnowledgeService:
    def __init__(self, session, store=None, index: VectorIndex | None = None) -> None:
        self.session = session
        self.store = store
        self.index = index or InMemoryVectorIndex()
        self.audit = AuditTrail(session)

    # ---------------- 入库 ----------------

    def ingest_document(self, *, project_id: str, title: str, text: str, source_ref: str,
                        corpus_source: str, actor: str, data_class: str = "公开",
                        trace_id: str = "") -> KnowledgeDoc:
        if corpus_source not in ALLOWED_CORPUS or data_class in FORBIDDEN_CORPUS:
            self.audit.record_standalone(
                actor_id=actor, action="deny", object_type="knowledge_doc",
                object_id=title, outcome="deny",
                reason=f"知识库只收 {ALLOWED_CORPUS}；收到 corpus={corpus_source} "
                       f"data_class={data_class}，拒绝入库", trace_id=trace_id)
            raise BusinessRule("含患者隐私或受控内容的文本不得进入知识库")
        if not source_ref:
            raise BusinessRule("入库文档必须给出处（source_ref），无出处的知识不可检索")

        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        doc = KnowledgeDoc(project_id=project_id, title=title, source_ref=source_ref,
                           corpus_source=corpus_source, data_class=data_class,
                           content_hash=digest, created_by=actor)
        self.session.add(doc)
        self.session.flush()
        chunks = _chunk(text)
        for number, (body, start) in enumerate(chunks, start=1):
            chunk_id = f"{doc.id}#{number}"
            self.index.upsert(chunk_id=chunk_id, project_id=project_id, doc_id=doc.id,
                              text=body, meta={"title": title, "source_ref": source_ref,
                                               "anchor": f"chars:{start}-{start + len(body)}"})
        doc.chunk_count = len(chunks)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="knowledge_doc",
                          object_id=doc.id, trace_id=trace_id,
                          after={"title": title, "source": source_ref,
                                 "corpus": corpus_source, "chunks": len(chunks),
                                 "content_hash": digest})
        self.session.flush()
        return doc

    # ---------------- 检索 ----------------

    def search(self, *, project_id: str, query: str, actor: str, top_k: int = 5,
               trace_id: str = "") -> dict[str, Any]:
        hits = self.index.search(project_id=project_id, query=query, top_k=top_k)
        with_provenance = [h for h in hits if h.has_provenance]
        dropped = len(hits) - len(with_provenance)      # 无出处的命中一律丢弃
        self.audit.record(actor_id=actor, action="read", object_type="knowledge_search",
                          object_id=hashlib.sha256(query.encode()).hexdigest()[:12],
                          trace_id=trace_id,
                          after={"query_hash": hashlib.sha256(query.encode()).hexdigest(),
                                 "hits": len(with_provenance), "dropped_no_provenance": dropped})
        self.session.flush()
        return {"query": query,
                "hits": [{"chunk_id": h.chunk_id, "title": h.title, "source_ref": h.source_ref,
                          "anchor": h.anchor, "text": h.text, "score": round(h.score, 4)}
                         for h in with_provenance],
                "dropped_without_provenance": dropped}

    # ---------------- 带出处的回答 ----------------

    def answer_with_citations(self, *, project_id: str, question: str, actor: str, gateway,
                              data_class: str = "公开", top_k: int = 5,
                              strict: bool = True, trace_id: str = "") -> dict[str, Any]:
        found = self.search(project_id=project_id, query=question, actor=actor, top_k=top_k,
                            trace_id=trace_id)
        if not found["hits"]:
            return {"answer": "", "citations": [], "grounded": False,
                    "note": "知识库中没有可引用的片段，拒绝凭空作答"}

        numbered = "\n".join(f"[{i}] {h['text']}" for i, h in enumerate(found["hits"], start=1))
        prompt = ("只依据下面编号片段回答，每个结论后必须标注来源编号如 [1]；"
                  "没有依据就说不知道。\n" + numbered + f"\n\n问题：{question}")
        out = gateway.call(project_id=project_id, purpose="知识库问答", prompt=prompt,
                           data_class=data_class, model_id=_model_of(gateway), caller=actor,
                           trace_id=trace_id)
        answer = out["text"]
        cited = {int(n) for n in re.findall(r"\[(\d+)\]", answer)}
        out_of_range = sorted(n for n in cited if n < 1 or n > len(found["hits"]))
        if out_of_range:
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="knowledge_answer", object_id=question[:40],
                                         outcome="deny",
                                         reason=f"引用编号越界（编造出处）：{out_of_range}",
                                         trace_id=trace_id)
            raise BusinessRule(f"回答引用了不存在的片段编号 {out_of_range}，拒绝采信")

        uncited = [s.strip() for s in re.split(r"[。；\n]", answer)
                   if s.strip() and not re.search(r"\[\d+\]", s)]
        result = {"answer": answer, "grounded": not uncited and bool(cited),
                  "citations": [{"index": n, **found["hits"][n - 1]} for n in sorted(cited)],
                  "uncited_sentences": uncited,
                  "ai_drafted": True, "finalized": False,
                  "disclaimer": "AI 初稿，须经人工定稿后方可引用到正式产物"}
        if strict and uncited:
            raise BusinessRule(f"回答存在未标注引用的句子（{len(uncited)} 句），"
                               "按严格模式拒绝采信")
        self.audit.record(actor_id=actor, action="create", object_type="knowledge_answer",
                          object_id=hashlib.sha256(answer.encode()).hexdigest()[:12],
                          trace_id=trace_id,
                          after={"citations": len(cited), "uncited": len(uncited),
                                 "grounded": result["grounded"]})
        self.session.flush()
        return result


def _tokens(text: str) -> set[str]:
    latin = set(re.findall(r"[A-Za-z0-9_.%-]{2,}", text.lower()))
    cjk = {text[i:i + 2] for i in range(len(text) - 1) if "\u4e00" <= text[i] <= "\u9fff"}
    return latin | cjk


def _chunk(text: str, size: int = CHUNK_SIZE) -> list[tuple[str, int]]:
    out, start = [], 0
    while start < len(text):
        body = text[start:start + size]
        out.append((body, start))
        start += size
    return out or [(text, 0)]


def _model_of(gateway) -> str:
    transport = getattr(gateway, "transport", None)
    return getattr(transport, "model", "") or "deepseek-chat"
