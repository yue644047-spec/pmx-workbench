# -*- coding: utf-8 -*-
"""AI 产出治理的验收测试：统一登记、定稿门槛、运营指标。"""

from __future__ import annotations

import pytest

from pmx.ai.client import DeepSeekClient
from pmx.ai.gateway import AiGateway
from pmx.ai.governance import AiGovernance, KINDS
from pmx.errors import BusinessRule
from pmx.rep.service import ReportService

L3 = {"AUC_inf": {"value": 66.667, "ref": "L3/run/AUC_inf"}}
GOOD = {"AUC_inf": 66.667}


@pytest.fixture()
def gov_ai(session) -> AiGovernance:
    return AiGovernance(session)


def register(ai, project, **over):
    kwargs = dict(project_id=project.id, kind="报告段落", source_ref="rpt-1@1",
                  payload={"text": "AI 写的结论"}, actor="u-ai", model="deepseek-chat",
                  ai_call_id="ai-1")
    kwargs.update(over)
    return ai.register(**kwargs)


def test_四类AI产出都可登记且待定稿(gov_ai, project):
    for kind in KINDS:
        artifact = register(gov_ai, project, kind=kind, source_ref=f"src-{kind}")
        assert artifact.state == "待定稿" and artifact.model == "deepseek-chat"


def test_未知产出类型被拒(gov_ai, project):
    with pytest.raises(BusinessRule):
        register(gov_ai, project, kind="凭空发明的东西")


def test_定稿与驳回都留痕(gov_ai, project, session, audit_reader):
    a1 = register(gov_ai, project, source_ref="rpt-1@1")
    gov_ai.finalize(artifact_id=a1.id, actor="u-dm", note="与原文一致")
    a2 = register(gov_ai, project, source_ref="rpt-2@1")
    gov_ai.reject(artifact_id=a2.id, actor="u-dm", reason="结论与文献不符")
    session.commit()
    assert gov_ai.get(a1.id).state == "已定稿" and gov_ai.get(a1.id).decided_by == "u-dm"
    assert gov_ai.get(a2.id).state == "已驳回"
    assert any(e.action == "sign" and e.object_type == "ai_artifact"
               for e in audit_reader(object_type="ai_artifact"))
    assert any(e.action == "deny" and e.object_type == "ai_artifact"
               for e in audit_reader(object_type="ai_artifact"))


def test_驳回必须写原因(gov_ai, project):
    artifact = register(gov_ai, project)
    with pytest.raises(BusinessRule) as exc:
        gov_ai.reject(artifact_id=artifact.id, actor="u-dm", reason="")
    assert "原因" in str(exc.value)


def test_重复定稿被拒(gov_ai, project):
    artifact = register(gov_ai, project)
    gov_ai.finalize(artifact_id=artifact.id, actor="u-dm")
    with pytest.raises(BusinessRule):
        gov_ai.finalize(artifact_id=artifact.id, actor="u-dm")


def test_未定稿的AI产出不得进正式产物(gov_ai, project):
    """一处判定、处处生效：正式产物引用前先查这个。"""
    a1 = register(gov_ai, project, source_ref="rpt-9@2")
    register(gov_ai, project, source_ref="rpt-9@2", kind="NER实体")
    with pytest.raises(BusinessRule) as exc:
        gov_ai.enforce_finalized(source_ref="rpt-9@2")
    assert "未人工定稿" in str(exc.value)

    gov_ai.finalize(artifact_id=a1.id, actor="u-dm")
    for artifact in gov_ai.pending():
        gov_ai.finalize(artifact_id=artifact.id, actor="u-dm")
    gov_ai.enforce_finalized(source_ref="rpt-9@2")        # 全部定稿后放行
    status = gov_ai.finalization_status(source_ref="rpt-9@2")
    assert status["pending"] == 0 and status["finalized"] == 2


def test_待办队列可按类型筛选(gov_ai, project):
    register(gov_ai, project, source_ref="a", kind="报告段落")
    register(gov_ai, project, source_ref="b", kind="NER实体")
    assert len(gov_ai.pending(project_id=project.id)) == 2
    assert len(gov_ai.pending(project_id=project.id, kind="NER实体")) == 1


def test_运营指标给出定稿率与驳回率(gov_ai, project):
    """审计会问：你们有没有人在看 AI 的输出。这两个数就是答案。"""
    for i in range(4):
        register(gov_ai, project, source_ref=f"src-{i}", kind="报告段落")
    pending = gov_ai.pending(project_id=project.id)
    gov_ai.finalize(artifact_id=pending[0].id, actor="u-dm")
    gov_ai.finalize(artifact_id=pending[1].id, actor="u-dm")
    gov_ai.reject(artifact_id=pending[2].id, actor="u-dm", reason="与文献不符")

    stats = gov_ai.stats(project_id=project.id)
    assert stats["total"] == 4 and stats["finalized"] == 2 and stats["rejected"] == 1
    assert stats["pending"] == 1
    assert stats["finalization_rate"] == 0.5 and stats["rejection_rate"] == 0.25
    assert stats["by_kind"]["报告段落"]["finalization_rate"] == 0.5
    assert "治理例会" in stats["note"]


def test_与报告域联动_AI段落登记为凭证(session, store, project, locked_dataset):
    """报告起草的 AI 段落自动登记成凭证，正式成文前受同一道门槛约束。"""
    from pmx.ana.review import ReviewService

    review = ReviewService(session)
    plan = review.create_plan(project_id=project.id, items={"结论": "一致"}, author="u-dm")
    r = review.open_review(run_id="ana-gov", plan_id=plan.id, author="u-dm")
    review.submit(review_id=r.id, results={"结论": "一致"}, actor="u-dm")
    review.release(review_id=r.id, reviewer="u-qa", approver="u-head")

    def fake_http(url, headers, payload, timeout):
        return {"choices": [{"message": {"content": "AI 起草的结论段"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 5},
                "model": "deepseek-chat-2026-01"}

    gateway = AiGateway(session, transport=DeepSeekClient(api_key="sk-test", http_post=fake_http))
    reports = ReportService(session, store)
    report = reports.generate(project_id=project.id, template_version="T1", run_id="ana-gov",
                              values=GOOD, l3=L3, actor="u-dm")
    ai_gov = AiGovernance(session)
    section = reports.ai_draft_section(report_id=report.id, gateway=gateway, actor="u-dm",
                                       prompt="写一段结论")
    artifact = ai_gov.register(project_id=project.id, kind="报告段落",
                               source_ref=f"{report.id}@{report.version}",
                               payload={"text": section["text"]}, actor="u-dm",
                               ai_call_id=section["call_id"], model=section["model"])
    with pytest.raises(BusinessRule):
        ai_gov.enforce_finalized(source_ref=f"{report.id}@{report.version}")
    ai_gov.finalize(artifact_id=artifact.id, actor="u-dm")
    ai_gov.enforce_finalized(source_ref=f"{report.id}@{report.version}")
    assert ai_gov.stats(project_id=project.id)["finalization_rate"] == 1.0
