# -*- coding: utf-8 -*-
"""一键复现端点的验收：给文本就能跑，缺文本报业务错误，没表返回 blocked。"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"

REPORT = """某研究：单次口服 300 mg。

| 受试者 | 时间 (h) | 浓度 (mg/L) |
| --- | --- | --- |
| S1 | 0.5 | 9.28 |
| S1 | 1 | 8.61 |
| S1 | 2 | 7.41 |
| S1 | 4 | 5.49 |
| S2 | 0.5 | 9.31 |
| S2 | 1 | 8.55 |
| S2 | 2 | 7.38 |
| S2 | 4 | 5.44 |

报告值：AUC_inf = 58.0 mg*h/L，Cmax = 9.3 mg/L。
"""


def test_给文本就能一键跑完(client):
    response = client.post(f"{BASE}/ai/reproduce/auto", headers={"X-User-Id": "admin"},
                           json={"text": REPORT})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] in ("done", "not_reproduced")
    assert data["data"]["rows"] == 8
    assert data["summary"]
    assert data["reproduction"]["computed"]["auc_inf"] > 0
    assert "# 论文复现记录" in data["record_markdown"]


def test_没有文本时给业务错误(client):
    response = client.post(f"{BASE}/ai/reproduce/auto", headers={"X-User-Id": "admin"},
                           json={"text": "  "})
    assert response.status_code == 409
    assert response.json()["code"] == "COMMON.BUSINESS_RULE"


def test_正文没有表时返回阻塞而不是硬凑(client):
    response = client.post(f"{BASE}/ai/reproduce/auto", headers={"X-User-Id": "admin"},
                           json={"text": "一篇讨论模型结构的论文，没有数据表。"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "blocked"
    assert data["stage"] == "data"
    assert data["next_actions"]


def test_一键复现会写审计(client, audit_reader):
    client.post(f"{BASE}/ai/reproduce/auto", headers={"X-User-Id": "admin"},
                json={"text": REPORT})
    events = [e for e in audit_reader(object_type="paper_reproduction")
              if e.action == "reproduce"]
    assert events, "复现没有留下审计事件"
    assert events[-1].outcome in ("allow", "deny")


def test_需要认证(client):
    assert client.post(f"{BASE}/ai/reproduce/auto", json={"text": REPORT}).status_code == 401
