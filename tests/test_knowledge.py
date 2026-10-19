# -*- coding: utf-8 -*-
"""AI 知识库检索的验收测试：出处必须带、引用不得编造、未标注引用的句子要标出。"""

from __future__ import annotations

import pytest

from pmx.ai.client import DeepSeekClient
from pmx.ai.gateway import AiGateway
from pmx.ai.knowledge import KnowledgeService
from pmx.errors import BusinessRule

DOC = ("某创新药的一室模型参数估计显示清除率为 1.5 L/h，分布容积为 10 L。"
       "该研究纳入 24 名健康志愿者，单次口服给药 100 mg。"
       "另有一篇文献报道同类药物的生物利用度约为 0.85。")


def fake_http(text: str):
    def _post(url, headers, payload, timeout):
        return {"choices": [{"message": {"content": text}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 20},
                "model": "deepseek-chat-2026-01"}
    return _post


@pytest.fixture()
def kb(session, store) -> KnowledgeService:
    return KnowledgeService(session, store)


@pytest.fixture()
def gateway(session, request):
    text = getattr(request, "param", "清除率为 1.5 L/h [1]。")
    return AiGateway(session, transport=DeepSeekClient(api_key="sk-test",
                                                       http_post=fake_http(text)))


def ingest(kb, project, **over):
    kwargs = dict(project_id=project.id, title="一室模型文献", text=DOC,
                  source_ref="doi:10.1000/xyz", corpus_source="公开文献", actor="u-dm")
    kwargs.update(over)
    return kb.ingest_document(**kwargs)


# ---------------- 入库门槛 ----------------

def test_受控或患者数据不得进入知识库(kb, project, session, audit_reader):
    with pytest.raises(BusinessRule):
        ingest(kb, project, data_class="患者数据")
    with pytest.raises(BusinessRule):
        ingest(kb, project, corpus_source="患者病历")
    session.commit()
    assert any(e.action == "deny" and e.object_type == "knowledge_doc"
               for e in audit_reader(object_type="knowledge_doc"))


def test_无出处的文档不得入库(kb, project):
    with pytest.raises(BusinessRule) as exc:
        ingest(kb, project, source_ref="")
    assert "出处" in str(exc.value)


def test_入库分片并留痕(kb, project, session, audit_reader):
    doc = ingest(kb, project)
    assert doc.chunk_count >= 1 and doc.content_hash
    session.commit()
    assert any(e.action == "create" and e.object_type == "knowledge_doc"
               for e in audit_reader(object_type="knowledge_doc"))


# ---------------- 检索 ----------------

def test_检索命中带出处(kb, project):
    ingest(kb, project)
    found = kb.search(project_id=project.id, query="清除率", actor="u-dm")
    assert found["hits"]
    hit = found["hits"][0]
    assert hit["source_ref"] == "doi:10.1000/xyz" and hit["anchor"].startswith("chars:")
    assert hit["title"] == "一室模型文献" and hit["score"] > 0


def test_检索按项目隔离(kb, project):
    ingest(kb, project)
    other = kb.search(project_id="prj-other", query="清除率", actor="u-dm")
    assert other["hits"] == []


def test_无出处的命中被丢弃(kb, project):
    """构造一条没有出处的索引项：它绝不能出现在检索结果里。"""
    kb.index.upsert(chunk_id="orphan#1", project_id=project.id, doc_id="orphan",
                    text="清除率 1.5 L/h", meta={"title": "", "source_ref": "", "anchor": ""})
    found = kb.search(project_id=project.id, query="清除率", actor="u-dm")
    assert found["hits"] == [] and found["dropped_without_provenance"] == 1


def test_检索留痕含查询哈希与命中数(kb, project, session, audit_reader):
    ingest(kb, project)
    kb.search(project_id=project.id, query="生物利用度", actor="u-dm")
    session.commit()
    events = [e for e in audit_reader(object_type="knowledge_search")]
    assert events and "hits" in (events[0].after_json or "")


# ---------------- 带出处的回答 ----------------

@pytest.mark.parametrize("gateway", ["清除率为 1.5 L/h [1]。"], indirect=True)
def test_答案引用可回溯到原文片段(kb, project, gateway):
    ingest(kb, project)
    out = kb.answer_with_citations(project_id=project.id, question="清除率是多少",
                                   actor="u-dm", gateway=gateway)
    assert out["grounded"] is True and out["citations"]
    citation = out["citations"][0]
    assert citation["source_ref"] == "doi:10.1000/xyz" and citation["text"]
    assert out["ai_drafted"] is True and "人工定稿" in out["disclaimer"]


@pytest.mark.parametrize("gateway", ["清除率为 1.5 L/h [9]。"], indirect=True)
def test_引用编号越界视为编造出处被拒(kb, project, gateway, session, audit_reader):
    ingest(kb, project)
    with pytest.raises(BusinessRule) as exc:
        kb.answer_with_citations(project_id=project.id, question="清除率", actor="u-dm",
                                 gateway=gateway)
    assert "不存在的片段编号" in str(exc.value)      # 审计里另记为「编造出处」
    session.commit()
    assert any(e.action == "deny" and e.object_type == "knowledge_answer"
               for e in audit_reader(object_type="knowledge_answer"))


@pytest.mark.parametrize("gateway", ["清除率为 1.5 L/h [1]。该药安全性良好。"], indirect=True)
def test_未标注引用的句子被标出并拒绝采信(kb, project, gateway):
    ingest(kb, project)
    with pytest.raises(BusinessRule) as exc:
        kb.answer_with_citations(project_id=project.id, question="清除率", actor="u-dm",
                                 gateway=gateway, strict=True)
    assert "未标注引用" in str(exc.value)

    relaxed = kb.answer_with_citations(project_id=project.id, question="清除率", actor="u-dm",
                                       gateway=gateway, strict=False)
    assert relaxed["grounded"] is False
    assert any("安全性" in s for s in relaxed["uncited_sentences"])


@pytest.mark.parametrize("gateway", ["清除率为 1.5 L/h [1]。"], indirect=True)
def test_知识库没有可引用片段时拒绝凭空作答(kb, project, gateway):
    out = kb.answer_with_citations(project_id=project.id, question="毫不相关的问题内容xyz",
                                   actor="u-dm", gateway=gateway)
    assert out["answer"] == "" and out["grounded"] is False
    assert "拒绝凭空作答" in out["note"]
