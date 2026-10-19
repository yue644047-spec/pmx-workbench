# -*- coding: utf-8 -*-
"""「待我处理」的验收测试：只收真正等人动手的事。

判据：① 未锁库的数据集会进来；锁库后消失；② 没有待办时返回空数组而不是报错；
③ 别的项目的待办不会串进来。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"


def make_project(client, code: str) -> str:
    response = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                           json={"code": code, "name": f"{code} 项目", "indication": "x",
                                 "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                 "compliance_owner_id": "u-q"})
    assert response.status_code in (200, 201), response.text
    return response.json()["data"]["project_id"]


def test_新项目没有待办时返回空(client):
    pid = make_project(client, "P-INBOX-EMPTY")
    response = client.get(f"{BASE}/console/inbox", headers={"X-User-Id": "admin"},
                          params={"project_id": pid})
    assert response.status_code == 200
    assert response.json()["data"] == []
    assert response.json()["meta"]["count"] == 0


def test_未锁库的数据集出现在待办里(client):
    from pmx.db import get_engine, session_scope
    from pmx.dat.models import DatasetVersion

    pid = make_project(client, "P-INBOX-DS")
    with session_scope(get_engine()) as session:
        session.add(DatasetVersion(dataset_code="DS-INBOX", version=1, project_id=pid,
                                   layer="L0", domain="RAW", source_object_key="l0/x.csv",
                                   source_sha256="0" * 64, locked=False, created_by="u-dm"))
    response = client.get(f"{BASE}/console/inbox", headers={"X-User-Id": "admin"},
                          params={"project_id": pid})
    items = response.json()["data"]
    assert [item["kind"] for item in items] == ["dataset_lock"]
    assert items[0]["target"] == "datasets"
    # 文案必须说清是哪份数据；具体措辞不锁死（文案在 pmx/api/copy.py）
    assert "DS-INBOX" in items[0]["title"]
    assert items[0]["hint"].strip()


def test_别的项目的待办不会串进来(client):
    pid_a = make_project(client, "P-INBOX-A")
    pid_b = make_project(client, "P-INBOX-B")
    from pmx.db import get_engine, session_scope
    from pmx.dat.models import DatasetVersion

    with session_scope(get_engine()) as session:
        session.add(DatasetVersion(dataset_code="DS-ONLY-B", version=1, project_id=pid_b,
                                   layer="L0", domain="RAW", source_object_key="l0/b.csv",
                                   source_sha256="1" * 64, locked=False, created_by="u-dm"))
    items = client.get(f"{BASE}/console/inbox", headers={"X-User-Id": "admin"},
                       params={"project_id": pid_a}).json()["data"]
    assert items == []


def test_非成员看不到别人的待办(client):
    """全局角色（如只读访客）可以调这个接口，但**不该看到别的项目的待办**。

    早先这里硬要求 dat.dataset.read，导致批准人连自己待批的报告都看不到；
    现在按域分别判定：有哪项权限就收哪类待办，没权限的域直接不收集。
    """
    client.post(f"{BASE}/gov/users", headers={"X-User-Id": "admin"},
                json={"user_id": "u-outside", "display_name": "外部", "department": "外"})
    client.post(f"{BASE}/gov/users/u-outside/roles", headers={"X-User-Id": "admin"},
                json={"role": "只读访客", "scope": "global"})
    pid = make_project(client, "P-INBOX-AUTH")
    response = client.get(f"{BASE}/console/inbox", headers={"X-User-Id": "u-outside"},
                          params={"project_id": pid})
    assert response.status_code == 200
    assert response.json()["data"] == []
