# -*- coding: utf-8 -*-
"""「现在该做什么」的验收测试。

判据：只给能立刻做的动作、按必要顺序、做完就消失；
空项目要给出「先导入数据」这一步，而不是一句欢迎语。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"


def make_project(client, code: str) -> str:
    response = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                           json={"code": code, "name": f"{code} 项目", "indication": "x",
                                 "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                 "compliance_owner_id": "u-q"})
    return response.json()["data"]["project_id"]


def steps(client, pid: str) -> list[dict]:
    return client.get(f"{BASE}/console/next-steps", headers={"X-User-Id": "admin"},
                      params={"project_id": pid}).json()["data"]


def test_空项目第一步是导入数据(client):
    pid = make_project(client, "P-NEXT-EMPTY")
    data = steps(client, pid)
    assert data[0]["action"].startswith("导入")
    assert data[0]["target"] == "intake"


def test_有未锁数据时提示锁库(client):
    pid = make_project(client, "P-NEXT-LOCK")
    from pmx.db import get_engine, session_scope
    from pmx.dat.models import DatasetVersion

    with session_scope(get_engine()) as session:
        session.add(DatasetVersion(dataset_code="DS-N", version=1, project_id=pid,
                                   layer="L0", domain="RAW", source_object_key="l0/n.csv",
                                   source_sha256="0" * 64, locked=False, created_by="u-dm"))
    actions = [item["action"] for item in steps(client, pid)]
    assert any("锁定" in action for action in actions)


def test_锁库后锁库提示消失(client):
    pid = make_project(client, "P-NEXT-LOCKED")
    from pmx.db import get_engine, session_scope
    from pmx.dat.models import DatasetVersion

    with session_scope(get_engine()) as session:
        session.add(DatasetVersion(dataset_code="DS-L", version=1, project_id=pid,
                                   layer="L0", domain="RAW", source_object_key="l0/l.csv",
                                   source_sha256="1" * 64, locked=True, created_by="u-dm"))
    actions = [item["action"] for item in steps(client, pid)]
    assert not any("锁定" in action for action in actions)
    assert any("第一次分析" in action for action in actions)   # 还没跑过分析


def test_有运行无报告时提示生成报告(client):
    pid = make_project(client, "P-NEXT-REPORT")
    from pmx.db import get_engine, session_scope
    from pmx.dat.models import DatasetVersion
    from pmx.run.models import RunTask

    with session_scope(get_engine()) as session:
        session.add(DatasetVersion(dataset_code="DS-R", version=1, project_id=pid,
                                   layer="L0", domain="RAW", source_object_key="l0/r.csv",
                                   source_sha256="2" * 64, locked=True, created_by="u-dm"))
        session.add(RunTask(id="run-next", project_id=pid, task_type="NCA", engine_code="nca",
                            engine_version="1.0.0", dataset_code="DS-R", dataset_version=1,
                            params={}, priority="生产", status="完成",
                            fingerprint="fp", submitted_by="u-dm"))
    actions = [item["action"] for item in steps(client, pid)]
    assert any("生成第一份报告" in action for action in actions)


def test_需要认证(client):
    assert client.get(f"{BASE}/console/next-steps",
                      params={"project_id": "x"}).status_code == 401
