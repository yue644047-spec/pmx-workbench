# -*- coding: utf-8 -*-
"""复现结论进受控报告的验收。

链路：一键复现 → 开 QG5（材料自动备齐）→ 人工放行 → 生成报告草稿。

判据：

1. 未放行时**不能**出报告（这是物理拦截，不是提示）。
2. 放行之后能出草稿，且取值带出处（指纹 + 字段路径）。
3. 自动化不替人签字：开出来的 QG5 只填客观材料，复核签署留空。
"""

from __future__ import annotations

import pytest

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"

REPORT = """群体药动学分析：口服 300 mg，6 名受试者。

| 受试者 | 时间 (h) | 浓度 (mg/L) |
| --- | --- | --- |
| S1 | 0.5 | 9.28 |
| S1 | 1 | 8.61 |
| S1 | 2 | 7.41 |
| S1 | 4 | 5.49 |
| S1 | 8 | 3.01 |
| S2 | 0.5 | 9.31 |
| S2 | 1 | 8.55 |
| S2 | 2 | 7.38 |
| S2 | 4 | 5.44 |
| S2 | 8 | 2.97 |
| S3 | 0.5 | 9.02 |
| S3 | 1 | 8.30 |
| S3 | 2 | 7.10 |
| S3 | 4 | 5.30 |
| S3 | 8 | 2.90 |
| S4 | 0.5 | 9.40 |
| S4 | 1 | 8.70 |
| S4 | 2 | 7.50 |
| S4 | 4 | 5.60 |
| S4 | 8 | 3.10 |
| S5 | 0.5 | 8.95 |
| S5 | 1 | 8.20 |
| S5 | 2 | 7.00 |
| S5 | 4 | 5.20 |
| S5 | 8 | 2.85 |
| S6 | 0.5 | 9.15 |
| S6 | 1 | 8.45 |
| S6 | 2 | 7.25 |
| S6 | 4 | 5.40 |
| S6 | 8 | 3.00 |

报告值：CL = 3.0 L/h，V = 30 L，Ka = 1.5 /h
"""


def _pid(client) -> str:
    response = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                           json={"code": "P-REPRO-RPT", "name": "复现报告项目",
                                 "indication": "示例", "region": "NMPA",
                                 "data_class": "受控", "owner_id": "admin",
                                 "compliance_owner_id": "compliance.officer"})
    assert response.status_code in (200, 201), response.text
    return response.json()["data"]["project_id"]


def _fingerprint(client) -> str:
    response = client.post(f"{BASE}/ai/reproduce/auto", headers={"X-User-Id": "admin"},
                           json={"text": REPORT})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] in ("done", "not_reproduced")
    return data["reproduction"]["fingerprint"]


def test_未放行时不能出报告(client):
    pid = _pid(client)
    response = client.post(f"{BASE}/ai/reproduce/auto", headers={"X-User-Id": "admin"},
                           json={"text": REPORT, "file_report": True, "project_id": pid})
    assert response.status_code == 409
    assert "QG5" in response.json()["detail"]


def test_开质量门时只填客观材料(client):
    response = client.post(f"{BASE}/ai/reproduce/auto", headers={"X-User-Id": "admin"},
                           json={"text": REPORT, "open_gate": True})
    assert response.status_code == 200, response.text
    gate = response.json()["data"]["gate"]
    from pmx.gov.quality import STATE_DRAFT
    assert gate["state"] == STATE_DRAFT
    assert "复核签署" in gate["note"]

    from pmx.db import get_engine, session_scope
    from pmx.gov.quality import QualityGateService

    with session_scope(get_engine()) as session:
        record = QualityGateService(session).get(gate["id"])
        assert record.evidence["对照 SAP 的结论"]
        assert "复核签署" not in record.evidence      # 留给人工，不代填


def test_放行之后能生成报告草稿(client):
    pid = _pid(client)
    fingerprint = _fingerprint(client)

    from pmx.db import get_engine, session_scope
    from pmx.gov.quality import QualityGateService

    with session_scope(get_engine()) as session:
        QualityGateService(session).release_dual(
            gate="QG5", object_type="paper_reproduction", object_id=fingerprint,
            object_version="1",
            evidence={"对照 SAP 的结论": "复现通过", "偏离清单": "无",
                      "复核签署": "reviewer-1"},
            author="admin",
            signatures={"数据管理员": "reviewer-1", "项目负责人": "approver-1"})

    response = client.post(f"{BASE}/ai/reproduce/auto", headers={"X-User-Id": "admin"},
                           json={"text": REPORT, "file_report": True, "project_id": pid})
    assert response.status_code == 200, response.text
    report = response.json()["data"]["report"]
    assert report["id"].startswith("rpt")
    assert report["version"] >= 1
    assert report["content_hash"]

    from pmx.rep.service import ReportService
    with session_scope(get_engine()) as session:
        saved = ReportService(session).get(report["id"])
        assert saved.source_run_id.startswith("repro:")
        assert any(key.startswith("重算·") for key in saved.values)
        assert all(ref.startswith("repro:") for ref in saved.provenance.values())


def test_没有指纹的结论不能进报告(client):
    response = client.post(f"{BASE}/ai/reproduce/auto", headers={"X-User-Id": "admin"},
                           json={"text": "只有文字，没有表。", "open_gate": True})
    assert response.status_code == 409
