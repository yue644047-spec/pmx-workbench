# -*- coding: utf-8 -*-
"""治理域验收测试：逐条对齐技术方案 GOV-01 / GOV-02 / GOV-06 的验收标准。

断言里保留验收条款编号（如「GOV-02 验收①」），便于评审时反查。
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from pmx.audit import AuditImmutable, AuditTrail, verify_chain
from pmx.errors import AuthDenied, MatrixNotCovered, PlatformError, RoleConflict
from pmx.gov.models import SYSTEM_ROLES


def test_八类系统角色齐备(gov):
    """设计方案 5.1.1：系统级角色共八类。"""
    from pmx.gov.service import describe_roles
    roles = describe_roles()
    assert len(roles) == 8
    assert [r["role"] for r in roles] == list(SYSTEM_ROLES)


def test_互斥角色拒绝并返回冲突角色对(gov):
    """GOV-01 验收② + PRJ-02 验收①：互斥角色同授被拒且给出冲突对清单。"""
    gov.create_user(user_id="u1", actor="admin")
    gov.grant_role(user_id="u1", role="建模科学家", actor="admin")      # 编制
    with pytest.raises(RoleConflict) as exc:
        gov.grant_role(user_id="u1", role="审阅人", actor="admin")      # 复核
    problem = exc.value.to_problem()
    assert problem["code"] == "GOV.ROLE_CONFLICT"
    assert problem["status"] == 409
    assert problem["errors"], "必须返回冲突角色对清单，而不是只说冲突"
    assert {e["field"] for e in problem["errors"]} == {"role"}


def test_复核与批准同样互斥(gov):
    """设计方案 5.2.1：同一用户不得既复核又批准。"""
    gov.create_user(user_id="u2", actor="admin")
    gov.grant_role(user_id="u2", role="审阅人", actor="admin")
    with pytest.raises(RoleConflict):
        gov.grant_role(user_id="u2", role="批准人", actor="admin")


def test_停用账号令牌刷新被拒且留审计(gov, session, audit_reader):
    """GOV-01 验收①：停用后下一次令牌刷新 401，并产生会话终止审计。"""
    gov.create_user(user_id="u3", actor="admin")
    gov.grant_role(user_id="u3", role="数据管理员", actor="admin")
    gov.disable_user(user_id="u3", actor="admin")
    session.commit()
    with pytest.raises(AuthDenied):
        gov.refresh_token(user_id="u3")
    user_actions = [e.action for e in audit_reader(object_type="user", object_id="u3")]
    assert "session_terminate" in user_actions
    session_actions = [e.action for e in audit_reader(object_type="session", object_id="u3")]
    assert "deny" in session_actions


def test_白名单未覆盖即拒绝并留审计(gov, session, audit_reader):
    """GOV-02 验收①：矩阵未覆盖的能力求值为拒绝，且审计出现拒绝事件。"""
    gov.create_user(user_id="viewer", actor="admin")
    gov.grant_role(user_id="viewer", role="只读访客", actor="admin")
    version = gov.draft_matrix(author="admin", entries=[("系统管理员", "gov.user.create", "allow")])
    gov.review_matrix(version=version.version, reviewer="reviewer")
    gov.publish_matrix(version=version.version, actor="reviewer")
    session.commit()
    with pytest.raises(MatrixNotCovered) as exc:
        gov.check(user_id="viewer", capability="prj.project.create")
    assert exc.value.to_problem()["code"] == "GOV.MATRIX_NOT_COVERED"
    assert exc.value.to_problem()["status"] == 403
    denies = [e for e in audit_reader(action="deny")]
    assert any("权限矩阵未覆盖" in e.reason for e in denies)


def test_矩阵变更须经四眼复核才生效(gov):
    """GOV-02 验收③：未复核的矩阵变更不生效（起草人不得自己复核）。"""
    version = gov.draft_matrix(author="author", entries=[("系统管理员", "gov.audit.read", "allow")])
    with pytest.raises(PlatformError):
        gov.publish_matrix(version=version.version, actor="author")   # 未复核
    with pytest.raises(RoleConflict):
        gov.review_matrix(version=version.version, reviewer="author")  # 自己复核自己
    gov.review_matrix(version=version.version, reviewer="other")
    gov.publish_matrix(version=version.version, actor="other")
    assert gov.active_matrix().version == version.version


def test_审计只追加不可改不可删(session):
    """GOV-06 验收③：审计库只读，直接 UPDATE/DELETE 被拒绝。"""
    trail = AuditTrail(session)
    ev = trail.record(actor_id="admin", action="create", object_type="project",
                      object_id="p1", after={"code": "P001"})
    session.commit()
    ev.reason = "试图篡改"
    with pytest.raises(AuditImmutable):
        session.flush()
    session.rollback()
    with pytest.raises(AuditImmutable):
        session.delete(ev)
        session.flush()
    session.rollback()


def test_哈希链完整性与篡改检出(session, engine):
    """GOV-06 验收①：哈希链可校验；绕过 ORM 直接改库会被检出断链。"""
    trail = AuditTrail(session)
    for i in range(3):
        trail.record(actor_id="admin", action="create", object_type="project",
                     object_id=f"p{i}", after={"i": i})
    session.commit()
    ok, broken = verify_chain(session)
    assert ok and broken is None

    # 模拟越权直改数据库（绕过 ORM 只读保护）
    with engine.begin() as conn:
        conn.execute(text("UPDATE gov_audit_event SET reason='tampered' WHERE seq=2"))
    session.expire_all()
    ok, broken = verify_chain(session)
    assert not ok and broken == 2


def test_审计写入失败则业务动作不静默成功(engine, monkeypatch):
    """GOV-06 验收②：先记账后放行——审计写不进去，业务整体回滚。"""
    from pmx.db import session_scope
    from pmx.prj.service import ProjectService

    def broken(self, **kwargs):
        raise RuntimeError("审计库不可写")

    monkeypatch.setattr(AuditTrail, "record", broken)
    with pytest.raises(RuntimeError):
        with session_scope(engine) as s:
            ProjectService(s).create_project(
                {"code": "P-BOOM", "name": "回滚验证", "indication": "x", "region": "NMPA",
                 "data_class": "受控", "owner_id": "u1", "compliance_owner_id": "u2"},
                actor="u1")
    monkeypatch.undo()
    with session_scope(engine) as s:
        from sqlalchemy import select

        from pmx.prj.models import Project
        assert s.execute(select(Project).where(Project.code == "P-BOOM")).scalar_one_or_none() is None
