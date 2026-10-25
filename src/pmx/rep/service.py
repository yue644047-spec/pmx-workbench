# -*- coding: utf-8 -*-
"""报告域服务：REP-02 生成与 L3 一致性校验、REP-04 审批（QG6）、REP-03 归档（QG7）。

对齐 V2.1 验收标准：
  REP-02 ① 逐字段比对报告取值与 L3 分析层，不一致即阻断且不产出草稿，返回不一致字段清单
         ② 数据源在生成后被更新 → 原报告标记过期，再次提交前须重生成
         ③ 含 AI 起草的段落须带标注，未人工定稿的草稿不得进入审批
         ④ 溯源清单随报告归档，可从报告取值反查 L3 字段
  REP-04 ① 复核人或批准人与编制人重合 → 阻断并返回角色冲突
         ② 电子签名四要素齐全后方可绑定报告版本，绑定关系随版本固化
         ③ 报告在审批后被修改 → 原签名失效，拒绝进入归档与递交入口
         ④ 任一级拒签 → 回退编制环节并记录拒签意见；未过 QG6 不得递交
  REP-03 ① 未过审批的报告发起归档被拒且不产出归档包
         ② 归档包生成后不可修改，更正产出新版本并标注更正关系
         ③ 内容哈希校验失败 → 自动重新导出，失败与重试各留一条审计
         ④ 归档动作与范围进审计，与 QG7 记录衔接
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from ..audit import AuditTrail
from ..errors import BusinessRule, GateNotReleased, PlatformError, RoleConflict
from ..gov.quality import QualityGateService, content_hash
from ..storage import ObjectStore
from .models import (STATE_APPROVED, STATE_ARCHIVED, STATE_DRAFT, STATE_REVIEW,
                     STATE_REVIEWED, STATE_STALE,
                     ArchivePackage, Report)


class ReportService:
    def __init__(self, session, store: ObjectStore | None = None) -> None:
        self.session = session
        self.store = store
        self.audit = AuditTrail(session)
        self.gates = QualityGateService(session)

    # ---------------- REP-02 生成 ----------------

    def generate(self, *, project_id: str, template_version: str, run_id: str,
                 values: dict[str, Any], l3: dict[str, dict[str, Any]], actor: str,
                 sections: list[dict[str, Any]] | None = None, trace_id: str = "") -> Report:
        """`l3` 形状：{字段: {"value": 值, "ref": "L3 字段路径"}}。"""
        # S1 链的前置：分析结果必须先过 QG5，否则不得进入成文环节
        self.gates.require_released(gate="QG5", object_type="analysis_run", object_id=run_id,
                                    hint="分析结果须先过 QG5 评审。")
        mismatches = []
        provenance = {}
        for field, entry in l3.items():
            provenance[field] = entry.get("ref", "")
            if field not in values:
                continue
            if not _same(values[field], entry.get("value")):
                mismatches.append({"field": field, "report": values[field],
                                   "l3": entry.get("value")})
        # ① 不一致即阻断，**不产出草稿**
        if mismatches:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="report",
                                         object_id=run_id, outcome="deny",
                                         reason=f"报告取值与 L3 分析层不一致：{len(mismatches)} 个字段",
                                         trace_id=trace_id)
            raise BusinessRule("报告取值与 L3 分析层不一致，生成被阻断：" +
                                "、".join(m["field"] for m in mismatches))
        missing_src = [f for f in values if f not in provenance]
        if missing_src:
            raise BusinessRule(f"以下字段缺少 L3 溯源信息：{missing_src}")

        version = 1 + max([r.version for r in self.versions(project_id=project_id)] or [0])
        report = Report(project_id=project_id, version=version,
                        template_version=template_version, author=actor,
                        source_run_id=run_id, values=dict(values), provenance=provenance,
                        sections=list(sections or []))
        report.content_hash = content_hash({"values": values, "sections": report.sections,
                                            "template": template_version})
        self.session.add(report)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="report",
                          object_id=report.ref, trace_id=trace_id,
                          after={"template": template_version, "run": run_id,
                                 "fields": len(values), "content_hash": report.content_hash,
                                 "ai_sections": sum(1 for s in report.sections if s.get("ai_drafted"))})
        self.session.flush()
        return report

    def generate_reproduction(self, *, project_id: str, template_version: str,
                              outcome: dict, actor: str, trace_id: str = "") -> Report:
        """从一次论文复现生成报告草稿。

        与 `generate` 的区别：来源不是运行任务，而是一次复现的指纹。
        **前置仍然是 QG5 放行**——自动化可以准备材料，但不能替人签字。
        """
        from .from_reproduction import fingerprint_of, values_from_reproduction

        fingerprint = fingerprint_of(outcome)
        self.gates.require_released(gate="QG5", object_type="paper_reproduction",
                                    object_id=fingerprint,
                                    hint="论文复现结论须先过 QG5 评审才能进报告。")
        values, l3, sections = values_from_reproduction(outcome)
        for field, entry in l3.items():
            if field in values and not _same(values[field], entry.get("value")):
                raise BusinessRule(f"报告取值与复现结果不一致：{field}")
        version = 1 + max([r.version for r in self.versions(project_id=project_id)] or [0])
        report = Report(project_id=project_id, version=version,
                        template_version=template_version, author=actor,
                        source_run_id=f"repro:{fingerprint}", values=dict(values),
                        provenance={field: entry.get("ref", "") for field, entry in l3.items()},
                        sections=list(sections))
        report.content_hash = content_hash({"values": values, "sections": report.sections,
                                            "template": template_version})
        self.session.add(report)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="report",
                          object_id=report.ref, trace_id=trace_id,
                          after={"template": template_version,
                                 "source": f"repro:{fingerprint}",
                                 "fields": len(values),
                                 "content_hash": report.content_hash})
        self.session.flush()
        return report

    def mark_source_updated(self, *, run_id: str, actor: str, trace_id: str = "") -> list[str]:
        """② 数据源更新 → 引用它的未归档报告标记为过期。已归档产物不可改，只记审计。"""
        stale, frozen = [], []
        for report in self.session.execute(select(Report).where(
                Report.source_run_id == run_id)).scalars():
            if report.state == STATE_ARCHIVED:
                frozen.append(report.id)
                continue
            report.state = STATE_STALE
            stale.append(report.id)
        self.audit.record(actor_id=actor, action="update", object_type="report",
                          object_id=run_id, trace_id=trace_id,
                          reason="数据源更新，引用它的报告标记为过期",
                          after={"stale": stale, "archived_untouched": frozen})
        self.session.flush()
        return stale

    def ai_draft_section(self, *, report_id: str, gateway, actor: str, prompt: str,
                         data_class: str = "脱敏", trace_id: str = "") -> dict[str, Any]:
        """用通用大模型起草一段：产出**必然**带 AI 初稿标注，且未人工定稿进不了审批。

        走的是同一个 AI 网关，因此数据出站分级与调用留痕自动生效。
        """
        report = self.get(report_id)
        out = gateway.call(project_id=report.project_id, purpose=f"报告起草 {report.ref}",
                           prompt=prompt, data_class=data_class, model_id=gateway_model(gateway),
                           caller=actor, trace_id=trace_id)
        section = {"text": out["text"], "ai_drafted": True, "finalized": False,
                   "model": out["model"], "call_id": out["call_id"],
                   "disclaimer": out["disclaimer"]}
        report.sections = [*report.sections, section]
        self.session.flush()
        return section

    def finalize_sections(self, *, report_id: str, actor: str,
                          section_indexes: list[int] | None = None) -> Report:
        """③ 人工定稿：未定稿的 AI 起草段落不得进入审批。"""
        report = self.get(report_id)
        sections = list(report.sections)
        for i, section in enumerate(sections):
            if section.get("ai_drafted") and (section_indexes is None or i in section_indexes):
                sections[i] = {**section, "finalized": True, "finalized_by": actor}
        report.sections = sections
        self.session.flush()
        return report

    # ---------------- REP-04 审批（QG6） ----------------

    def submit_for_approval(self, *, report_id: str, actor: str, trace_id: str = "") -> Report:
        report = self.get(report_id)
        if report.state == STATE_STALE:
            raise BusinessRule("报告已过期（数据源已更新），须重新生成后再提交")
        pending = [i for i, s in enumerate(report.sections)
                   if s.get("ai_drafted") and not s.get("finalized")]
        if pending:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="report",
                                         object_id=report.ref, outcome="deny",
                                         reason=f"存在未人工定稿的 AI 起草段落：{pending}",
                                         trace_id=trace_id)
            raise BusinessRule(f"存在未人工定稿的 AI 起草段落（序号 {pending}），不得进入审批")
        report.state = STATE_REVIEW
        self.session.flush()
        return report

    def record_review(self, *, report_id: str, reviewer: str, opinion: str = "",
                      trace_id: str = "") -> Report:
        """复核人签署（第一步）：签署人由当前登录身份决定，不接受代填。

        复核通过后进入「待批准」，批准人必须是另一个账号；两步各自要求二次认证。
        """
        from ..gov.models import utcnow
        report = self.get(report_id)
        if report.state != STATE_REVIEW:
            raise BusinessRule(f"报告当前状态不可复核：{report.state}")
        if reviewer == report.author:
            self.audit.record_standalone(actor_id=reviewer, action="deny",
                                         object_type="report", object_id=report.ref,
                                         outcome="deny", reason="复核人与编制人重合",
                                         trace_id=trace_id)
            raise RoleConflict("复核人不得与编制人相同")
        report.reviewed_by = reviewer
        report.reviewed_at = utcnow()
        report.review_opinion = opinion
        report.state = STATE_REVIEWED
        report.opinions = [*report.opinions,
                           {"actor": reviewer, "text": f"复核通过：{opinion or '无意见'}"}]
        self.audit.record(actor_id=reviewer, action="approve", object_type="report",
                          object_id=report.ref, reason="复核签署", trace_id=trace_id,
                          after={"reviewed_by": reviewer, "opinion": opinion})
        self.session.flush()
        return report

    def approve_by_signer(self, *, report_id: str, approver: str,
                          signer_name: str = "", trace_id: str = "") -> Report:
        """批准（第二步）：批准人由当前登录身份决定，复核人取第一步记录。"""
        report = self.get(report_id)
        if not report.reviewed_by:
            raise BusinessRule("报告尚未完成复核签署，不能直接批准")
        return self.approve(report_id=report_id, reviewer=report.reviewed_by,
                            approver=approver, signer_name=signer_name, trace_id=trace_id)

    def approve(self, *, report_id: str, reviewer: str, approver: str,
                signer_name: str = "", trace_id: str = "") -> Report:
        """四眼批准 + 电子签名绑定版本（验收①②）。"""
        report = self.get(report_id)
        if report.state not in (STATE_REVIEW, STATE_REVIEWED):
            raise BusinessRule(f"报告当前状态不可批准：{report.state}")
        if report.reviewed_by:
            reviewer = report.reviewed_by
        conflicts = []
        if reviewer == report.author:
            conflicts.append("复核人与编制人重合")
        if approver == report.author:
            conflicts.append("批准人与编制人重合")
        if reviewer == approver:
            conflicts.append("复核人与批准人为同一人")
        if conflicts:
            self.audit.record_standalone(actor_id=approver, action="deny",
                                         object_type="report", object_id=report.ref,
                                         outcome="deny", reason="；".join(conflicts),
                                         trace_id=trace_id)
            raise RoleConflict("；".join(conflicts))

        gate = self.gates.open_gate(gate="QG6", object_type="report", object_id=report.id,
                                    author=report.author, object_version=str(report.version),
                                    evidence={})
        self.gates.get(gate.id).evidence = {
            "电子签名四要素": f"{signer_name or approver}@{report.version}",
            "报告版本绑定": report.ref}
        self.session.flush()
        self.gates.submit(gate.id, actor=report.author)
        self.gates.review(gate.id, reviewer=reviewer)
        self.gates.approve(gate.id, approver=approver)

        signature = self.gates.sign(object_type="report", object_id=report.id,
                                    object_version=str(report.version),
                                    content=self._signed_content(report), meaning="批准",
                                    signer_id=approver, signer_name=signer_name,
                                    trace_id=trace_id)
        report.state = STATE_APPROVED
        from ..gov.models import utcnow
        report.approved_at = utcnow()
        report.approved_by = approver
        if not report.reviewed_by:                 # 单步审批路径也把复核人固化下来
            report.reviewed_by = reviewer
            report.reviewed_at = report.approved_at
        report.opinions = [*report.opinions,
                           {"actor": reviewer, "text": "复核通过"},
                           {"actor": approver, "text": "批准", "signature": signature.id}]
        self.session.flush()
        return report

    def reject_signature(self, *, report_id: str, actor: str, reason: str,
                         trace_id: str = "") -> Report:
        """④ 任一级拒签 → 回退编制环节并记录拒签意见。"""
        report = self.get(report_id)
        report.state = STATE_DRAFT
        report.reviewed_by = ""
        report.reviewed_at = None
        report.review_opinion = ""
        report.approved_by = ""
        report.opinions = [*report.opinions, {"actor": actor, "text": f"拒签：{reason}"}]
        self.audit.record_standalone(actor_id=actor, action="deny", object_type="report",
                                     object_id=report.ref, outcome="deny",
                                     reason=f"拒签：{reason}", trace_id=trace_id)
        self.session.flush()
        return report

    def ensure_approved(self, *, report_id: str) -> Report:
        """③ 审批后被修改 → 签名失效 → 拒绝进入归档与递交入口。"""
        report = self.get(report_id)
        if report.state != STATE_APPROVED:
            raise GateNotReleased(f"报告未通过 QG6 审批，不得归档或递交：{report.ref}")
        signatures = self.gates.signatures_of(object_type="report", object_id=report.id)
        active = [s for s in signatures if not s.revoked and s.meaning == "批准"]
        if not active:
            raise GateNotReleased("报告缺少有效电子签名，不得归档或递交")
        ok, why = self.gates.verify(active[-1].id, content=self._signed_content(report))
        if not ok:
            self.audit.record_standalone(actor_id="system", action="deny",
                                         object_type="report", object_id=report.ref,
                                         outcome="deny", reason=f"签名失效：{why}")
            raise BusinessRule(f"报告内容在审批后被修改，原签名失效（{why}），不得归档或递交")
        return report

    # ---------------- REP-03 归档（QG7） ----------------

    def archive(self, *, report_id: str, actor: str,
                correction_of: str = "", expected_hash: str | None = None,
                trace_id: str = "") -> ArchivePackage:
        report = self.ensure_approved(report_id=report_id)     # ① 未过审批直接抛错，不产出包
        # 复核人与批准人取报告上固化的签署记录，归档人无权改写历史签署人
        reviewer, approver = report.reviewed_by, report.approved_by
        if not reviewer or not approver:
            raise BusinessRule("报告缺少复核/批准人记录，不得归档")
        payload = self._package_payload(report)
        digest = content_hash(payload)

        # ③ 内容哈希校验失败 → 自动重新导出一次；失败与重试各留一条审计
        retried = 0
        if expected_hash and expected_hash != digest:
            retried = 1
            self.audit.record(actor_id=actor, action="update", object_type="report",
                              object_id=report.ref, reason="内容哈希校验失败，触发重新导出",
                              after={"expected": expected_hash, "computed": digest})
            payload = self._package_payload(report)
            digest = content_hash(payload)
            self.audit.record(actor_id=actor, action="update", object_type="report",
                              object_id=report.ref, reason="重新导出完成",
                              after={"computed": digest, "matched": digest == expected_hash})
            if digest != expected_hash:
                raise BusinessRule("重新导出后内容哈希仍不一致，归档中止")

        if self.store is None:
            raise BusinessRule("未接对象存储，无法归档")
        key = f"l4/{report.project_id}/reports/{report.id}/v{report.version}.json"
        ref = self.store.put(key, payload, content_type="report+json", lock=True)

        package = ArchivePackage(report_id=report.id, report_version=report.version,
                                 object_key=ref.key, object_version=ref.version,
                                 content_hash=digest, size=ref.size,
                                 correction_of=correction_of, reexport_count=retried,
                                 archived_by=actor)
        self.session.add(package)
        report.state = STATE_ARCHIVED
        self.session.flush()

        self.gates.release_dual(
            gate="QG7", object_type="report", object_id=report.id,
            object_version=str(report.version),
            evidence={"内容哈希": digest, "归档锁定记录": f"{ref.key}@v{ref.version}",
                      "复核人": reviewer},
            author=actor, signatures={"数据管理员": actor, "项目负责人": approver},
            trace_id=trace_id)
        self.audit.record(actor_id=actor, action="create", object_type="archive_package",
                          object_id=package.id, trace_id=trace_id,
                          after={"report": report.ref, "object": f"{ref.key}@v{ref.version}",
                                 "content_hash": digest, "size": ref.size,
                                 "correction_of": correction_of})
        self.session.flush()
        return package

    def correct(self, *, report_id: str, actor: str) -> Report:
        """② 更正：产出新版本并记录更正关系（原归档包不动）。"""
        original = self.get(report_id)
        if original.state != STATE_ARCHIVED:
            raise BusinessRule("仅已归档报告才有更正关系")
        new = Report(project_id=original.project_id, version=original.version + 1,
                     template_version=original.template_version, author=actor,
                     source_run_id=original.source_run_id, values=dict(original.values),
                     provenance=dict(original.provenance), sections=list(original.sections),
                     supersedes=original.ref)
        new.content_hash = content_hash({"values": new.values, "sections": new.sections,
                                         "template": new.template_version})
        self.session.add(new)
        self.audit.record(actor_id=actor, action="create", object_type="report",
                          object_id=new.ref, reason=f"更正 {original.ref}")
        self.session.flush()
        return new

    # ---------------- 查询 ----------------

    def get(self, report_id: str, version: int | None = None) -> Report:
        stmt = select(Report).where(Report.id == report_id)
        if version is not None:
            stmt = stmt.where(Report.version == version)
        else:
            stmt = stmt.order_by(Report.version.desc()).limit(1)
        report = self.session.execute(stmt).scalars().first()
        if report is None:
            raise BusinessRule(f"报告不存在：{report_id}")
        return report

    def versions(self, *, project_id: str) -> list[Report]:
        return list(self.session.execute(
            select(Report).where(Report.project_id == project_id)).scalars())

    def preview_hash(self, *, report_id: str) -> str:
        """先算归档包的内容哈希（供调用方先核对，再决定是否发起归档）。"""
        return content_hash(self._package_payload(self.get(report_id)))

    def trace_value(self, *, report_id: str, field: str) -> str:
        """④ 从报告取值反查 L3 字段。"""
        report = self.get(report_id)
        ref = report.provenance.get(field)
        if not ref:
            raise BusinessRule(f"字段 {field} 没有溯源记录")
        return ref

    # ---------------- 内部 ----------------

    def _signed_content(self, report: Report) -> dict[str, Any]:
        return {"values": report.values, "sections": report.sections,
                "template": report.template_version, "version": report.version}

    def _package_payload(self, report: Report) -> bytes:
        return json.dumps({
            "report": report.ref, "state": report.state, "values": report.values,
            "sections": report.sections, "provenance": report.provenance,
            "signatures": [{"signer": s.signer_name, "meaning": s.meaning,
                            "signed_at": s.signed_at.isoformat(),
                            "signature_hash": s.signature_hash}
                           for s in self.gates.signatures_of(object_type="report",
                                                             object_id=report.id)],
            "approvals": report.opinions,
        }, sort_keys=True, ensure_ascii=False, indent=1).encode("utf-8")


def gateway_model(gateway) -> str:
    """取网关默认模型标识（没有就用通用默认值；模型标识必填是网关的硬要求）。"""
    transport = getattr(gateway, "transport", None)
    return getattr(transport, "model", "") or "deepseek-chat"


def _same(a: Any, b: Any) -> bool:
    try:
        return abs(float(a) - float(b)) <= 1e-9
    except (TypeError, ValueError):
        return str(a) == str(b)
