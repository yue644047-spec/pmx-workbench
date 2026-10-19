# -*- coding: utf-8 -*-
"""Windows 桌面版的验收测试：后端直接托管已构建的前端。

为什么测这个：Windows 版的目标是"只装 Python、双击启动"，不依赖 node/vite。
所以必须证明：同一个端口既能出界面，也不影响 /api 路由。
"""

from __future__ import annotations

from pathlib import Path

from pmx.api.app import API_VERSION, create_app

CONSOLE_DIST = Path(__file__).resolve().parents[1] / "apps" / "console" / "dist"


def test_根路径返回前端页面(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "id=" + chr(34) + "root" + chr(34) in response.text


def test_静态资源可访问(client):
    assets = CONSOLE_DIST / "assets"
    if not assets.exists():                       # 未构建的机器上跳过这一条
        import pytest

        pytest.skip("前端未构建")
    js = next(assets.glob("index-*.js"))
    response = client.get(f"/assets/{js.name}")
    assert response.status_code == 200
    assert len(response.content) > 1000


def test_接口未受静态托管影响(client):
    assert client.get(f"/api/{API_VERSION}/gov/roles").status_code == 401
    assert client.get(f"/api/{API_VERSION}/ndef").status_code == 404


def test_未登记接口仍然给出契约错误(client):
    response = client.get(f"/api/{API_VERSION}/console/not-exist",
                          headers={"X-User-Id": "admin"})
    assert response.status_code == 404
    assert response.json()["code"] == "API.ENDPOINT_NOT_REGISTERED"


def test_启动脚本存在且含端口探测():
    script = Path(__file__).resolve().parents[1] / "scripts" / "start-windows.ps1"
    text = script.read_text(encoding="utf-8-sig")
    assert "vite build" in text          # 缺前端产物时尝试构建
    assert "Get-NetTCPConnection" in text  # 端口占用要换，别撞别人的服务
    assert "uvicorn pmx.api.app:app" in text
