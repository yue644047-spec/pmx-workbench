# -*- coding: utf-8 -*-
"""REP-01 报告模板管理与版本。

三条硬规则：
  * **版本只增不改**：改结构只能另存新版本，历史报告仍指向它当时用的那一版；
  * **四眼**：起草人不得复核自己的模板；
  * **同时只有一个生效版本**：发布新版本会把同 code 的旧生效版本标为「已替代」。

这里不引入模板引擎：模板只描述章节骨架（标题 + 提示），
正文仍由报告生成过程写入，避免模板变成可以塞任意代码的东西。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from ..audit import AuditTrail
from ..errors import BusinessRule, PlatformError, RoleConflict
from .models import TPL_DRAFT, TPL_EFFECTIVE, TPL_RETIRED, TPL_REVIEWED, ReportTemplate


class TemplateService:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)

    # ---------------- 查询 ----------------

    def list(self, *, project_id: str) -> list[ReportTemplate]:
        return list(self.session.execute(
            select(ReportTemplate).where(ReportTemplate.project_id == project_id)
            .order_by(ReportTemplate.code, ReportTemplate.version.desc())).scalars())

    def get(self, template_id: str) -> ReportTemplate:
        template = self.session.get(ReportTemplate, template_id)
        if template is None:
            raise PlatformError(f"报告模板不存在：{template_id}")
        return template

    def effective(self, *, project_id: str, code: str) -> ReportTemplate | None:
        return self.session.execute(
            select(ReportTemplate).where(ReportTemplate.project_id == project_id,
                                         ReportTemplate.code == code,
                                         ReportTemplate.state == TPL_EFFECTIVE)
            .order_by(ReportTemplate.version.desc()).limit(1)).scalar_one_or_none()

    # ---------------- 起草 / 复核 / 生效 ----------------

    def draft(self, *, project_id: str, code: str, name: str,
              sections: list[dict[str, Any]] | None, actor: str,
              trace_id: str = "") -> ReportTemplate:
        code = (code or "").strip()
        name = (name or "").strip()
        if not project_id or not code or not name:
            raise BusinessRule("模板的项目、编码与名称都必填")
        cleaned: list[dict[str, str]] = []
        for index, item in enumerate(sections or []):
            title = str((item or {}).get("title", "")).strip()
            if not title:
                raise BusinessRule(f"第 {index + 1} 个章节缺少标题")
            cleaned.append({"title": title, "hint": str((item or {}).get("hint", "")).strip()})
        if not cleaned:
            raise BusinessRule("模板至少需要一个章节")

        version = 1 + max([row.version for row in self.list(project_id=project_id)
                           if row.code == code] or [0])
        template = ReportTemplate(project_id=project_id, code=code, name=name,
                                  version=version, sections=cleaned, author=actor)
        self.session.add(template)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="report_template",
                          object_id=template.ref, trace_id=trace_id,
                          after={"code": code, "version": version, "name": name,
                                 "sections": len(cleaned)})
        self.session.flush()
        return template

    def review(self, *, template_id: str, reviewer: str, trace_id: str = "") -> ReportTemplate:
        template = self.get(template_id)
        if template.state != TPL_DRAFT:
            raise BusinessRule(f"只有草稿模板可复核，当前状态：{template.state}")
        if reviewer == template.author:
            self.audit.record_standalone(actor_id=reviewer, action="deny",
                                         object_type="report_template",
                                         object_id=template.ref, outcome="deny",
                                         reason="起草人不得复核自己的模板",
                                         trace_id=trace_id)
            self.session.flush()
            raise RoleConflict("起草人不得复核自己起草的报告模板")
        template.state = TPL_REVIEWED
        template.reviewer = reviewer
        self.audit.record(actor_id=reviewer, action="approve", object_type="report_template",
                          object_id=template.ref, reason="复核报告模板", trace_id=trace_id)
        self.session.flush()
        return template

    def publish(self, *, template_id: str, actor: str, trace_id: str = "") -> ReportTemplate:
        template = self.get(template_id)
        if template.state != TPL_REVIEWED:
            raise BusinessRule(f"模板未经复核，不可生效（当前：{template.state}）")
        for previous in self.session.execute(
                select(ReportTemplate).where(
                    ReportTemplate.project_id == template.project_id,
                    ReportTemplate.code == template.code,
                    ReportTemplate.state == TPL_EFFECTIVE)).scalars():
            previous.state = TPL_RETIRED
        template.state = TPL_EFFECTIVE
        from ..gov.models import utcnow
        template.published_at = utcnow()
        self.audit.record(actor_id=actor, action="permission_change",
                          object_type="report_template", object_id=template.ref,
                          reason="报告模板生效", trace_id=trace_id,
                          after={"code": template.code, "version": template.version})
        self.session.flush()
        return template
