# -*- coding: utf-8 -*-
"""OCR/NER 复核队列的验收（P1-FE-06 的后端）。

判据：
- 队列要能回答「还有多少项等人看」，并按**低置信度优先**排（工作量排序）；
- 明细里字段按置信度升序，先看最可疑的；
- 复核人不得与抽取发起人同一个人（四眼），逐项确认后待复核数下降；
- 队列接口是只读的：GET 不能顺手写告警行。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION
from pmx.db import get_engine, session_scope
from pmx.ext.scan import ExtractionField, ExtractionService
from pmx.storage import default_store

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}


def _reviewer(client) -> dict[str, str]:
    """造一个「数据管理员」当复核人：审阅人没有 ext.scan.review 能力位。"""
    client.post(f"{BASE}/gov/users", headers=ADMIN,
                json={"user_id": "u-ocr-reviewer", "display_name": "复核员", "department": "数据"})
    client.post(f"{BASE}/gov/users/u-ocr-reviewer/roles", headers=ADMIN,
                json={"role": "数据管理员", "scope": "global"})
    return {"X-User-Id": "u-ocr-reviewer"}


REVIEWER = {"X-User-Id": "u-ocr-reviewer"}

ENTITIES = [
    {"name": "剂量", "value": "100", "unit": "mg", "confidence": 0.92, "entity_type": "dose"},
    {"name": "清除率", "value": "3.1", "unit": "L/h", "confidence": 0.55, "entity_type": "pk"},
    {"name": "半衰期", "value": "8.4", "unit": "h", "confidence": 0.71, "entity_type": "pk"},
]


def _project(client, code: str) -> str:
    return client.post(f"{BASE}/prj/projects", headers=ADMIN,
                       json={"code": code, "name": f"{code} 项目", "indication": "示例",
                             "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                             "compliance_owner_id": "u-q"}).json()["data"]["project_id"]


def _job(project_id: str, *, initiator: str = "admin") -> str:
    with session_scope(get_engine()) as session:
        job = ExtractionService(session, default_store()).open_job_from_entities(
            project_id=project_id, actor=initiator, document_type="论文",
            source_object_key="l0/paper.txt", sha256="a" * 64, entities=ENTITIES,
            recognizer_version="selfbuilt-ocr-0.1")
        return job.id


def _field_ids(job_id: str) -> list[int]:
    with session_scope(get_engine()) as session:
        rows = list(session.query(ExtractionField).filter(
            ExtractionField.job_id == job_id).all())
        return [row.id for row in sorted(rows, key=lambda item: item.confidence)]


def test_队列带待复核数与阈值(client):
    pid = _project(client, "P-OCR-1")
    job_id = _job(pid)
    response = client.get(f"{BASE}/ext/scans", headers=ADMIN, params={"project_id": pid})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["meta"]["pending_fields"] == 3
    assert body["meta"]["over_threshold"] is False
    job = next(item for item in body["data"] if item["job_id"] == job_id)
    assert job["fields"] == {"total": 3, "pending": 3}
    assert job["document_type"] == "论文"
    assert job["initiator"] == "admin"


def test_队列是只读的不会写告警行(client):
    pid = _project(client, "P-OCR-2")
    _job(pid)
    client.get(f"{BASE}/ext/scans", headers=ADMIN, params={"project_id": pid})
    from pmx.ext.scan import BacklogAlert

    with session_scope(get_engine()) as session:
        assert session.query(BacklogAlert).count() == 0


def test_明细按置信度升序(client):
    pid = _project(client, "P-OCR-3")
    job_id = _job(pid)
    response = client.get(f"{BASE}/ext/scans/{job_id}", headers=ADMIN)
    assert response.status_code == 200, response.text
    fields = response.json()["data"]["fields"]
    confidences = [item["confidence"] for item in fields]
    assert confidences == sorted(confidences), "低置信度必须排在前面"
    assert fields[0]["name"] == "清除率"
    assert fields[0]["anchor"].startswith("line:") or fields[0]["anchor"] == ""


def test_复核人不得是发起人(client):
    pid = _project(client, "P-OCR-4")
    job_id = _job(pid, initiator="admin")
    field_id = _field_ids(job_id)[0]
    response = client.post(f"{BASE}/ext/scans/{job_id}/fields/{field_id}/decide",
                           headers=ADMIN, json={"decision": "确认"})
    assert response.status_code == 409, response.text
    assert "四眼" in response.json()["detail"] or "同一人" in response.json()["detail"]


def test_逐项确认后待复核数下降(client):
    pid = _project(client, "P-OCR-5")
    job_id = _job(pid)
    field_ids = _field_ids(job_id)
    reviewer = _reviewer(client)
    first = client.post(f"{BASE}/ext/scans/{job_id}/fields/{field_ids[0]}/decide",
                        headers=reviewer, json={"decision": "修正", "value": "3.2"})
    assert first.status_code == 200, first.text
    assert first.json()["data"]["status"] == "已修正"
    assert first.json()["data"]["value"] == "3.2"

    client.post(f"{BASE}/ext/scans/{job_id}/fields/{field_ids[1]}/decide",
                headers=reviewer, json={"decision": "确认"})
    listing = client.get(f"{BASE}/ext/scans", headers=ADMIN,
                         params={"project_id": pid}).json()
    job = next(item for item in listing["data"] if item["job_id"] == job_id)
    assert job["fields"]["pending"] == 1
    assert listing["meta"]["pending_fields"] == 1


def test_没有复核权限的角色被拒(client):
    pid = _project(client, "P-OCR-6")
    job_id = _job(pid)
    client.post(f"{BASE}/gov/users", headers=ADMIN,
                json={"user_id": "u-guest2", "display_name": "访客", "department": "外"})
    client.post(f"{BASE}/gov/users/u-guest2/roles", headers=ADMIN,
                json={"role": "只读访客", "scope": "global"})
    response = client.get(f"{BASE}/ext/scans", headers={"X-User-Id": "u-guest2"},
                          params={"project_id": pid})
    assert response.status_code == 403, response.text
