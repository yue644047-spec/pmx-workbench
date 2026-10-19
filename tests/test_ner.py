# -*- coding: utf-8 -*-
"""EXT-07 NER 模型通道（接 AI 网关）的验收测试。

① F1 基线未标定不得判定达标 ② 未达标类型不进自动流程 ③ 跨文献单位冲突进人工裁决
④ 含患者隐私文本不出站/不进训练集、结果须经 EXT-08 复核、模型版本与语料来源留痕。
"""

from __future__ import annotations

import json

import pytest

from pmx.ai.gateway import AiGateway
from pmx.errors import BusinessRule
from pmx.ext.ner import ENTITY_TYPES, NerExtractor, canonical_unit
from pmx.ext.scan import ExtractionService

TEXT = "受试者 S01 单次口服 DrugA 100 mg，2 h 后血药浓度 2.5 ng/mL。"


def ner_transport(prompt: str, model_id: str, **_kw) -> dict:
    payload = [
        {"entity_type": "药物", "value": "DrugA", "unit": "", "anchor": "DrugA",
         "confidence": 0.96},
        {"entity_type": "剂量", "value": "100", "unit": "mg", "anchor": "100 mg",
         "confidence": 0.94},
        {"entity_type": "浓度", "value": "2.5", "unit": "ng/mL", "anchor": "2.5 ng/mL",
         "confidence": 0.92},
        {"entity_type": "时间点", "value": "2", "unit": "h", "anchor": "2 h",
         "confidence": 0.90},
    ]
    return {"text": json.dumps(payload, ensure_ascii=False), "tokens_in": 200,
            "tokens_out": 120, "model": "deepseek-chat-2026-01"}


@pytest.fixture()
def ner(session) -> NerExtractor:
    return NerExtractor(session, AiGateway(session, transport=ner_transport))


# ---------------- ① 基线 ----------------

def test_基线未标定时全部类型不进自动流程(ner):
    """验收①：文档里 F1 基线是 [待填写]，所以现在**不许**判定达标。"""
    policy = ner.flow_policy(measured_f1={t: 0.99 for t in ENTITY_TYPES})
    assert all(item["flow"] == "manual" for item in policy.values())
    assert "未标定" in policy["剂量"]["reason"]


def test_基线标定后按实测F1放行或拦截(ner, session):
    """验收①②：达标走自动，未达标进人工。"""
    ner.set_baseline(entity_type="剂量", f1=0.90, note="QA 于 QG4 标定", actor="qa")
    ner.set_baseline(entity_type="浓度", f1=0.95, note="QA 于 QG4 标定", actor="qa")
    policy = ner.flow_policy(measured_f1={"剂量": 0.93, "浓度": 0.90})
    assert policy["剂量"]["flow"] == "auto"
    assert policy["浓度"]["flow"] == "manual" and "低于基线" in policy["浓度"]["reason"]


def test_基线值必须在合法范围(ner):
    with pytest.raises(BusinessRule):
        ner.set_baseline(entity_type="剂量", f1=1.4, note="x", actor="qa")
    with pytest.raises(BusinessRule):
        ner.set_baseline(entity_type="不存在的类型", f1=0.9, note="x", actor="qa")


# ---------------- ④ 出站分级 ----------------

def test_受控文本不出站且显式降级(ner, project, session, audit_reader):
    """验收④：受控/患者数据不得出站；退回规则通道并标记降级，不假装模型跑过。"""
    result = ner.extract(project_id=project.id, text=TEXT, data_class="患者数据",
                         actor="u-ai", corpus_source="平台导入文本")
    assert result["degraded"] is True
    assert result["model"]["model"] == "local-rule-channel"
    assert "不得出站" in result["model"]["reason"]
    session.commit()
    assert any(e.object_type == "ner_extraction" for e in audit_reader(object_type="ner_extraction"))


def test_脱敏文本可走模型通道并留模型标识(ner, project, session, audit_reader):
    result = ner.extract(project_id=project.id, text=TEXT, data_class="脱敏", actor="u-ai",
                         corpus_source="公开文献")
    assert result["degraded"] is False
    assert result["model"]["model"] == "deepseek-chat"
    assert result["model"]["call_id"] and result["model"]["response_hash"]
    values = {e["entity_type"]: e["value"] for e in result["entities"]}
    assert values["剂量"] == "100" and values["浓度"] == "2.5"
    assert all(e["anchor"].startswith("text:") for e in result["entities"])
    session.commit()
    events = [e for e in audit_reader(object_type="ner_extraction")]
    assert events and "公开文献" in (events[0].after_json or "")


def test_语料来源不合法直接拒绝(ner, project):
    with pytest.raises(BusinessRule) as exc:
        ner.extract(project_id=project.id, text=TEXT, data_class="脱敏", actor="u-ai",
                    corpus_source="患者病历")
    assert "语料来源不合法" in str(exc.value)


# ---------------- ③ 单位冲突 ----------------

def test_跨文献单位冲突进人工裁决(ner, project):
    """验收③：mg 与 μg 是同一基准单位下的不同量纲，须人工裁决。"""
    def two_units(prompt: str, model_id: str, **_kw) -> dict:
        payload = [{"entity_type": "剂量", "value": "100", "unit": "mg",
                    "anchor": "100 mg", "confidence": 0.95, "drug": "DrugA"},
                   {"entity_type": "剂量", "value": "5000", "unit": "μg",
                    "anchor": "5000 μg", "confidence": 0.93, "drug": "DrugA"}]
        return {"text": json.dumps(payload, ensure_ascii=False), "model": "deepseek-chat"}

    extractor = NerExtractor(ner.session, AiGateway(ner.session, transport=two_units))
    result = extractor.extract(project_id=project.id, text="…", data_class="脱敏",
                               actor="u-ai", corpus_source="公开文献")
    assert result["conflicts"] and result["conflicts"][0]["source_units"] == ["mg", "μg"]
    assert result["conflicts"][0]["kind"] == "unit_mismatch"
    canonical = [e["canonical_value"] for e in result["entities"]]
    assert canonical == [100.0, 5.0]        # 5000 μg = 5 mg，归一化后才能比


def test_单位归一化表(ner):
    assert canonical_unit("μg") == ("mg", 0.001)
    assert canonical_unit("MIN") == ("h", pytest.approx(1 / 60))
    assert canonical_unit("mol/L") == ("mol/L", 1.0)


# ---------------- 与 EXT-08 联动 ----------------

def test_NER结果须经复核后才写入标准层(ner, project, session, store):
    """验收④：模型产出不因为「是模型给的」就免检。"""
    result = ner.extract(project_id=project.id, text=TEXT, data_class="脱敏", actor="u-ai",
                         corpus_source="公开文献")
    service = ExtractionService(session, store, recognizer=None)
    ref = store.put(f"l0/{project.id}/scan/lit-1.txt", TEXT.encode("utf-8"), lock=True)
    job = service.open_job_from_entities(
        project_id=project.id, actor="u-ai", document_type="文献抽取",
        source_object_key=ref.key, sha256=ref.sha256,
        entities=ner.to_review_entities(result), recognizer_version="deepseek-chat-2026-01")
    assert job.status == "待复核"
    with pytest.raises(BusinessRule):                     # 未复核不得写 L1
        service.finalize(job_id=job.id, reviewer="u-dm", dataset_code="DS-NER-L1", actor="u-dm")
    for field in service.fields_of(job.id):
        service.decide(field_id=field.id, actor="u-dm", decision="确认")
    out = service.finalize(job_id=job.id, reviewer="u-dm", dataset_code="DS-NER-L1",
                           actor="u-dm")
    assert out["dataset"].startswith("DS-NER-L1@")
