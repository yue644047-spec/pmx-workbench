# -*- coding: utf-8 -*-
"""报告模板（REP-01）、内容预览与版本 diff 的验收。

守四条：
  ① 模板版本只增不改，同一 code 同时只有一个「生效」版本；
  ② 起草人不得复核自己的模板；
  ③ 报告预览必须给出取值、L3 溯源、章节与 AI 未定稿数（批准人不能盲签）；
  ④ 版本 diff 只说「哪些字段变了」，不替审批人判断该不该重新审批。
"""

from __future__ import annotations

import pytest

from pmx.ana.review import ReviewService
from pmx.api.app import API_VERSION
from pmx.errors import BusinessRule, RoleConflict
from pmx.rep.service import ReportService
from pmx.rep.templates import TemplateService

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}


def _project(client, code: str) -> str:
    response = client.post(f"{BASE}/prj/projects", headers=ADMIN, json={
        "code": code, "name": f"{code} 项目", "indication": "实体瘤", "region": "NMPA",
        "data_class": "受控", "owner_id": "u-owner", "compliance_owner_id": "u-qa"})
    assert response.status_code == 201, response.text
    return response.json()["data"]["project_id"]


# ---------------- REP-01 模板 ----------------

def test_模板版本只增不改且同时只有一个生效(session):
    service = TemplateService(session)
    first = service.draft(project_id="prj-tpl", code="RPT", name="报告模板",
                          sections=[{"title": "摘要"}], actor="u-dm")
    second = service.draft(project_id="prj-tpl", code="RPT", name="报告模板",
                           sections=[{"title": "摘要"}, {"title": "方法"}], actor="u-dm")
    assert (first.version, second.version) == (1, 2)

    service.review(template_id=second.id, reviewer="u-qa")
    service.publish(template_id=second.id, actor="u-qa")
    assert service.get(second.id).state == "生效"

    # 发布旧版本会把新版本标为「已替代」——同时只能有一个生效版本
    service.review(template_id=first.id, reviewer="u-qa")
    service.publish(template_id=first.id, actor="u-qa")
    assert service.get(first.id).state == "生效"
    assert service.get(second.id).state == "已替代"
    assert service.effective(project_id="prj-tpl", code="RPT").version == 1


def test_模板四眼与必填校验(session):
    service = TemplateService(session)
    template = service.draft(project_id="prj-tpl", code="RPT", name="报告模板",
                             sections=[{"title": "摘要"}], actor="u-dm")
    with pytest.raises(RoleConflict):
        service.review(template_id=template.id, reviewer="u-dm")
    with pytest.raises(BusinessRule):
        service.publish(template_id=template.id, actor="u-qa")   # 未复核不得生效
    with pytest.raises(BusinessRule):
        service.draft(project_id="prj-tpl", code="RPT", name="报告模板",
                      sections=[], actor="u-dm")
    with pytest.raises(BusinessRule):
        service.draft(project_id="prj-tpl", code="RPT", name="报告模板",
                      sections=[{"title": "  "}], actor="u-dm")


def test_模板接口走四眼且只读角色不能改(client):
    project_id = _project(client, "P-TPL-API")
    response = client.post(f"{BASE}/rep/templates", headers=ADMIN, json={
        "project_id": project_id, "code": "PMX-REPORT", "name": "默认模板",
        "sections": [{"title": "摘要"}, {"title": "方法"}]})
    assert response.status_code == 201, response.text
    template_id = response.json()["data"]["template_id"]

    listing = client.get(f"{BASE}/rep/templates", headers=ADMIN,
                         params={"project_id": project_id}).json()
    assert listing["data"][0]["state"] == "草稿"
    assert listing["meta"]["can_review"] is True

    # 审阅人可复核/生效，但不能起草
    reviewer = {"X-User-Id": "compliance.officer"}
    assert client.post(f"{BASE}/rep/templates", headers=reviewer, json={
        "project_id": project_id, "code": "X", "name": "X",
        "sections": [{"title": "摘要"}]}).status_code == 403
    assert client.post(f"{BASE}/rep/templates/{template_id}/review",
                       headers=reviewer).status_code == 200
    assert client.post(f"{BASE}/rep/templates/{template_id}/publish",
                       headers=reviewer).status_code == 200
    listing = client.get(f"{BASE}/rep/templates", headers=ADMIN,
                         params={"project_id": project_id}).json()
    assert listing["data"][0]["state"] == "生效"


# ---------------- 预览与版本 diff ----------------

def _make_reports(project_id: str) -> tuple[str, str]:
    """直接走服务层造两版报告（QG5 前置在这里补齐，不伪造状态）。"""
    from pmx.db import get_engine, session_scope
    from pmx.rep.models import Report

    with session_scope(get_engine()) as session:
        review = ReviewService(session)
        plan = review.create_plan(project_id=project_id, items={"结论": "与 SAP 一致"},
                                  author="u-dm")
        row = review.open_review(run_id="ana-prev-1", plan_id=plan.id, author="u-dm")
        review.submit(review_id=row.id, results={"结论": "与 SAP 一致"}, actor="u-dm")
        review.release(review_id=row.id, reviewer="u-qa", approver="u-head")

        service = ReportService(session)
        first = service.generate(
            project_id=project_id, template_version="PMX-REPORT@1", run_id="ana-prev-1",
            values={"AUC_inf": 66.667, "Cmax": 10.0},
            l3={"AUC_inf": {"value": 66.667, "ref": "L3/ana-prev-1/AUC_inf"},
                "Cmax": {"value": 10.0, "ref": "L3/ana-prev-1/Cmax"}},
            actor="u-dm",
            sections=[{"text": "人工写的摘要", "ai_drafted": False}])
        second = service.generate(
            project_id=project_id, template_version="PMX-REPORT@2", run_id="ana-prev-1",
            values={"AUC_inf": 66.667, "Cmax": 10.8, "Half_life": 6.2},
            l3={"AUC_inf": {"value": 66.667, "ref": "L3/ana-prev-1/AUC_inf"},
                "Cmax": {"value": 10.8, "ref": "L3/ana-prev-1/Cmax"},
                "Half_life": {"value": 6.2, "ref": "L3/ana-prev-1/Half_life"}},
            actor="u-dm",
            sections=[{"text": "人工写的摘要", "ai_drafted": False},
                      {"text": "AI 起草的结果段", "ai_drafted": True, "finalized": False,
                       "model": "deepseek-chat"}])
        # 引用一次，避免 lint 认为变量未用（同时确认两版都在）
        assert session.get(Report, first.id) and session.get(Report, second.id)
        return first.id, second.id


def test_报告列表与预览给出真实字段数与AI未定稿数(client):
    project_id = _project(client, "P-REP-PREVIEW")
    first_id, second_id = _make_reports(project_id)

    listing = client.get(f"{BASE}/rep/reports", headers=ADMIN,
                         params={"project_id": project_id}).json()["data"]
    assert [item["report_id"] for item in listing] == [first_id, second_id]
    assert [item["fields"] for item in listing] == [2, 3]
    assert [item["ai_pending"] for item in listing] == [0, 1]

    detail = client.get(f"{BASE}/rep/reports/{second_id}", headers=ADMIN).json()["data"]
    assert detail["values"]["Cmax"] == 10.8
    assert detail["provenance"]["Cmax"] == "L3/ana-prev-1/Cmax"
    assert detail["template_version"] == "PMX-REPORT@2"
    assert detail["ai_sections"] == 1 and detail["ai_pending"] == 1
    assert len(detail["sections"]) == 2


def test_版本diff列出变更新增与模板变化(client):
    project_id = _project(client, "P-REP-DIFF")
    first_id, second_id = _make_reports(project_id)

    body = client.get(f"{BASE}/rep/reports/{second_id}/diff", headers=ADMIN,
                      params={"against": "1"}).json()["data"]
    changes = {item["field"]: item["change"] for item in body["fields"]}
    assert changes["Cmax"] == "changed"
    assert changes["Half_life"] == "added"
    assert changes["AUC_inf"] == "same"
    assert body["template"]["changed"] is True
    assert body["sections"]["changed"] is True
    assert body["changed_count"] == 2

    # 跨项目对比必须被拒，不能拿别的项目当基准
    other = _project(client, "P-REP-DIFF-2")
    response = client.get(f"{BASE}/rep/reports/{second_id}/diff", headers=ADMIN,
                          params={"against": other})
    assert response.status_code == 409
