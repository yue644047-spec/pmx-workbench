# -*- coding: utf-8 -*-
"""项目成员 / 配额 / 归档（P1-FE-03）的接口与规则验收。

守四条：
  ① 读与写分开：审阅人看得到成员与状态，但改不了；
  ② 归档必须写原因，归档后整个项目只读（再加成员会被拒）；
  ③ 撤销成员与授予同权限，且都进审计；
  ④ 老库的权限矩阵能增量补上新能力位，已有条目一条不动。
"""

from __future__ import annotations

from sqlalchemy import select

from pmx.api.app import API_VERSION
from pmx.bootstrap import seed
from pmx.gov.models import PermissionEntry
from pmx.gov.service import GovernanceService

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}


def _project(client, code: str = "P-ADMIN") -> str:
    response = client.post(f"{BASE}/prj/projects", headers=ADMIN, json={
        "code": code, "name": "项目治理验证", "indication": "实体瘤", "region": "NMPA",
        "data_class": "受控", "owner_id": "u-owner", "compliance_owner_id": "u-qa"})
    assert response.status_code == 201, response.text
    return response.json()["data"]["project_id"]


def _user(client, user_id: str) -> None:
    response = client.post(f"{BASE}/gov/users", headers=ADMIN,
                           json={"user_id": user_id, "display_name": user_id,
                                 "department": "临床药理"})
    assert response.status_code == 201, response.text


def _admin(client, project_id: str, user_id: str = "admin") -> dict:
    response = client.get(f"{BASE}/prj/projects/{project_id}/admin",
                          headers={"X-User-Id": user_id})
    assert response.status_code == 200, response.text
    return response.json()


def test_项目详情给出成员配额与可流转状态(client):
    project_id = _project(client, "P-ADMIN-1")
    body = _admin(client, project_id)
    data = body["data"]
    assert data["code"] == "P-ADMIN-1"
    assert data["state"] == "草稿"
    assert data["allowed_transitions"] == ["进行中"]
    assert data["quota"] == 3                      # 未配置时取保守默认
    assert data["can_manage"] is True
    assert data["members"] == []
    # 候选成员只列在岗账号，且带姓名，界面不该让人手打账号
    candidates = {item["user_id"] for item in body["meta"]["candidates"]}
    assert {"admin", "compliance.officer"} <= candidates
    assert "系统管理员" in body["meta"]["system_roles"]


def test_加成员与撤销成员都进审计(client, audit_reader):
    project_id = _project(client, "P-ADMIN-2")
    _user(client, "u-dm")

    response = client.post(f"{BASE}/prj/projects/{project_id}/members", headers=ADMIN,
                           json={"user_id": "u-dm", "role": "数据管理员"})
    assert response.status_code == 201, response.text
    members = _admin(client, project_id)["data"]["members"]
    assert [(item["user_id"], item["role"]) for item in members] == [("u-dm", "数据管理员")]
    assert members[0]["display_name"] == "u-dm"

    response = client.delete(f"{BASE}/prj/projects/{project_id}/members", headers=ADMIN,
                             params={"user_id": "u-dm", "role": "数据管理员"})
    assert response.status_code == 200, response.text
    assert _admin(client, project_id)["data"]["members"] == []

    events = audit_reader(object_type="user_role")
    reasons = [event.reason for event in events]
    assert "授予角色" in reasons and "回收角色" in reasons


def test_审阅人能看成员但不能改(client):
    project_id = _project(client, "P-ADMIN-3")
    body = _admin(client, project_id, user_id="compliance.officer")
    assert body["data"]["can_manage"] is False

    response = client.post(f"{BASE}/prj/projects/{project_id}/members",
                           headers={"X-User-Id": "compliance.officer"},
                           json={"user_id": "compliance.officer", "role": "数据管理员"})
    assert response.status_code == 403, response.text


def test_归档必须写原因且归档后只读(client):
    project_id = _project(client, "P-ADMIN-4")
    for target in ("进行中", "锁定"):
        response = client.post(f"{BASE}/prj/projects/{project_id}/transition",
                               headers=ADMIN, json={"target": target})
        assert response.status_code == 200, response.text

    response = client.post(f"{BASE}/prj/projects/{project_id}/transition",
                           headers=ADMIN, json={"target": "归档"})
    assert response.status_code == 409
    assert "原因" in response.json()["detail"]

    response = client.post(f"{BASE}/prj/projects/{project_id}/transition",
                           headers=ADMIN, json={"target": "归档", "reason": "项目结题"})
    assert response.status_code == 200, response.text
    data = _admin(client, project_id)["data"]
    assert data["state"] == "归档" and data["read_only"] is True
    assert data["allowed_transitions"] == []

    # 归档后不能再改成员：只读是物理约束，不是界面把按钮藏起来
    _user(client, "u-late")
    response = client.post(f"{BASE}/prj/projects/{project_id}/members", headers=ADMIN,
                           json={"user_id": "u-late", "role": "数据管理员"})
    assert response.status_code == 409
    assert "只读" in response.json()["detail"]


def test_非法状态流转被拒(client):
    project_id = _project(client, "P-ADMIN-5")
    response = client.post(f"{BASE}/prj/projects/{project_id}/transition",
                           headers=ADMIN, json={"target": "归档", "reason": "跳过锁定"})
    assert response.status_code == 409
    assert "不允许的状态流转" in response.json()["detail"]


def test_配额修改反映在项目详情(client):
    project_id = _project(client, "P-ADMIN-6")
    response = client.post(f"{BASE}/run/projects/{project_id}/quota", headers=ADMIN,
                           json={"max_running": 7})
    assert response.status_code == 200, response.text
    assert _admin(client, project_id)["data"]["quota"] == 7


def test_基线矩阵升级补齐新能力位且保留已有条目(session):
    seed(session)
    session.commit()
    gov = GovernanceService(session)
    active = gov.active_matrix()
    assert active is not None

    rows = list(session.execute(
        select(PermissionEntry).where(PermissionEntry.version == active.version)).scalars())
    # 模拟一个"加新能力位之前"的库：项目域条目不存在，另有一条机构自定义条目
    old = [(row.role, row.capability, row.effect) for row in rows
           if not row.capability.startswith("prj.project.")]
    old.append(("只读访客", "org.custom.read", "allow"))
    version = gov.draft_matrix(author="admin", entries=old)
    gov.review_matrix(version=version.version, reviewer="compliance.officer")
    gov.publish_matrix(version=version.version, actor="compliance.officer")
    session.commit()

    result = seed(session)
    assert result.get("matrix_upgraded_to"), "缺少基线能力位时应当自动升级矩阵"
    upgraded = {(row.role, row.capability) for row in session.execute(
        select(PermissionEntry).where(
            PermissionEntry.version == result["matrix_upgraded_to"])).scalars()}
    assert ("系统管理员", "prj.project.read") in upgraded
    assert ("项目负责人", "prj.project.manage") in upgraded
    assert ("只读访客", "org.custom.read") in upgraded, "升级不得冲掉机构自定义条目"
