# -*- coding: utf-8 -*-
"""指标端点的验收（P1-BE-07 的前置）。

判据：
- `/metrics` 是 Prometheus 能直接抓的文本，不需要认证；
- 请求计数按**路由模板**归并，而不是原始 URL（否则 ID 一多就把指标打爆）；
- 打过的请求要真的出现在计数里。
"""

from __future__ import annotations


def _text(client) -> str:
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    return response.text


def test_指标端点可抓取且含进程级指标(client):
    body = _text(client)
    assert "pmx_routes_total" in body
    assert "pmx_uptime_seconds" in body


def test_请求会计入指标且按路由模板归并(client):
    client.get("/api/v1/gov/roles", headers={"X-User-Id": "admin"})
    body = _text(client)
    assert 'pmx_http_requests_total{method="GET",path="/api/v1/gov/roles",status="200"}' in body
    # 模板归并：带路径参数的请求不能各自成为一条时间序列
    client.get("/api/v1/dat/datasets/DS-1", headers={"X-User-Id": "admin"})
    client.get("/api/v1/dat/datasets/DS-2", headers={"X-User-Id": "admin"})
    body = _text(client)
    assert "DS-1" not in body and "DS-2" not in body
    assert 'path="/api/v1/dat/datasets/{dataset_code}"' in body
