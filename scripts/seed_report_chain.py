# -*- coding: utf-8 -*-
"""在 DEV 库里真跑一遍：QG5 复核放行 → 生成报告 → 审批 → 归档。

走的是与测试完全相同的服务层路径（ReviewService / ReportService），不是伪造数据。
目的：让「报告审批屏」有真实数据可用，同时验证 rep 域端到端。
"""
import sys
sys.path.insert(0, "src")

from sqlalchemy import select

from pmx.db import get_engine, session_scope
from pmx.gov.service import GovernanceService
from pmx.prj.models import Project
from pmx.ana.review import ReviewService
from pmx.rep.service import ReportService
from pmx.storage import default_store

RUN_ID = "ana-dev-2"
L3 = {"AUC_inf": {"value": 66.667, "ref": f"L3/{RUN_ID}/AUC_inf"},
      "Cmax": {"value": 10.0, "ref": f"L3/{RUN_ID}/Cmax"}}
VALUES = {"AUC_inf": 66.667, "Cmax": 10.0}

with session_scope(get_engine()) as session:
    project = session.execute(select(Project)).scalars().first()
    pid = project.id
    gov = GovernanceService(session)
    for uid, role in (("u-qa", "审阅人"), ("u-head", "批准人"), ("u-dm", "数据管理员")):
        if session.get(__import__("pmx.gov.models", fromlist=["User"]).User, uid) is None:
            gov.create_user(user_id=uid, display_name=uid, department="质量与合规",
                            qualified=True, actor="seed")
        gov.grant_role(user_id=uid, role=role, scope="project", project_id=pid, actor="seed")
    print("项目:", pid)

    review = ReviewService(session)
    rep = ReportService(session, default_store())

    plan = review.create_plan(project_id=pid, items={"结论": "与 SAP 一致"}, author="u-dm")
    rv = review.open_review(run_id=RUN_ID, plan_id=plan.id, author="u-dm")
    review.submit(review_id=rv.id, results={"结论": "与 SAP 一致"}, actor="u-dm")
    review.release(review_id=rv.id, reviewer="u-qa", approver="u-head")
    print("QG5 复核已放行:", rv.id)

    report = rep.generate(project_id=pid, template_version="T1", run_id=RUN_ID,
                          values=VALUES, l3=L3, actor="u-dm")
    print("报告已生成:", report.ref, "状态", report.state)

    # 草稿 → 提交 → 复核签署 → 批准（两步各自绑定当前身份，不能一步代签）
    report = rep.submit_for_approval(report_id=report.id, actor="u-dm")
    print("已提交审批:", report.state)
    report = rep.record_review(report_id=report.id, reviewer="u-qa", opinion="数值与 SAP 一致")
    print("已复核:", report.state)
    report = rep.approve_by_signer(report_id=report.id, approver="u-head",
                                   signer_name="批准人")
    print("已批准:", report.state)

    package = rep.archive(report_id=report.id, actor="u-dm")
    print("已归档:", getattr(package, "ref", package))
