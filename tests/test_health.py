# -*- coding: utf-8 -*-
"""健康与就绪探针的验收测试（P0-3 的前置：CI 用 /readyz 判就绪，不再 sleep）。"""

from __future__ import annotations


def test_存活探针不需要认证(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_就绪探针真的查库(client):
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"
