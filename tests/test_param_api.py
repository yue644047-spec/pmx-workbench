# -*- coding: utf-8 -*-
"""P1-FE-07 参数库屏的接口验收。

判据：
  ① 验证状态**读取时重算**，验证依据失效后列表立刻显示「未验证」并说明原因；
  ② 跨人群套用必须给出适用性警告，而不是让建模的人自己去猜；
  ③ 初值建议未人工确认之前不得进入正式拟合（尤其 AI 来源）；
  ④ 参数库是全局资产，但读写仍受能力矩阵约束。
"""

from __future__ import annotations

import pytest

from pmx.api.app import API_VERSION
from pmx.mod.library import ParameterLibrary

BASE = f"/api/{API_VERSION}"


@pytest.fixture()
def verified_engine(run):
    run.register_engine(engine_code="NCA", version="1.0.0", capability={"a": 1},
                        io_contract={"b": 2}, resource_profile={"c": 3}, actor="core")
    run.verify_engine(engine_code="NCA", version="1.0.0", report_ref="QVR-1", actor="qa")
    return "NCA@1.0.0"


def _add_estimate(session, run, ref: str, *, drug="万古霉素", population="患者",
                  params=None, structure="一室"):
    row = ParameterLibrary(session).add_estimate(
        drug=drug, population=population, structure=structure,
        params=params or {"CL": 4.1, "V": 38.0}, source_model_ref="model-vanc-1",
        verification_ref=ref, actor="u-dm", route="静脉", dose_range="1–2 g")
    session.commit()
    return row


def test_参数列表带验证状态与跨人群警告(client, session, run, verified_engine):
    _add_estimate(session, run, verified_engine)

    body = client.get(f"{BASE}/mod/parameters",
                      headers={"X-User-Id": "admin"},
                      params={"target_population": "儿童"}).json()
    assert body["meta"]["count"] == 1
    assert body["meta"]["populations"]
    item = body["data"][0]
    assert item["verified"] is True
    assert item["verification_detail"] == "引擎验证通过"
    assert "跨人群套用" in item["applicability_warning"]
    assert "患者" in item["applicability_warning"]
    assert "儿童" in item["applicability_warning"]
    assert item["params"]["CL"] == 4.1


def test_同一人群时不给跨人群警告(client, session, run, verified_engine):
    _add_estimate(session, run, verified_engine, population="儿童")
    body = client.get(f"{BASE}/mod/parameters", headers={"X-User-Id": "admin"},
                      params={"target_population": "儿童"}).json()
    assert body["data"][0]["applicability_warning"] == ""


def test_验证依据失效后列表立刻显示未验证(client, session, run, verified_engine):
    _add_estimate(session, run, verified_engine)
    from sqlalchemy import select

    from pmx.run.models import Engine

    engine = session.execute(select(Engine).where(Engine.engine_code == "NCA")).scalar_one()
    engine.verified = False            # 模拟基准验证被撤销
    session.commit()

    item = client.get(f"{BASE}/mod/parameters",
                      headers={"X-User-Id": "admin"}).json()["data"][0]
    assert item["verified"] is False
    assert "未通过基准验证" in item["verification_detail"]


def test_初值建议未确认前不能进拟合(client, session, run, verified_engine):
    _add_estimate(session, run, verified_engine)

    created = client.post(f"{BASE}/mod/suggestions", headers={"X-User-Id": "admin"},
                          json={"model_ref": "model-vanc-1", "drug": "万古霉素",
                                "target_population": "患者"}).json()
    suggestion_id = created["data"]["suggestion_id"]
    assert created["data"]["source"] == "library"
    assert created["data"]["params"]["CL"] == 4.1

    rejected = client.post(f"{BASE}/mod/suggestions/{suggestion_id}/apply",
                           headers={"X-User-Id": "admin"})
    assert rejected.status_code == 409
    assert "未经人工确认" in rejected.json()["detail"]

    confirmed = client.post(f"{BASE}/mod/suggestions/{suggestion_id}/confirm",
                            headers={"X-User-Id": "admin"},
                            json={"comment": "与本项目人群一致，采用"})
    assert confirmed.status_code == 200
    assert confirmed.json()["data"]["confirmed_by"] == "admin"

    applied = client.post(f"{BASE}/mod/suggestions/{suggestion_id}/apply",
                          headers={"X-User-Id": "admin"})
    assert applied.status_code == 200
    assert applied.json()["data"]["applied"] is True


def test_AI来源的建议同样要人工确认(client):
    created = client.post(f"{BASE}/mod/suggestions", headers={"X-User-Id": "admin"},
                          json={"model_ref": "model-x", "drug": "不存在于库里的药",
                                "target_population": "患者",
                                "ai_params": {"CL": 3.0}, "ai_call_id": "ai-1"}).json()
    assert created["data"]["source"] == "ai"
    rejected = client.post(
        f"{BASE}/mod/suggestions/{created['data']['suggestion_id']}/apply",
        headers={"X-User-Id": "admin"})
    assert rejected.status_code == 409


def test_参数库没有可用估计时明确拒绝(client):
    response = client.post(f"{BASE}/mod/suggestions", headers={"X-User-Id": "admin"},
                           json={"model_ref": "model-y", "drug": "查不到的药",
                                 "target_population": "患者"})
    assert response.status_code == 409
    assert "没有可用估计" in response.json()["detail"]


def test_建议列表带待确认计数(client, session, run, verified_engine):
    _add_estimate(session, run, verified_engine)
    client.post(f"{BASE}/mod/suggestions", headers={"X-User-Id": "admin"},
                json={"model_ref": "model-vanc-1", "drug": "万古霉素",
                      "target_population": "患者"})
    body = client.get(f"{BASE}/mod/suggestions", headers={"X-User-Id": "admin"},
                      params={"model_ref": "model-vanc-1"}).json()
    assert body["meta"]["count"] == 1
    assert body["meta"]["pending"] == 1
    assert body["data"][0]["source_text"] == "参数库"
    assert "不得进入正式拟合" in body["note"]


def test_参数库需要认证(client):
    assert client.get(f"{BASE}/mod/parameters").status_code == 401
