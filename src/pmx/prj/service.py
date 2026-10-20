# -*- coding: utf-8 -*-
"""项目域服务（PRJ-01 / PRJ-02 / PRJ-03）。

按功能卡的验收标准逐条实现：
  PRJ-01 ① 必填项或责任人缺失 → 400 + 缺项清单，项目不生成；
         ② 未过 QG0 的项目下创建数据集/模型 → 403 + 审计拒绝事件；
         ③ 编号重复 → 拒绝且原记录不受影响；
         ④ 编制人与审批人同一人 → 角色互斥拦截并记审计。
  PRJ-02 ① 互斥角色同授 → 拒绝并返回冲突角色对；② 停用/离职回收；③ 授权与回收进审计。
  PRJ-03 状态流转按 STATE_TRANSITIONS，归档后只读。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from ..audit import AuditTrail
from ..errors import AuthDenied, PlatformError, ProjectCodeDuplicated, ProjectFieldMissing
from ..gov.service import GovernanceService
from .models import (PROJECT_STATES, QG0_APPROVED, QG0_PENDING, QG0_REJECTED, STATE_ACTIVE,
                     STATE_ARCHIVED, STATE_TRANSITIONS, Project, utcnow)

# 立项材料必填项（PRJ-01 输入）
REQUIRED_FIELDS = ("code", "name", "indication", "region", "data_class",
                   "owner_id", "compliance_owner_id")


class ProjectService:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)
        self.gov = GovernanceService(session)

    # ---------------- PRJ-01 ----------------

    def create_project(self, payload: dict[str, Any], *, actor: str,
                       trace_id: str = "") -> Project:
        missing = [f for f in REQUIRED_FIELDS if payload.get(f) in (None, "", [], {})]
        if missing:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="project",
                              object_id=payload.get("code", ""), outcome="deny",
                              reason=f"立项材料缺项：{'、'.join(missing)}", trace_id=trace_id)
            self.session.flush()
            raise ProjectFieldMissing(
                f"立项材料缺项：{'、'.join(missing)}",
                errors=[{"field": f, "message": "必填项缺失"} for f in missing])
        code = str(payload["code"])
        if self.session.execute(select(Project).where(Project.code == code)
                                ).scalar_one_or_none() is not None:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="project",
                              object_id=code, outcome="deny", reason="项目编号重复",
                              trace_id=trace_id)
            self.session.flush()
            raise ProjectCodeDuplicated(f"项目编号已存在：{code}")
        project = Project(
            code=code, name=str(payload["name"]), indication=str(payload["indication"]),
            region=str(payload["region"]), data_class=str(payload["data_class"]),
            owner_id=str(payload["owner_id"]), compliance_owner_id=str(payload["compliance_owner_id"]),
            created_by=actor,
        )
        self.session.add(project)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="project",
                          object_id=project.id, trace_id=trace_id,
                          after={"code": code, "name": project.name, "qg0_state": QG0_PENDING,
                                 "state": project.state, "data_class": project.data_class})
        self.session.flush()
        return project

    def approve_qg0(self, *, project_id: str, approver: str, comment: str = "",
                    trace_id: str = "") -> Project:
        """QG0 放行。编制人与审批人不得为同一人（PRJ-01 验收④）。"""
        project = self.get(project_id)
        if project.qg0_state == QG0_APPROVED:
            raise PlatformError("QG0 已放行，无需重复审批")
        if approver == project.created_by:
            self.audit.record_standalone(actor_id=approver, action="deny", object_type="project",
                              object_id=project_id, outcome="deny",
                              reason="编制人与审批人为同一人，角色互斥拦截", trace_id=trace_id)
            self.session.flush()
            from ..errors import RoleConflict
            raise RoleConflict("编制人与审批人不得为同一人",
                               errors=[{"field": "approver", "message": "与编制人相同"}])
        before = {"qg0_state": project.qg0_state, "state": project.state}
        project.qg0_state = QG0_APPROVED
        project.approved_by = approver
        project.approved_at = utcnow()
        project.approval_comment = comment
        if project.state == "草稿":
            project.state = STATE_ACTIVE
        self.audit.record(actor_id=approver, action="approve", object_type="project",
                          object_id=project_id, before=before, trace_id=trace_id,
                          after={"qg0_state": project.qg0_state, "state": project.state,
                                 "comment": comment})
        self.session.flush()
        return project

    def reject_qg0(self, *, project_id: str, approver: str, comment: str = "") -> Project:
        project = self.get(project_id)
        before = {"qg0_state": project.qg0_state}
        project.qg0_state = QG0_REJECTED
        project.approval_comment = comment
        self.audit.record(actor_id=approver, action="approve", object_type="project",
                          object_id=project_id, before=before,
                          after={"qg0_state": QG0_REJECTED, "comment": comment})
        self.session.flush()
        return project

    def assert_can_create_controlled_entity(self, *, project_id: str, actor: str,
                                            kind: str, trace_id: str = "") -> Project:
        """受控实体准入闸门：未过 QG0 的项目下创建数据集/模型一律 403（PRJ-01 验收②）。

        项目不存在时**同样返回 403 且响应体一致**（API-01 验收①：不能靠状态码差异
        探测资源存在性）；真实原因只写进审计追踪。
        """
        project = self.session.get(Project, project_id)
        if project is None:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type=kind,
                              object_id=project_id, outcome="deny",
                              reason=f"项目不存在（对外统一按无权处理），拒绝创建{kind}",
                              trace_id=trace_id)
            self.session.flush()
            raise AuthDenied("无权访问")
        if project.read_only:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type=kind,
                              object_id=project_id, outcome="deny",
                              reason="项目已归档，只读", trace_id=trace_id)
            self.session.flush()
            raise AuthDenied("无权访问")
        if not project.qg0_passed:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type=kind,
                              object_id=project_id, outcome="deny",
                              reason=f"项目未过 QG0（当前 {project.qg0_state}），拒绝创建{kind}",
                              trace_id=trace_id)
            self.session.flush()
            raise AuthDenied("无权访问")
        return project

    # ---------------- PRJ-02 ----------------

    def add_member(self, *, project_id: str, user_id: str, role: str, actor: str) -> dict[str, str]:
        """项目内成员授权：角色合法性、互斥与审计统一走治理服务，避免两套规则。"""
        project = self.get(project_id)
        if project.read_only:
            raise PlatformError("项目已归档，只读：不能再添加成员（解冻须走变更控制）")
        link = self.gov.grant_role(user_id=user_id, role=role, actor=actor, scope="project",
                                   project_id=project_id)
        return {"project_id": project_id, "user_id": link.user_id, "role": link.role}

    def revoke_member(self, *, project_id: str, user_id: str, role: str, actor: str) -> None:
        project = self.get(project_id)
        if project.read_only:
            raise PlatformError("项目已归档，只读：不能再撤销成员（解冻须走变更控制）")
        self.gov.revoke_role(user_id=user_id, role=role, actor=actor, project_id=project_id)

    def members(self, project_id: str) -> list[dict[str, str]]:
        """项目成员 = 治理域里该项目范围内的生效角色绑定（停用/离职后自动消失）。"""
        return [{"user_id": link.user_id, "role": link.role, "granted_by": link.granted_by}
                for link in self.gov.project_roles(project_id)]

    # ---------------- PRJ-03 ----------------

    def transition(self, *, project_id: str, target: str, actor: str,
                   reason: str = "") -> Project:
        project = self.get(project_id)
        if target not in PROJECT_STATES:
            raise PlatformError(f"未知项目状态：{target}")
        if target not in STATE_TRANSITIONS.get(project.state, ()):
            raise PlatformError(f"不允许的状态流转：{project.state} → {target}（解冻须走变更控制）")
        # 归档后整项目只读，且不能直接解冻——按错一下就没有回头路，所以必须写原因
        if target == STATE_ARCHIVED and not reason.strip():
            raise PlatformError("归档必须填写原因（归档后只读，解冻须走变更控制）")
        before = {"state": project.state}
        project.state = target
        if target == STATE_ARCHIVED:
            project.archived_at = utcnow()
        self.audit.record(actor_id=actor, action="update", object_type="project",
                          object_id=project_id, reason=reason, before=before,
                          after={"state": target})
        self.session.flush()
        return project

    # ---------------- 查询 ----------------

    def get(self, project_id: str) -> Project:
        project = self.session.get(Project, project_id)
        if project is None:
            raise PlatformError(f"项目不存在：{project_id}")
        return project

    def list_projects(self) -> list[Project]:
        return list(self.session.execute(select(Project).order_by(Project.created_at)).scalars())
