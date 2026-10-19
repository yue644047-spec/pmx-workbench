# -*- coding: utf-8 -*-
"""极简 Prometheus 指标：只收「排障时真会看」的几项。

为什么自己写而不引依赖：现在只有单进程、几十条路由，需要的是
「谁被打爆了、错误率多少、进程活了多久」；上一套 OpenTelemetry 只会让
部署多一层依赖，而这几行文本就能被 Prometheus / Grafana 直接抓走。

指标口径：
- `pmx_http_requests_total{method,path,status}`：按**路由模板**计数，
  不用原始 URL，否则 `/datasets/DS-1`、`/datasets/DS-2` 会把基数打爆。
- `pmx_http_request_seconds_sum/count`：同样的标签，给你算平均耗时。
- `pmx_routes_total`、`pmx_uptime_seconds`：进程级。
"""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Any


class HttpMetrics:
    def __init__(self) -> None:
        self.started = time.monotonic()
        self.requests: dict[tuple[str, str, str], int] = defaultdict(int)
        self.durations: dict[tuple[str, str, str], float] = defaultdict(float)

    def observe(self, method: str, path: str, status: int, seconds: float) -> None:
        key = (method.upper(), path or "unmatched", str(status))
        self.requests[key] += 1
        self.durations[key] += seconds

    def render(self, *, routes: int) -> str:
        lines = [
            "# HELP pmx_http_requests_total 按方法/路由模板/状态码统计的请求数",
            "# TYPE pmx_http_requests_total counter",
        ]
        for (method, path, status), count in sorted(self.requests.items()):
            lines.append(f'pmx_http_requests_total{{method="{method}",path="{path}",'
                         f'status="{status}"}} {count}')
        lines += [
            "# HELP pmx_http_request_seconds 请求耗时合计（配合 _count 算平均）",
            "# TYPE pmx_http_request_seconds summary",
        ]
        for (method, path, status), total in sorted(self.durations.items()):
            labels = f'method="{method}",path="{path}",status="{status}"'
            lines.append(f"pmx_http_request_seconds_sum{{{labels}}} {total:.6f}")
            lines.append(f"pmx_http_request_seconds_count{{{labels}}} {self.requests[(method, path, status)]}")
        lines += [
            "# HELP pmx_routes_total 已注册路由数",
            "# TYPE pmx_routes_total gauge",
            f"pmx_routes_total {routes}",
            "# HELP pmx_uptime_seconds 进程存活秒数",
            "# TYPE pmx_uptime_seconds gauge",
            f"pmx_uptime_seconds {time.monotonic() - self.started:.3f}",
            "",
        ]
        return "\n".join(lines)


def route_template(request: Any) -> str:
    """取路由模板而不是原始路径：避免高基数把指标打爆。"""
    route = request.scope.get("route") if hasattr(request, "scope") else None
    return getattr(route, "path", "") or ""
