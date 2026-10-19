# -*- coding: utf-8 -*-
"""AI 客户端与「初稿标注贯通」的验收测试。

纪律三条：密钥只从环境变量读、缺密钥明确拒绝、密钥不进日志与审计。
"""

from __future__ import annotations

import json

import pytest

from pmx.ai.client import DeepSeekClient, gateway_from_env
from pmx.ai.gateway import AiGateway
from pmx.errors import BusinessRule
from pmx.rep.service import ReportService

L3 = {"AUC_inf": {"value": 66.667, "ref": "L3/run/AUC_inf"}}
GOOD = {"AUC_inf": 66.667}


class FakeHttp:
    """假的 HTTP 通道：记录请求，返回固定响应。"""

    def __init__(self, text='{"ok": true}') -> None:
        self.calls: list[dict] = []
        self.text = text

    def __call__(self, url, headers, payload, timeout):
        self.calls.append({"url": url, "headers": headers, "payload": payload,
                           "timeout": timeout})
        return {"choices": [{"message": {"content": self.text}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                "model": "deepseek-chat-2026-01"}


def test_缺密钥时明确拒绝且不发请求(monkeypatch):
    monkeypatch.delenv("PMX_AI_API_KEY", raising=False)
    http = FakeHttp()
    client = DeepSeekClient(api_key="", http_post=http)
    with pytest.raises(BusinessRule) as exc:
        client("写一段结论", "deepseek-chat")
    assert "PMX_AI_API_KEY" in str(exc.value)
    assert http.calls == []                       # 一个请求都没发出去


def test_请求构造与响应解析():
    http = FakeHttp()
    client = DeepSeekClient(api_key="sk-test", base_url="https://api.deepseek.com/",
                            http_post=http)
    out = client("写一段结论", "deepseek-chat", temperature=0.2, max_tokens=256)
    assert out["text"] == '{"ok": true}' and out["tokens_in"] == 10
    assert out["model"] == "deepseek-chat-2026-01"        # 以服务端返回的版本为准
    call = http.calls[0]
    assert call["url"] == "https://api.deepseek.com/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer sk-test"
    assert call["payload"]["temperature"] == 0.2 and call["payload"]["max_tokens"] == 256


def test_密钥不出现在审计与调用记录里(monkeypatch, session, project):
    """模型标识与哈希进审计，密钥绝不进去。"""
    monkeypatch.setenv("PMX_AI_API_KEY", "sk-super-secret")
    gateway = AiGateway(session, transport=DeepSeekClient(http_post=FakeHttp("结论草稿")))
    out = gateway.call(project_id=project.id, purpose="起草", prompt="写一段结论",
                       data_class="脱敏", model_id="deepseek-chat", caller="u-dm")
    call = gateway.history(project_id=project.id)[0]
    blob = json.dumps({"meta": call.meta, "model": call.model_id,
                       "prompt_hash": call.prompt_hash,
                       "response_hash": call.response_hash}, ensure_ascii=False)
    assert "sk-super-secret" not in blob
    assert out["response_hash"] == call.response_hash


def test_未配置密钥时网关拒绝并且不静默降级(monkeypatch, session, project):
    monkeypatch.delenv("PMX_AI_API_KEY", raising=False)
    gateway = gateway_from_env(session)
    with pytest.raises(BusinessRule) as exc:
        gateway.call(project_id=project.id, purpose="起草", prompt="x", data_class="脱敏",
                     model_id="deepseek-chat", caller="u-dm")
    assert "未配置外部模型客户端" in str(exc.value)


def test_客户端自描述不含密钥():
    client = DeepSeekClient(api_key="sk-abc", base_url="https://example.com")
    described = client.describe()
    assert described["key_configured"] is True
    assert "sk-abc" not in json.dumps(described, ensure_ascii=False)


# ---------------- 初稿标注贯通 ----------------

def test_AI起草段落未经定稿不得进审批(monkeypatch, session, store, project, locked_dataset):
    """REP-02 的硬约束对 AI 起草同样有效，且起草走的是同一个网关。"""
    from pmx.ana.review import ReviewService
    from pmx.gov.quality import QualityGateService

    # 先让 run 过 QG5（成文的前置）
    review = ReviewService(session)
    plan = review.create_plan(project_id=project.id, items={"结论": "与 SAP 一致"}, author="u-dm")
    r = review.open_review(run_id="ana-ai", plan_id=plan.id, author="u-dm")
    review.submit(review_id=r.id, results={"结论": "与 SAP 一致"}, actor="u-dm")
    review.release(review_id=r.id, reviewer="u-qa", approver="u-head")

    gateway = AiGateway(session, transport=DeepSeekClient(api_key="sk-test",
                                                         http_post=FakeHttp("AI 写的结论段")))
    reports = ReportService(session, store)
    report = reports.generate(project_id=project.id, template_version="T1", run_id="ana-ai",
                              values=GOOD, l3=L3, actor="u-dm")
    section = reports.ai_draft_section(report_id=report.id, gateway=gateway, actor="u-dm",
                                       prompt="根据 AUC 写一段结论")
    assert section["ai_drafted"] is True and section["finalized"] is False
    assert "人工定稿" in section["disclaimer"]

    with pytest.raises(BusinessRule) as exc:
        reports.submit_for_approval(report_id=report.id, actor="u-dm")
    assert "AI 起草" in str(exc.value)

    reports.finalize_sections(report_id=report.id, actor="u-dm")
    assert reports.submit_for_approval(report_id=report.id, actor="u-dm").state == "待复核"


def test_AI起草受数据出站分级约束(monkeypatch, session, store, project):
    """受控/患者数据：网关直接拒绝，起草拿不到任何内容。"""
    from pmx.ana.review import ReviewService

    review = ReviewService(session)
    plan = review.create_plan(project_id=project.id, items={"结论": "一致"}, author="u-dm")
    r = review.open_review(run_id="ana-ctl", plan_id=plan.id, author="u-dm")
    review.submit(review_id=r.id, results={"结论": "一致"}, actor="u-dm")
    review.release(review_id=r.id, reviewer="u-qa", approver="u-head")
    reports = ReportService(session, store)
    report = reports.generate(project_id=project.id, template_version="T1", run_id="ana-ctl",
                              values=GOOD, l3=L3, actor="u-dm")
    gateway = AiGateway(session, transport=DeepSeekClient(api_key="sk-test",
                                                         http_post=FakeHttp("不该出现")))
    from pmx.ai.gateway import EgressDenied

    with pytest.raises(EgressDenied):
        reports.ai_draft_section(report_id=report.id, gateway=gateway, actor="u-dm",
                                 prompt="含患者数据的段落", data_class="患者数据")
