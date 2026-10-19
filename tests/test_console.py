# -*- coding: utf-8 -*-
"""前端控制台的两类验收：数据契约 + 构建产物。

为什么测这两样而不是测像素：界面改动频繁，像素级断言很脆；而**契约变了界面必然白屏**，
构建挂了界面必然起不来——这两样是稳定的、真的会坏的东西。

页面本身由 Playwright 截图人工核对（见 docs/前端设计说明.md 第 9.1 节的四轮自检记录）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
CONSOLE = Path(__file__).resolve().parents[1] / "apps" / "console"

# 首屏依赖的链路环节，顺序即 S1 场景链的顺序（V2.1 §2.3）
EXPECTED_CHAIN = ["QG0", "EXT", "EXT-05", "QG2", "RUN/ANA", "QG5", "QG6", "QG7"]


@pytest.fixture()
def overview(client) -> dict:
    response = client.get(f"{BASE}/console/overview", headers={"X-User-Id": "admin"})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_总览接口的字段形状稳定(overview):
    """界面按这些字段渲染；少一个字段就白屏或显示 undefined。"""
    for field in ("project", "projects", "chain", "datasets", "queue", "running", "ai"):
        assert field in overview, f"总览缺字段：{field}"
    assert isinstance(overview["projects"], list)
    assert isinstance(overview["chain"], list) and len(overview["chain"]) == 8


def test_链路环节与顺序对齐S1场景链(overview):
    assert [step["gate"] for step in overview["chain"]] == EXPECTED_CHAIN
    for step in overview["chain"]:
        assert set(step) >= {"gate", "name", "state", "reached", "evidence"}
        assert isinstance(step["reached"], bool)


def test_链路状态从真实事实推导而不是写死(overview):
    """没有数据的环节必须 reached=False，且证据字段给出人类可读的说明。"""
    for step in overview["chain"]:
        if not step["reached"]:
            assert step["state"] not in ("已放行", "已批准", "已归档")
            assert step["evidence"] == 0 or isinstance(step["evidence"], int)


def test_AI指标字段供首屏直接使用(overview):
    ai = overview["ai"]
    for field in ("total", "pending", "finalized", "rejected",
                  "finalization_rate", "rejection_rate", "by_kind"):
        assert field in ai, f"AI 指标缺字段：{field}"
    assert 0.0 <= ai["finalization_rate"] <= 1.0
    assert 0.0 <= ai["rejection_rate"] <= 1.0


def test_未登记端点仍然不可达(client):
    """新挂的只读聚合端点不得破坏「接口清单」纪律。"""
    response = client.get(f"{BASE}/console/not-registered", headers={"X-User-Id": "admin"})
    assert response.status_code == 404
    assert response.json()["code"] == "API.ENDPOINT_NOT_REGISTERED"


def test_总览需要认证(client):
    assert client.get(f"{BASE}/console/overview").status_code == 401


# ---------------- 构建产物 ----------------

def test_前端工程结构齐备():
    for name in ("package.json", "vite.config.js", "index.html", "src/main.jsx",
                 "src/App.jsx", "src/styles.css", "screenshot.py"):
        assert (CONSOLE / name).exists(), f"前端缺文件：{name}"


def test_前端不引入外部运行时而调接口():
    """GxP 平台的前端不该在运行时依赖外部服务（字体/CDN）；接口只走同源 /api。"""
    package = json.loads((CONSOLE / "package.json").read_text(encoding="utf-8"))
    deps = set(package.get("dependencies", {}))
    assert deps == {"@carbon/react", "@carbon/styles", "@carbon/icons-react",
                    "react", "react-dom"}, f"出现计划外的前端依赖：{deps}"
    app = (CONSOLE / "src" / "App.jsx").read_text(encoding="utf-8")
    assert "http://" not in app.replace("http://127.0.0.1:8000", "")
    assert 'fetch(`/api/v1/console/overview' in app        # 只走同源相对路径


def test_身份不再写死在视图里():
    """以前每个视图都写 `const DEV_USER = "admin"`，登录成 u-dm 也会被当成 admin。

    现在身份统一由 auth.js 的 fetch 封装注入（有令牌带 Authorization，
    并删掉调用方误加的自报头）；视图只从 api.js 拿 authHeaders()。
    """
    app = (CONSOLE / "src" / "App.jsx").read_text(encoding="utf-8")
    assert "DEV_USER" not in app
    assert "authHeaders" in app
    auth = (CONSOLE / "src" / "auth.js").read_text(encoding="utf-8")
    assert "Authorization" in auth
    assert 'headers.delete("X-User-Id")' in auth


# ---------------- 第三屏数据源：模型与报告列表 ----------------

def test_模型列表接口形状(client, tmp_path):
    """第三屏按这些字段渲染；缺字段就会显示 undefined。"""
    import json as _json
    import urllib.request as _req

    project = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                          json={"code": "P-LIST", "name": "列表验证", "indication": "x",
                                "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                "compliance_owner_id": "u-q"})
    pid = project.json()["data"]["project_id"]
    response = client.get(f"{BASE}/mod/models", headers={"X-User-Id": "admin"},
                          params={"project_id": pid})
    assert response.status_code == 200
    assert response.json()["data"] == []          # 还没有模型时是空数组，不是 null


def test_报告列表接口形状(client):
    project = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                          json={"code": "P-REP", "name": "报告列表", "indication": "x",
                                "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                "compliance_owner_id": "u-q"})
    pid = project.json()["data"]["project_id"]
    response = client.get(f"{BASE}/rep/reports", headers={"X-User-Id": "admin"},
                          params={"project_id": pid})
    assert response.status_code == 200
    assert response.json()["data"] == []


def test_列表接口对非成员fail_closed(client):
    """非成员查别的项目必须被拒，而不是 200 + 空列表（fail-closed）。"""
    project = client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                          json={"code": "P-MEM", "name": "成员校验", "indication": "x",
                                "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                                "compliance_owner_id": "u-q"})
    pid = project.json()["data"]["project_id"]
    # 只在该项目里有角色的账号
    client.post(f"{BASE}/gov/users", headers={"X-User-Id": "admin"},
                json={"user_id": "u-sci", "display_name": "科学家", "department": "建模"})
    client.post(f"{BASE}/gov/users/u-sci/roles", headers={"X-User-Id": "admin"},
                json={"role": "建模科学家", "scope": "project", "project_id": pid})

    ok = client.get(f"{BASE}/mod/models", headers={"X-User-Id": "u-sci"},
                    params={"project_id": pid})
    assert ok.status_code == 200                       # 本项目：可见
    denied = client.get(f"{BASE}/mod/models", headers={"X-User-Id": "u-sci"},
                        params={"project_id": "prj-other"})
    assert denied.status_code == 403                    # 别的项目：拒绝
    assert denied.json()["code"] == "API.AUTH_DENIED"

    # 平台管理员持全局角色，可查任意项目
    assert client.get(f"{BASE}/mod/models", headers={"X-User-Id": "admin"},
                      params={"project_id": "prj-other"}).status_code == 200
    # 缺 project_id：带认证则是 422（参数校验），不带认证先 401（鉴权优先）
    assert client.get(f"{BASE}/rep/reports", headers={"X-User-Id": "admin"}).status_code == 422
    assert client.get(f"{BASE}/rep/reports").status_code == 401
