# -*- coding: utf-8 -*-
"""项目域验收测试：逐条对齐技术方案 PRJ-01 / PRJ-02 / PRJ-03 的验收标准。"""

from __future__ import annotations

import pytest

from pmx.errors import (AuthDenied, PlatformError, ProjectCodeDuplicated, ProjectFieldMissing,
                        RoleConflict)


def payload(**over) -> dict:
    base = {"code": "P001", "name": "某创新药 I 期", "indication": "实体瘤", "region": "NMPA",
            "data_class": "受控", "owner_id": "u-owner", "compliance_owner_id": "u-qa"}
    base.update(over)
    return base


def test_缺项返回缺项清单且项目未生成(prj, session, audit_reader):
    """PRJ-01 验收①：必填项缺失 → 400 + 缺项清单，项目记录未生成。"""
    with pytest.raises(ProjectFieldMissing) as exc:
        prj.create_project(payload(indication="", compliance_owner_id=""), actor="u1")
    problem = exc.value.to_problem()
    assert problem["status"] == 400
    assert {e["field"] for e in problem["errors"]} == {"indication", "compliance_owner_id"}
    assert prj.list_projects() == []
    assert any(e.action == "deny" for e in audit_reader(object_type="project"))


def test_编号重复被拒且原记录不受影响(prj):
    """PRJ-01 验收③：编号重复 → 拒绝，原记录不变。"""
    first = prj.create_project(payload(), actor="u1")
    before = (first.name, first.qg0_state, first.state)
    with pytest.raises(ProjectCodeDuplicated) as exc:
        prj.create_project(payload(name="另一个项目"), actor="u1")
    assert exc.value.to_problem()["status"] == 409
    again = prj.get(first.id)
    assert (again.name, again.qg0_state, again.state) == before
    assert len(prj.list_projects()) == 1


def test_编制人与审批人同一人时互斥拦截(prj, session, audit_reader):
    """PRJ-01 验收④：编制人=审批人 → 角色互斥拦截 + 审计。"""
    project = prj.create_project(payload(), actor="u-same")
    session.commit()   # 放开写事务，拒绝事件才能独立落库（DEV SQLite 单写者）
    with pytest.raises(RoleConflict) as exc:
        prj.approve_qg0(project_id=project.id, approver="u-same")
    assert exc.value.to_problem()["code"] == "GOV.ROLE_CONFLICT"
    assert prj.get(project.id).qg0_state == "待审批"
    assert any("编制人与审批人为同一人" in e.reason
               for e in audit_reader(object_type="project", object_id=project.id))


def test_未过QG0的项目下不得创建受控实体(prj, session, audit_reader):
    """PRJ-01 验收②：未过 QG0 的项目下创建数据集 → 403 + 审计拒绝事件。"""
    project = prj.create_project(payload(), actor="u1")
    session.commit()
    with pytest.raises(AuthDenied) as exc:
        prj.assert_can_create_controlled_entity(project_id=project.id, actor="u2", kind="数据集")
    assert exc.value.to_problem()["status"] == 403
    assert any(e.action == "deny" and e.object_type == "数据集"
               for e in audit_reader(object_type="数据集"))
    # 放行后同一动作通过
    prj.approve_qg0(project_id=project.id, approver="u-approver", comment="材料齐备")
    prj.assert_can_create_controlled_entity(project_id=project.id, actor="u2", kind="数据集")


def test_不存在的项目与未放行项目的对外响应一致(prj):
    """API-01 验收①：对象级拒绝不能靠状态码/文案差异探测资源存在性。"""
    project = prj.create_project(payload(), actor="u1")
    with pytest.raises(AuthDenied) as e1:
        prj.assert_can_create_controlled_entity(project_id=project.id, actor="u2", kind="数据集")
    with pytest.raises(AuthDenied) as e2:
        prj.assert_can_create_controlled_entity(project_id="prj-does-not-exist", actor="u2",
                                                kind="数据集")
    assert e1.value.to_problem()["status"] == e2.value.to_problem()["status"] == 403
    assert e1.value.to_problem()["detail"] == e2.value.to_problem()["detail"] == "无权访问"


def test_项目成员授权走同一套互斥规则(prj, gov):
    """PRJ-02 验收①：项目内授权同样受角色互斥约束。"""
    project = prj.create_project(payload(), actor="u1")
    gov.create_user(user_id="m1", actor="admin")
    prj.add_member(project_id=project.id, user_id="m1", role="数据管理员", actor="u1")
    with pytest.raises(RoleConflict):
        prj.add_member(project_id=project.id, user_id="m1", role="审阅人", actor="u1")
    assert [m["role"] for m in prj.members(project.id)] == ["数据管理员"]


def test_停用成员后角色在一个刷新周期内回收(prj, gov):
    """PRJ-02 验收②：成员停用后其在项目内的角色绑定被回收。"""
    project = prj.create_project(payload(), actor="u1")
    gov.create_user(user_id="m2", actor="admin")
    prj.add_member(project_id=project.id, user_id="m2", role="建模科学家", actor="u1")
    gov.disable_user(user_id="m2", actor="admin")
    with pytest.raises(AuthDenied):
        gov.refresh_token(user_id="m2")
    assert prj.members(project.id) == []
    assert "建模科学家" not in gov.effective_roles("m2", project.id)


def test_归档后只读且解冻需走变更控制(prj):
    """PRJ-03：状态机按 草稿→进行中→锁定→归档 流转，归档后不可新增受控实体。"""
    project = prj.create_project(payload(), actor="u1")
    prj.approve_qg0(project_id=project.id, approver="u-approver")
    prj.transition(project_id=project.id, target="锁定", actor="u1")
    with pytest.raises(PlatformError):
        prj.transition(project_id=project.id, target="进行中", actor="u1")   # 不允许回退
    prj.transition(project_id=project.id, target="归档", actor="u1", reason="项目结题")
    with pytest.raises(AuthDenied):
        prj.assert_can_create_controlled_entity(project_id=project.id, actor="u1", kind="模型")
