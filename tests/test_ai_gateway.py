# -*- coding: utf-8 -*-
"""AI 网关验收测试：外部通用模型 API 的边界（口径变更后唯一允许的外部依赖）。

守三条：数据出站分级、调用留痕、输出一律初稿。
"""

from __future__ import annotations

import pytest

from pmx.ai.gateway import AiGateway, EgressDenied
from pmx.errors import PlatformError


def fake_transport(prompt: str, model_id: str, **_kw) -> dict:
    return {"text": f"[{model_id}] 针对「{prompt[:12]}」的初稿", "tokens_in": 120,
            "tokens_out": 64, "model": "deepseek-chat-2026-01"}


@pytest.fixture()
def gw(session) -> AiGateway:
    return AiGateway(session, transport=fake_transport)


def test_受控数据出站被拒并留审计(gw, project, session, audit_reader):
    with pytest.raises(EgressDenied) as exc:
        gw.call(project_id=project.id, purpose="起草报告结论", prompt="患者 AUC 数据……",
                data_class="受控", model_id="deepseek-chat", caller="u-dm")
    assert "禁止出站" in str(exc.value)
    session.commit()
    assert any(e.action == "deny" and e.object_type == "ai_call"
               for e in audit_reader(object_type="ai_call"))
    assert gw.history(project_id=project.id)[0].status == "denied"     # 拒绝也留痕


def test_患者数据出站被拒(gw, project):
    with pytest.raises(EgressDenied):
        gw.call(project_id=project.id, purpose="抽取病历", prompt="某患者的用药史",
                data_class="患者数据", model_id="deepseek-chat", caller="u-dm")


def test_脱敏数据可调用且输出标注为初稿(gw, project):
    out = gw.call(project_id=project.id, purpose="起草方法学段落", prompt="请用规范语言描述 NCA 流程",
                  data_class="脱敏", model_id="deepseek-chat", caller="u-dm")
    assert out["ai_drafted"] is True and out["finalized"] is False
    assert "人工定稿" in out["disclaimer"] and out["call_id"]


def test_调用留痕含模型标识与两个哈希(gw, project, session, audit_reader):
    out = gw.call(project_id=project.id, purpose="起草", prompt="把这段话改写成规范表述",
                  data_class="内部", model_id="deepseek-chat", caller="u-dm")
    call = gw.history(project_id=project.id)[0]
    assert call.model_id == "deepseek-chat" and call.model_version        # 模型标识与版本
    assert call.prompt_hash == out["prompt_hash"] and call.response_hash == out["response_hash"]
    assert call.tokens_in == 120 and call.tokens_out == 64
    session.commit()
    assert any(e.action == "create" and e.object_type == "ai_call"
               for e in audit_reader(object_type="ai_call"))


def test_未声明模型标识则拒绝(gw, project):
    """模型会漂移：没有模型标识就无法复现，直接拒绝而不是照跑。"""
    with pytest.raises(PlatformError) as exc:
        gw.call(project_id=project.id, purpose="起草", prompt="x", data_class="内部",
                model_id="", caller="u-dm")
    assert "模型标识" in str(exc.value)


def test_未配置客户端时拒绝而不是静默降级(gw, project, session):
    from pmx.ai.gateway import AiGateway as G

    bare = G(session)      # 没有 transport
    with pytest.raises(PlatformError) as exc:
        bare.call(project_id=project.id, purpose="起草", prompt="x", data_class="内部",
                  model_id="deepseek-chat", caller="u-dm")
    assert "未配置" in str(exc.value)


def test_同一提示词可追溯历史调用(gw, project):
    for _ in range(2):
        gw.call(project_id=project.id, purpose="起草", prompt="同一段提示词",
                data_class="内部", model_id="deepseek-chat", caller="u-dm")
    calls = gw.history(project_id=project.id)
    assert len(calls) == 2
    assert calls[0].prompt_hash == calls[1].prompt_hash
    assert calls[0].response_hash == calls[1].response_hash       # 响应可校验是否被改


def test_出站策略可查询(gw):
    policy = gw.egress_policy()
    assert policy["allowed"] == ["公开", "内部", "脱敏"]
    assert policy["forbidden"] == ["受控", "患者数据"]


def test_未知数据分级被拒(gw, project):
    with pytest.raises(PlatformError):
        gw.call(project_id=project.id, purpose="起草", prompt="x", data_class="绝密",
                model_id="deepseek-chat", caller="u-dm")


def test_AI初稿可直接喂给报告域的段落标注(gw, project):
    """与 REP-02 的衔接：网关产出的标注形状就是报告段落要的形状。"""
    out = gw.call(project_id=project.id, purpose="起草", prompt="写一段结论",
                  data_class="内部", model_id="deepseek-chat", caller="u-dm")
    section = {"text": out["text"], "ai_drafted": out["ai_drafted"],
               "finalized": out["finalized"], "model": out["model"]}
    assert section["ai_drafted"] is True and section["finalized"] is False
