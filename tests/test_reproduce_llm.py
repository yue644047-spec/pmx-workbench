# -*- coding: utf-8 -*-
"""LLM 抽取的验收测试：用假网关，不联网、不花钱。

守四条：
  ① 规则优先、LLM 补缺，来源要可追溯（sources）；
  ② 两者冲突时保留规则值并记 conflicts，**不静默丢**；
  ③ 模型输出不合规（无 JSON、非数值）→ 报错或丢弃，**不编造**；
  ④ 模型返回字段越界（不在白名单）→ 忽略。
"""

from __future__ import annotations

import json

import pytest

from pmx.ai.reproduce import (LlmExtractionError, extract_paper_with_llm, merge_extractions,
                              extract_paper)

TEXT = "A study of Drug X. We used NLME. doi:10.1234/abc.2020.001"


class FakeGateway:
    def __init__(self, payload=None, *, raw=None, error=None):
        self.payload, self.raw, self.error = payload, raw, error

    def call(self, **kwargs):
        if self.error is not None:
            raise self.error
        if self.raw is not None:
            return {"text": self.raw}
        return {"text": json.dumps(self.payload or {})}


def test_LLM补缺并标注来源():
    gateway = FakeGateway({"accessions": ["GSE123456"], "algorithms": ["FOCE"],
                           "reported": {"AUC_inf": 66.667}})
    paper = extract_paper_with_llm(TEXT, gateway=gateway, project_id="p1")
    assert "GSE123456" in paper.accessions
    assert "FOCE" in paper.algorithms and "NLME" in paper.algorithms
    assert paper.reported["auc_inf"] == pytest.approx(66.667)
    assert paper.sources["reported.auc_inf"] == "llm"


def test_冲突时保留规则值并记录():
    gateway = FakeGateway({"doi": "10.9999/wrong.2020"})
    paper = extract_paper_with_llm(TEXT, gateway=gateway, project_id="p1")
    assert paper.doi == "10.1234/abc.2020.001"          # 规则值优先
    assert any("doi" in item for item in paper.conflicts)


def test_非数值指标被丢弃而不是硬转():
    gateway = FakeGateway({"reported": {"CL": 1.5, "note": "n/a", "note2": None}})
    paper = extract_paper_with_llm(TEXT, gateway=gateway, project_id="p1")
    assert paper.reported == {"cl": 1.5}


def test_越界字段被忽略():
    gateway = FakeGateway({"hacked": "1", "title": "X"})
    paper = extract_paper_with_llm(TEXT, gateway=gateway, project_id="p1")
    assert not hasattr(paper, "hacked")
    assert paper.title.startswith("A study of Drug X")


def test_带围栏的JSON也能解析():
    gateway = FakeGateway(raw='```json\n{"algorithms": ["PBPK"]}\n```')
    paper = extract_paper_with_llm(TEXT, gateway=gateway, project_id="p1")
    assert "PBPK" in paper.algorithms


def test_没有JSON时报错而不是静默退化():
    gateway = FakeGateway(raw="抱歉，我无法回答")
    with pytest.raises(LlmExtractionError) as exc:
        extract_paper_with_llm(TEXT, gateway=gateway, project_id="p1")
    assert "JSON" in str(exc.value)


def test_模型返回为空时报错():
    gateway = FakeGateway(raw="   ")
    with pytest.raises(LlmExtractionError):
        extract_paper_with_llm(TEXT, gateway=gateway, project_id="p1")


def test_网关异常被转成明确错误():
    gateway = FakeGateway(error=RuntimeError("未配置 PMX_AI_API_KEY"))
    with pytest.raises(LlmExtractionError) as exc:
        extract_paper_with_llm(TEXT, gateway=gateway, project_id="p1")
    assert "模型调用失败" in str(exc.value)


def test_合并后缺失字段会被重新计算():
    rule = extract_paper("Only text with no identifiers at all here.")
    merged = merge_extractions(rule, {"accessions": ["GSE1"]})
    assert "dataset_source" not in merged.missing
    assert "doi" in merged.missing
