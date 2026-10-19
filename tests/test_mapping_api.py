# -*- coding: utf-8 -*-
"""导入映射向导的验收（P1-FE-05 的后端）。

判据：
- 候选映射要给出**依据**，不能只丢一个变量名了事；
- 受控术语必须绑定，一源多目标必须逐条写理由（这些是规则集能用的前提）；
- 四眼落得下来：起草人不能自己复核，未复核不得生效；
- 预览必须把「没映射到的列」和「术语违规」摆出来——否则界面会假装映射成功。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
HEADERS = {"X-User-Id": "admin"}

# 目标变量必须在 VARIABLE_CATALOG 里；EXROUTE 属于「受控术语必填」的变量
RULES = [
    {"source_column": "受试者编号", "target_variable": "USUBJID"},
    {"source_column": "时间", "target_variable": "PCTPTNUM"},
    {"source_column": "浓度", "target_variable": "PCSTRESN"},
    {"source_column": "给药途径", "target_variable": "EXROUTE", "terms": {"EXROUTE": "ROUTE"}},
]


def _project(client, code: str) -> str:
    return client.post(f"{BASE}/prj/projects", headers=HEADERS,
                       json={"code": code, "name": f"{code} 项目", "indication": "x",
                             "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                             "compliance_owner_id": "u-q"}).json()["data"]["project_id"]


def _draft(client, project_id: str, rules=None, headers=None):
    return client.post(f"{BASE}/ext/mapping/rulesets", headers=headers or HEADERS,
                       json={"project_id": project_id, "target_standard": "SDTM",
                             "rules": rules or RULES})


def test_候选映射给中文列名也给依据(client):
    response = client.get(f"{BASE}/ext/mapping/candidates", headers=HEADERS,
                          params={"columns": "USUBJID,浓度,给药途径"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert [item["source_column"] for item in data] == ["USUBJID", "浓度", "给药途径"]
    assert all(item["basis"] for item in data), "每条候选都必须说明依据"
    assert data[0]["target_variable"] == "USUBJID"


def test_起草_复核_生效三步走(client):
    pid = _project(client, "P-MAP-1")
    drafted = _draft(client, pid)
    assert drafted.status_code == 201, drafted.text
    ruleset_id = drafted.json()["data"]["id"]
    assert drafted.json()["data"]["status_text"] == "草稿"

    # 起草人自己复核必须被拒（四眼）
    self_review = client.post(f"{BASE}/ext/mapping/rulesets/{ruleset_id}/review",
                              headers=HEADERS)
    assert self_review.status_code == 409
    assert "复核" in self_review.json()["detail"]

    reviewed = client.post(f"{BASE}/ext/mapping/rulesets/{ruleset_id}/review",
                           headers={"X-User-Id": "compliance.officer"})
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["data"]["status_text"] == "已复核"

    published = client.post(f"{BASE}/ext/mapping/rulesets/{ruleset_id}/publish",
                            headers=HEADERS)
    assert published.status_code == 200, published.text
    assert published.json()["data"]["status_text"] == "生效"

    listed = client.get(f"{BASE}/ext/mapping/rulesets", headers=HEADERS,
                        params={"project_id": pid})
    assert listed.status_code == 200
    assert listed.json()["meta"]["effective"] == "SDTM@1"


def test_未复核不得生效(client):
    pid = _project(client, "P-MAP-2")
    ruleset_id = _draft(client, pid).json()["data"]["id"]
    response = client.post(f"{BASE}/ext/mapping/rulesets/{ruleset_id}/publish", headers=HEADERS)
    assert response.status_code == 409
    assert "复核" in response.json()["detail"]


def test_受控术语未绑定直接拒(client):
    pid = _project(client, "P-MAP-3")
    bad = [{"source_column": "给药途径", "target_variable": "EXROUTE"}]
    response = _draft(client, pid, bad)
    assert response.status_code == 409, response.text
    assert "受控术语" in response.json()["detail"]


def test_一源多目标必须写理由(client):
    pid = _project(client, "P-MAP-4")
    bad = [{"source_column": "浓度", "target_variable": "PCSTRESN"},
           {"source_column": "浓度", "target_variable": "PCORRES"}]
    response = _draft(client, pid, bad)
    assert response.status_code == 409, response.text
    assert "justification" in response.json()["detail"]


def test_预览暴露未映射列与术语违规(client):
    pid = _project(client, "P-MAP-5")
    ruleset_id = _draft(client, pid).json()["data"]["id"]
    rows = [{"受试者编号": "S1", "时间": 1, "浓度": 8.2, "给药途径": "ORAL", "备注": "x"},
            {"受试者编号": "S2", "时间": 2, "浓度": 5.0, "给药途径": "口服"}]
    response = client.post(f"{BASE}/ext/mapping/rulesets/{ruleset_id}/preview",
                           headers=HEADERS, json={"rows": rows})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["rule_count"] == 4
    assert data["unmapped_columns"] == ["备注"]
    assert data["preview"][0]["USUBJID"] == "S1"
    assert data["preview"][0]["PCTPTNUM"] == 1
    assert data["term_violations"], "「口服」不在 ROUTE 术语集里，必须报违规"


def test_没有映射权限的角色被拒(client):
    client.post(f"{BASE}/gov/users", headers=HEADERS,
                json={"user_id": "u-readonly", "display_name": "访客", "department": "外"})
    client.post(f"{BASE}/gov/users/u-readonly/roles", headers=HEADERS,
                json={"role": "只读访客", "scope": "global"})
    pid = _project(client, "P-MAP-6")
    response = _draft(client, pid, headers={"X-User-Id": "u-readonly"})
    assert response.status_code == 403, response.text
