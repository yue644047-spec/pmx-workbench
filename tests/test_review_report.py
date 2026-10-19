# -*- coding: utf-8 -*-
"""ANA-14 结果评审（QG5）与 REP-02/03/04 报告链（QG6/QG7）的验收测试。

覆盖 V2.1 场景链 S1 的收口三段：结果评审 → 成文与签发 → 归档。
成文之前先过 QG5 —— 这就是 S1 链的物理顺序，测试也照这个顺序走。
"""

from __future__ import annotations

import pytest

from pmx.ana.review import ReviewService
from pmx.errors import AuthDenied, PlatformError, RoleConflict
from pmx.rep.models import STATE_ARCHIVED, STATE_DRAFT, STATE_STALE
from pmx.rep.service import ReportService

DISPLAY = "张三"

L3 = {"AUC_inf": {"value": 66.667, "ref": "L3/ana-run-1/AUC_inf"},
      "Cmax": {"value": 10.0, "ref": "L3/ana-run-1/Cmax"}}
GOOD = {"AUC_inf": 66.667, "Cmax": 10.0}


@pytest.fixture()
def review(session) -> ReviewService:
    return ReviewService(session)


@pytest.fixture()
def rep(session, store) -> ReportService:
    return ReportService(session, store)


@pytest.fixture()
def sap(review, project):
    return review.create_plan(project_id=project.id,
                              items={"AUC_inf": 66.667, "Cmax": 10.0, "结论": "与 SAP 一致"},
                              author="u-dm")


def release_qg5(review, project, run_id: str, *, results=None) -> str:
    """把某个分析运行推到 QG5 已放行（成文的前置条件）。"""
    plan = review.create_plan(project_id=project.id, items={"结论": "与 SAP 一致"}, author="u-dm")
    r = review.open_review(run_id=run_id, plan_id=plan.id, author="u-dm")
    review.submit(review_id=r.id, results=results or {"结论": "与 SAP 一致"}, actor="u-dm")
    review.release(review_id=r.id, reviewer="u-qa", approver="u-head")
    return run_id


@pytest.fixture()
def gen(rep, review, project):
    """生成报告：先过 QG5，再走 REP-02。"""
    def _gen(*, run_id: str, values: dict, l3: dict = L3, sections=None, actor: str = "u-dm"):
        release_qg5(review, project, run_id)
        return rep.generate(project_id=project.id, template_version="T1", run_id=run_id,
                            values=values, l3=l3, actor=actor, sections=sections)
    return _gen


# ---------------- ANA-14 QG5 ----------------

def test_结果与SAP不一致且无偏离说明则不得放行(review, sap, audit_reader, session):
    """验收①：列出不一致项。"""
    r = review.open_review(run_id="ana-1", plan_id=sap.id, author="u-dm")
    with pytest.raises(PlatformError) as exc:
        review.submit(review_id=r.id,
                      results={"AUC_inf": 90.0, "Cmax": 10.0, "结论": "与 SAP 一致"}, actor="u-dm")
    assert "AUC_inf" in str(exc.value)
    session.commit()
    assert any(e.action == "deny" and e.object_type == "analysis_review"
               for e in audit_reader(object_type="analysis_review"))


def test_偏离须由复核人确认且提出人不得自证(review, sap):
    """验收②。"""
    note = review.record_deviation(run_id="ana-1", item="AUC_inf", expected="66.667",
                                   observed="90.0", reason="采样点不足", actor="u-dm")
    with pytest.raises(RoleConflict):
        review.confirm_deviation(deviation_id=note.id, reviewer="u-dm")
    review.confirm_deviation(deviation_id=note.id, reviewer="u-qa", comment="同意")
    r = review.open_review(run_id="ana-1", plan_id=sap.id, author="u-dm")
    submitted = review.submit(review_id=r.id,
                              results={"AUC_inf": 90.0, "Cmax": 10.0, "结论": "与 SAP 一致"},
                              actor="u-dm")
    assert submitted.state == "待复核"


def test_编制人不得复核或批准自己的评审(review, sap):
    r = review.open_review(run_id="ana-2", plan_id=sap.id, author="u-dm")
    review.submit(review_id=r.id, results={"AUC_inf": 66.667, "Cmax": 10.0, "结论": "与 SAP 一致"},
                  actor="u-dm")
    with pytest.raises(RoleConflict):
        review.release(review_id=r.id, reviewer="u-dm", approver="u-head")


def test_放行后登记QG5门记录且下游可引用(review, sap):
    r = review.open_review(run_id="ana-3", plan_id=sap.id, author="u-dm")
    review.submit(review_id=r.id, results={"AUC_inf": 66.667, "Cmax": 10.0, "结论": "与 SAP 一致"},
                  actor="u-dm")
    review.release(review_id=r.id, reviewer="u-qa", approver="u-head")
    review.ensure_released(run_id="ana-3")          # 不抛错


def test_未过QG5的结果不得进报告(review, rep, project):
    with pytest.raises(PlatformError):
        review.ensure_released(run_id="ana-4")
    with pytest.raises(PlatformError) as exc:
        rep.generate(project_id=project.id, template_version="T1", run_id="ana-4",
                     values=GOOD, l3=L3, actor="u-dm")
    assert "QG5" in str(exc.value)


def test_SAP事后修改须走变更控制并触发重新评审(review, sap, audit_reader, session):
    """验收③。"""
    with pytest.raises(AuthDenied):
        review.amend_plan(plan_id=sap.id, items={"AUC_inf": 70.0}, actor="u-dm",
                          change_request="")
    r = review.open_review(run_id="ana-5", plan_id=sap.id, author="u-dm")
    review.submit(review_id=r.id, results={"AUC_inf": 66.667, "Cmax": 10.0, "结论": "与 SAP 一致"},
                  actor="u-dm")
    review.release(review_id=r.id, reviewer="u-qa", approver="u-head")
    new_plan = review.amend_plan(plan_id=sap.id, items={"AUC_inf": 70.0}, actor="u-pm",
                                 change_request="CR-7")
    assert new_plan.version == 2
    assert review.get(r.id).state == "编制中"        # 退回重评
    assert not review.gates.is_released(gate="QG5", object_type="analysis_run",
                                        object_id="ana-5")   # 已放行的门也回退了


# ---------------- REP-02 生成与一致性 ----------------

def test_报告取值与L3不一致则阻断且不产出草稿(gen, rep, project, audit_reader, session):
    """验收①：返回不一致字段清单，且没有草稿落库。"""
    with pytest.raises(PlatformError) as exc:
        gen(run_id="ana-6", values={"AUC_inf": 99.9, "Cmax": 10.0})
    assert "AUC_inf" in str(exc.value)
    assert rep.versions(project_id=project.id) == []
    session.commit()
    assert any(e.action == "deny" and e.object_type == "report"
               for e in audit_reader(object_type="report"))


def test_字段缺少溯源信息时拒绝生成(gen):
    with pytest.raises(PlatformError) as exc:
        gen(run_id="ana-7", values={**GOOD, "作者感想": "很好"})
    assert "溯源" in str(exc.value)


def test_可从报告取值反查L3字段(gen, rep):
    """验收④。"""
    report = gen(run_id="ana-8", values=GOOD)
    assert rep.trace_value(report_id=report.id, field="AUC_inf") == "L3/ana-run-1/AUC_inf"


def test_数据源更新后原报告被标记过期(gen, rep):
    """验收②：再次提交前须重生成。"""
    report = gen(run_id="ana-9", values=GOOD)
    assert rep.mark_source_updated(run_id="ana-9", actor="u-dm") == [report.id]
    assert rep.get(report.id).state == STATE_STALE
    with pytest.raises(PlatformError):
        rep.submit_for_approval(report_id=report.id, actor="u-dm")


def test_未定稿的AI起草段落不得进入审批(gen, rep):
    """验收③。"""
    report = gen(run_id="ana-10", values=GOOD,
                 sections=[{"text": "结论：暴露量与文献一致", "ai_drafted": True,
                            "finalized": False}])
    with pytest.raises(PlatformError) as exc:
        rep.submit_for_approval(report_id=report.id, actor="u-dm")
    assert "AI 起草" in str(exc.value)
    rep.finalize_sections(report_id=report.id, actor="u-dm")
    assert rep.submit_for_approval(report_id=report.id, actor="u-dm").state == "待复核"


# ---------------- REP-04 审批 QG6 ----------------

def approved(gen, rep, run_id: str):
    report = gen(run_id=run_id, values=GOOD)
    rep.submit_for_approval(report_id=report.id, actor="u-dm")
    rep.approve(report_id=report.id, reviewer="u-qa", approver="u-head", signer_name=DISPLAY)
    return report


def test_编制人不得担任复核或批准(gen, rep):
    """验收①。"""
    report = gen(run_id="ana-21", values=GOOD)
    rep.submit_for_approval(report_id=report.id, actor="u-dm")
    with pytest.raises(RoleConflict) as exc:
        rep.approve(report_id=report.id, reviewer="u-dm", approver="u-head")
    assert "重合" in str(exc.value)


def test_签名绑定报告版本且四要素齐全(gen, rep):
    """验收②。"""
    report = approved(gen, rep, "ana-22")
    signatures = rep.gates.signatures_of(object_type="report", object_id=report.id)
    assert signatures and signatures[-1].meaning == "批准"
    assert signatures[-1].signer_name == DISPLAY
    assert signatures[-1].object_version == str(report.version)
    assert signatures[-1].signature_hash and signatures[-1].content_hash


def test_审批后被修改则签名失效且拒绝归档(gen, rep):
    """验收③。"""
    report = approved(gen, rep, "ana-23")
    report.values = {**report.values, "AUC_inf": 66.0}      # 悄悄改了报告内容
    rep.session.flush()
    with pytest.raises(PlatformError) as exc:
        rep.archive(report_id=report.id, actor="u-dm", reviewer="u-qa", approver="u-head")
    assert "签名失效" in str(exc.value)


def test_拒签回退编制环节并记录意见(gen, rep, audit_reader, session):
    """验收④。"""
    report = gen(run_id="ana-24", values=GOOD)
    rep.submit_for_approval(report_id=report.id, actor="u-dm")
    rep.reject_signature(report_id=report.id, actor="u-head", reason="结论表述需修改")
    back = rep.get(report.id)
    assert back.state == STATE_DRAFT
    assert any("拒签" in o["text"] for o in back.opinions)
    session.commit()
    assert any(e.action == "deny" and e.object_type == "report"
               for e in audit_reader(object_type="report"))


# ---------------- REP-03 归档 QG7 ----------------

def test_未过审批的报告不得归档且不产出归档包(gen, rep, session):
    """验收①。"""
    from sqlalchemy import select

    from pmx.rep.models import ArchivePackage

    report = gen(run_id="ana-30", values=GOOD)
    with pytest.raises(PlatformError):
        rep.archive(report_id=report.id, actor="u-dm", reviewer="u-qa", approver="u-head")
    assert session.execute(select(ArchivePackage)).scalars().all() == []


def test_归档成功且登记QG7门记录(gen, rep, project):
    """验收④：归档动作与 QG7 记录衔接，包在对象锁保护下。"""
    report = approved(gen, rep, "ana-31")
    package = rep.archive(report_id=report.id, actor="u-dm", reviewer="u-qa",
                          approver="u-head")
    assert package.content_hash and package.object_key.startswith(f"l4/{project.id}/reports/")
    refs = rep.store.versions(package.object_key)
    assert refs and refs[-1].locked
    assert rep.get(report.id).state == STATE_ARCHIVED
    assert rep.gates.is_released(gate="QG7", object_type="report", object_id=report.id)


def test_内容哈希不符时自动重新导出且失败与重试各留审计(gen, rep, audit_reader, session):
    """验收③：哈希不符 → 自动重新导出一次；失败与重试各一条审计；仍不符则中止。"""
    report = approved(gen, rep, "ana-32")
    with pytest.raises(PlatformError) as exc:
        rep.archive(report_id=report.id, actor="u-dm", reviewer="u-qa",
                    approver="u-head", expected_hash="0" * 64)
    assert "归档中止" in str(exc.value)
    session.commit()
    reasons = [e.reason for e in audit_reader(object_type="report")]
    assert any("哈希校验失败" in r for r in reasons)
    assert any("重新导出完成" in r for r in reasons)


def test_哈希先核对一致时一次通过不触发重导出(gen, rep):
    """验收③的另一半：调用方先取哈希再发起归档，一次成功。"""
    report = approved(gen, rep, "ana-34")
    expected = rep.preview_hash(report_id=report.id)
    package = rep.archive(report_id=report.id, actor="u-dm", reviewer="u-qa",
                          approver="u-head", expected_hash=expected)
    assert package.reexport_count == 0 and package.content_hash == expected


def test_更正产出新版本并记录更正关系(gen, rep):
    """验收②：原归档包不动，新版本标注更正关系。"""
    report = approved(gen, rep, "ana-33")
    first = rep.archive(report_id=report.id, actor="u-dm", reviewer="u-qa", approver="u-head")
    corrected = rep.correct(report_id=report.id, actor="u-dm")
    assert corrected.version == report.version + 1
    assert corrected.supersedes == report.ref
    assert rep.store.versions(first.object_key)[-1].locked      # 原包仍在且只读
