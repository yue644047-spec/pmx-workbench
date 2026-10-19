# -*- coding: utf-8 -*-
"""控制流与模型库的验收测试。

判据：
  ① 保存控制流后能读回，且带内容哈希；
  ② 模型定义/控制流不一致时标 `stale`（结果过期必须能被识别，不能继续挂旧结论）；
  ③ 空控制流被拒绝；
  ④ 模型库列出模型并标明是否有控制流、是否可复现。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"


def ensure_dataset(project_id: str, code: str = "DS-X") -> None:
    """模型必须挂在已锁库的数据集上：先在库里造一个。"""
    from pmx.db import get_engine, session_scope
    from pmx.dat.models import DatasetVersion

    with session_scope(get_engine()) as session:
        exists = session.query(DatasetVersion).filter_by(dataset_code=code).first()
        if exists is None:
            session.add(DatasetVersion(
                dataset_code=code, version=1, project_id=project_id, layer="L0", domain="RAW",
                source_object_key="l0/x.csv", source_sha256="0" * 64, locked=True,
                created_by="u-dm"))


def make_model(client, project_id: str) -> tuple[str, str]:
    ensure_dataset(project_id)
    response = client.post(f"{BASE}/mod/models", headers={"X-User-Id": "admin"},
                           json={"project_id": project_id, "code": "BASE",
                                 "name": "一室模型",
                                 # structure 是对象：房室数与吸收方式（服务层按枚举校验）
                                 # 枚举值：一室/二室/三室；静脉推注/静脉滴注/一级吸收/零级吸收/无
                                 "structure": {"compartments": "一室", "absorption": "静脉推注"},
                                 "dataset_code": "DS-X", "dataset_version": 1,
                                 # params 是"参数名 → 数值"的平铺字典
                                 "params": {"CL": 1.5, "V": 10.0}})
    assert response.status_code in (200, 201), response.text
    data = response.json()["data"]
    return data.get("model_id") or data.get("id"), project_id


def make_project(client, code: str) -> str:
    response = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                           json={"code": code, "name": f"{code} 项目", "indication": "x",
                                 "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                 "compliance_owner_id": "u-q"})
    return response.json()["data"]["project_id"]


CTL = "$PROBLEM one compartment\n$THETA 1.5\n$OMEGA 0.1\n"


def test_保存并读回控制流(client):
    pid = make_project(client, "P-CTL")
    model_id, _ = make_model(client, pid)
    saved = client.put(f"{BASE}/mod/models/{model_id}/ctl", headers={"X-User-Id": "admin"},
                       json={"text": CTL})
    assert saved.status_code == 200, saved.text
    digest = saved.json()["data"]["ctl_hash"]
    assert len(digest) == 64

    read = client.get(f"{BASE}/mod/models/{model_id}/ctl", headers={"X-User-Id": "admin"})
    assert read.json()["data"]["text"] == CTL
    assert read.json()["data"]["stale"] is False


def test_内容被改过时标为stale(client):
    pid = make_project(client, "P-CTL2")
    model_id, _ = make_model(client, pid)
    client.put(f"{BASE}/mod/models/{model_id}/ctl", headers={"X-User-Id": "admin"},
               json={"text": CTL})
    # 直接改库里的文本但保留旧哈希：模拟"控制流被绕过修改"
    from pmx.db import get_engine, session_scope
    from pmx.mod.models import ModelDefinition

    with session_scope(get_engine()) as session:
        model = session.get(ModelDefinition, model_id)
        params = dict(model.params or {})
        params["ctl"] = CTL + "$EST METH=1\n"
        model.params = params
    read = client.get(f"{BASE}/mod/models/{model_id}/ctl", headers={"X-User-Id": "admin"})
    assert read.json()["data"]["stale"] is True


def test_空控制流被拒绝(client):
    pid = make_project(client, "P-CTL3")
    model_id, _ = make_model(client, pid)
    response = client.put(f"{BASE}/mod/models/{model_id}/ctl",
                          headers={"X-User-Id": "admin"}, json={"text": "   "})
    assert response.status_code == 409


def test_模型库列出模型与标记(client):
    pid = make_project(client, "P-CTL4")
    model_id, _ = make_model(client, pid)
    client.put(f"{BASE}/mod/models/{model_id}/ctl", headers={"X-User-Id": "admin"},
               json={"text": CTL})
    data = client.get(f"{BASE}/mod/library", headers={"X-User-Id": "admin"},
                      params={"project_id": pid}).json()["data"]
    assert len(data) == 1
    assert data[0]["has_ctl"] is True
    assert data[0]["model"].startswith("BASE@")


def test_不存在的模型给业务错误(client):
    response = client.get(f"{BASE}/mod/models/nope/ctl", headers={"X-User-Id": "admin"})
    assert response.status_code == 409
