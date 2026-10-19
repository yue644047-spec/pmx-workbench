# -*- coding: utf-8 -*-
"""MOD-05 参数与初始值库的验收测试。

① 来源不明/未验证不得入库 ② 跨人群套用给适用性警告 ③ AI 建议须人工确认后才进拟合 ④ 血缘可回溯。
"""

from __future__ import annotations

import pytest

from pmx.errors import BusinessRule, PlatformError
from pmx.mod.library import ParameterLibrary, ValueSuggestion
from pmx.mod.service import ModelService

STRUCTURE = {"compartments": "一室", "absorption": "静脉推注"}
PARAMS = {"CL": 1.5, "V": 10.0}


@pytest.fixture()
def lib(session) -> ParameterLibrary:
    return ParameterLibrary(session)


@pytest.fixture()
def released_model(session, store, project, locked_dataset):
    """一个过 QG3 的模型（作为参数来源）与其 QG3 门记录（作为验证引用）。"""
    mod = ModelService(session, store)
    model = mod.create(project_id=project.id, code="M-SRC", structure=STRUCTURE, params=PARAMS,
                       actor="u-dm", variables=["USUBJID", "TIME", "CONC"],
                       dataset_code=locked_dataset, dataset_version=1,
                       assumptions=[{"text": "一室模型", "basis": "文献 A"}])
    mod.mark_reproducible(model_id=model.id, engine_ref="NLME@2.0.0", data_hash="d" * 64,
                          env_snapshot="py3.13/gcc13/openblas", actor="core")
    mod.submit_review(model_id=model.id, actor="u-dm")
    mod.release(model_id=model.id, reviewer="u-qa", approver="u-head", actor="u-dm")
    gate = [g for g in mod.gates._records_of("model_definition", model.id)
            if g.gate == "QG3"][-1]
    return model, gate.id


VALID_PARAMS = {"CL": 1.5, "V": 10.0, "IIV_CL": 0.25, "PROP_ERR": 0.2}


def add(lib, model, gate_id, **over):
    kwargs = dict(drug="DrugA", population="健康志愿者", params=VALID_PARAMS,
                  source_model_ref=model.ref, verification_ref=gate_id, actor="u-dm",
                  route="静脉推注", dose_range="50-200 mg", structure="一室")
    kwargs.update(over)
    return lib.add_estimate(**kwargs)


# ---------------- ① 入库门槛 ----------------

def test_来源不明的估计不得入库且留审计(lib, released_model, audit_reader, session):
    model, gate_id = released_model
    with pytest.raises(BusinessRule) as exc:
        add(lib, model, gate_id, source_model_ref="")
    assert "来源模型不明" in str(exc.value)
    assert lib.search(drug="DrugA") == []                  # 不入库
    session.commit()
    assert any(e.action == "deny" and e.object_type == "parameter_estimate"
               for e in audit_reader(object_type="parameter_estimate"))


def test_未通过验证的估计不得入库(lib, released_model):
    model, _ = released_model
    with pytest.raises(BusinessRule) as exc:
        add(lib, model, "", verification_ref="")
    assert "缺少验证记录引用" in str(exc.value)


def test_验证引用指向不存在或未放行的记录被拒(lib, released_model):
    model, gate_id = released_model
    with pytest.raises(BusinessRule) as exc:
        add(lib, model, gate_id, verification_ref="gate-不存在")
    assert "验证记录不存在" in str(exc.value)
    with pytest.raises(BusinessRule) as exc2:
        add(lib, model, gate_id, verification_ref="NLME@9.9.9")
    assert "引擎版本不存在" in str(exc2.value)


def test_验证通过则可入库(lib, released_model):
    model, gate_id = released_model
    row = add(lib, model, gate_id)
    assert row.id and row.verification_ref == gate_id


def test_可按药物人群结构检索(lib, released_model):
    model, gate_id = released_model
    add(lib, model, gate_id)
    add(lib, model, gate_id, population="患者", drug="DrugB")
    assert len(lib.search(drug="DrugA")) == 1
    assert len(lib.search(population="患者")) == 1
    assert len(lib.search(structure="一室")) == 2
    assert lib.search(drug="DrugC") == []


# ---------------- ② 跨人群套用警告 ----------------

def test_跨人群套用初值给出适用性警告(lib, released_model):
    model, gate_id = released_model
    add(lib, model, gate_id, population="健康志愿者")
    suggestion = lib.suggest_initial_values(model_ref=model.ref, drug="DrugA",
                                            target_population="肾功能不全", actor="u-dm")
    assert suggestion.warnings and suggestion.warnings[0]["kind"] == "cross_population"
    warning = suggestion.warnings[0]
    assert warning["source_population"] == "健康志愿者"
    assert warning["target_population"] == "肾功能不全"
    assert "跨人群套用须评估适用性" in warning["message"]


def test_同人群套用不产生警告(lib, released_model):
    model, gate_id = released_model
    add(lib, model, gate_id, population="患者")
    suggestion = lib.suggest_initial_values(model_ref=model.ref, drug="DrugA",
                                            target_population="患者", actor="u-dm")
    assert suggestion.warnings == []
    assert suggestion.params["CL"] == 1.5


# ---------------- ③ AI 建议须人工确认 ----------------

def test_AI建议未确认前不得进入正式拟合(lib, released_model, audit_reader, session):
    model, _ = released_model
    suggestion = lib.suggest_initial_values(model_ref=model.ref, drug="DrugA",
                                            target_population="患者", actor="u-ai",
                                            ai_params={"CL": 2.0, "V": 12.0},
                                            ai_call_id="ai-123")
    assert suggestion.source == "ai" and suggestion.confirmed_by == ""
    with pytest.raises(BusinessRule) as exc:
        lib.apply_to_fit(suggestion_id=suggestion.id, actor="u-dm")
    assert "未经人工确认" in str(exc.value)
    session.commit()
    assert any(e.action == "deny" and e.object_type == "value_suggestion"
               for e in audit_reader(object_type="value_suggestion"))


def test_人工确认后可用且确认动作留痕(lib, released_model, audit_reader, session):
    model, _ = released_model
    suggestion = lib.suggest_initial_values(model_ref=model.ref, drug="DrugA",
                                            target_population="患者", actor="u-ai",
                                            ai_params={"CL": 2.0, "V": 12.0},
                                            ai_call_id="ai-123")
    lib.confirm(suggestion_id=suggestion.id, actor="u-dm", comment="与文献一致")
    applied = lib.apply_to_fit(suggestion_id=suggestion.id, actor="u-dm")
    assert applied.applied is True
    assert applied.confirmed_by == "u-dm"
    session.commit()
    assert any(e.action == "sign" and e.object_type == "value_suggestion"
               for e in audit_reader(object_type="value_suggestion"))


def test_参数库没有命中且无AI建议则报错(lib, released_model):
    model, _ = released_model
    with pytest.raises(BusinessRule) as exc:
        lib.suggest_initial_values(model_ref=model.ref, drug="DrugZ",
                                   target_population="患者", actor="u-dm")
    assert "没有可用估计" in str(exc.value)


# ---------------- ④ 血缘回溯 ----------------

def test_入库参数可回溯到来源模型与验证记录(lib, released_model):
    model, gate_id = released_model
    row = add(lib, model, gate_id)
    chain = lib.lineage(row.id)
    steps = {item["step"]: item for item in chain["chain"]}
    assert steps["来源模型"]["ref"] == model.ref
    assert steps["来源模型"]["definition_hash"] == model.definition_hash
    assert steps["来源模型"]["state"] == "已放行"
    assert steps["验证记录"]["verified"] is True
    assert chain["complete"] is True


def test_血缘可查询不存在的估计时报错(lib):
    with pytest.raises(PlatformError):
        lib.lineage("par-不存在")
