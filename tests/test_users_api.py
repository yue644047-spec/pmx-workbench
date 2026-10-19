# -*- coding: utf-8 -*-
"""用户与角色管理的验收（P1-FE-02 的后端）。

判据：
- 名单要能看到「谁、什么部门、在不在岗、有哪些角色」，这是合规检查的第一问；
- 撤销角色与授予共用能力位——能发就得能收；
- 权限矩阵改的是全平台权限，必须走「起草 → 复核 → 生效」，且起草人不能自己复核；
- 没有权限的角色一律 403。
"""

from __future__ import annotations

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
ADMIN = {"X-User-Id": "admin"}
REVIEWER = {"X-User-Id": "compliance.officer"}


def _user(client, user_id: str, headers=None):
    client.post(f"{BASE}/gov/users", headers=headers or ADMIN,
                json={"user_id": user_id, "display_name": user_id, "department": "测试"})


def test_用户名单带角色与状态(client):
    _user(client, "u-list-1")
    client.post(f"{BASE}/gov/users/u-list-1/roles", headers=ADMIN,
                json={"role": "建模科学家", "scope": "global"})
    response = client.get(f"{BASE}/gov/users", headers=ADMIN)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    target = next(item for item in data if item["user_id"] == "u-list-1")
    assert target["active"] is True
    assert target["department"] == "测试"
    assert [item["role"] for item in target["roles"]] == ["建模科学家"]
    assert "系统管理员" in response.json()["meta"]["system_roles"]


def test_撤销角色后名单里消失(client):
    _user(client, "u-revoke")
    client.post(f"{BASE}/gov/users/u-revoke/roles", headers=ADMIN,
                json={"role": "建模科学家", "scope": "global"})
    response = client.delete(f"{BASE}/gov/users/u-revoke/roles", headers=ADMIN,
                             params={"role": "建模科学家"})
    assert response.status_code == 200, response.text
    roles = next(item for item in client.get(f"{BASE}/gov/users", headers=ADMIN).json()["data"]
                 if item["user_id"] == "u-revoke")["roles"]
    assert roles == []


def test_停用后名单里标记为不在岗(client):
    _user(client, "u-disable")
    client.post(f"{BASE}/gov/users/u-disable/disable", headers=ADMIN)
    target = next(item for item in client.get(f"{BASE}/gov/users", headers=ADMIN).json()["data"]
                  if item["user_id"] == "u-disable")
    assert target["active"] is False


def test_矩阵起草_复核_生效(client):
    # 刻意不包含 gov.user.read：生效后「矩阵即全集」，旧权限会被整体替换
    entries = [{"role": "建模科学家", "capability": "ana.nca.run", "effect": "allow"}]
    drafted = client.post(f"{BASE}/gov/matrix", headers=ADMIN, json={"entries": entries})
    assert drafted.status_code == 201, drafted.text
    version = drafted.json()["data"]["version"]
    assert drafted.json()["data"]["status_text"] == "草稿"

    # 起草人自己复核必须被拒
    self_review = client.post(f"{BASE}/gov/matrix/{version}/review", headers=ADMIN)
    assert self_review.status_code == 409
    assert "复核" in self_review.json()["detail"]

    reviewed = client.post(f"{BASE}/gov/matrix/{version}/review", headers=REVIEWER)
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["data"]["status_text"] == "已复核"

    # 生效前：当前生效矩阵还是旧的（种子那一版）
    before = client.get(f"{BASE}/gov/matrix", headers=ADMIN).json()
    assert before["meta"]["active"] != version

    published = client.post(f"{BASE}/gov/matrix/{version}/publish", headers=REVIEWER)
    assert published.status_code == 200, published.text
    assert published.json()["data"]["status_text"] == "已定稿"

    # 生效后：新矩阵**整体替换**旧权限集，所以只写了 2 条的版本会让 admin
    # 连用户名单都看不到。这不是 bug，是「矩阵即全集」的口径——界面必须提示这一点。
    assert client.get(f"{BASE}/gov/users", headers=ADMIN).status_code == 403


def test_生效后的矩阵可以在名单里看到版本(client):
    entries = [{"role": "系统管理员", "capability": "gov.user.read", "effect": "allow"},
               {"role": "系统管理员", "capability": "gov.matrix.write", "effect": "allow"},
               {"role": "系统管理员", "capability": "gov.matrix.review", "effect": "allow"},
               {"role": "系统管理员", "capability": "gov.matrix.publish", "effect": "allow"},
               {"role": "审阅人", "capability": "gov.matrix.review", "effect": "allow"},
               {"role": "审阅人", "capability": "gov.matrix.publish", "effect": "allow"}]
    drafted = client.post(f"{BASE}/gov/matrix", headers=ADMIN, json={"entries": entries})
    version = drafted.json()["data"]["version"]
    client.post(f"{BASE}/gov/matrix/{version}/review", headers=REVIEWER)
    client.post(f"{BASE}/gov/matrix/{version}/publish", headers=REVIEWER)

    listing = client.get(f"{BASE}/gov/matrix", headers=ADMIN).json()
    assert listing["meta"]["active"] == version
    assert any(item["version"] == version and item["status_text"] == "已定稿"
               for item in listing["data"])
    assert any(entry["capability"] == "gov.matrix.write"
               for entry in listing["meta"]["active_entries"])


def test_未复核的矩阵不得生效(client):
    drafted = client.post(f"{BASE}/gov/matrix", headers=ADMIN,
                          json={"entries": [{"role": "审计员", "capability": "gov.audit.read"}]})
    version = drafted.json()["data"]["version"]
    response = client.post(f"{BASE}/gov/matrix/{version}/publish", headers=REVIEWER)
    assert response.status_code == 409
    assert "复核" in response.json()["detail"]


def test_矩阵拒绝未知角色(client):
    response = client.post(f"{BASE}/gov/matrix", headers=ADMIN,
                           json={"entries": [{"role": "临时工", "capability": "gov.audit.read"}]})
    assert response.status_code == 409
    assert "未知角色" in response.json()["detail"]


def test_没有权限的角色看不到名单(client):
    _user(client, "u-nobody")
    client.post(f"{BASE}/gov/users/u-nobody/roles", headers=ADMIN,
                json={"role": "只读访客", "scope": "global"})
    assert client.get(f"{BASE}/gov/users",
                      headers={"X-User-Id": "u-nobody"}).status_code == 403
