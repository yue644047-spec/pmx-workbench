# -*- coding: utf-8 -*-
"""GOF 诊断数据：把一次分析的结果变成可画图的点集。

为什么单独一层：
- 图上的每个点都必须能追回"哪次运行、哪份数据、哪个参数"，否则图只是装饰；
- **没有真实预测值就不生成点**，宁可空着——假散点比没有图危险得多。

当前实现覆盖 NCA 的末端相拟合（观测 vs 由 λz 回推的预测值），
这是 NCA 里唯一有逐点预测的量；其余诊断（个体拟合、残差）要等 NLME 回传。
"""

from __future__ import annotations

import math
from typing import Any, Iterable

METRIC = "DV vs PRED（末端相）"


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def gof_from_terminal_fit(rows: Iterable[dict[str, Any]], *, lambda_z: float,
                          intercept: float | None = None) -> dict[str, Any]:
    """用末端相回归（ln C = a - λz·t）回推每个点的预测值。

    intercept 不传时用数据自身的最小二乘截距（与 NCA 的 λz 回归一致）。
    返回点集 + 摘要；**点集为空时说明原因**。
    """
    if lambda_z <= 0:
        raise ValueError("λz 必须为正")
    points: list[dict[str, float]] = []
    pairs: list[tuple[float, float]] = []
    for row in rows:
        conc = _as_float(row.get("CONC"))
        time = _as_float(row.get("TIME"))
        if conc is None or time is None or conc <= 0:
            continue
        pairs.append((time, math.log(conc)))
    if not pairs:
        return {"points": [], "metric": METRIC,
                "reason": "数据里没有可用于末端相拟合的正浓度点"}

    if intercept is None:
        n = len(pairs)
        mean_t = sum(t for t, _ in pairs) / n
        mean_y = sum(y for _, y in pairs) / n
        # 斜率固定为 -λz，只拟合截距（与 NCA 报告的 λz 保持一致）
        intercept = mean_y + lambda_z * mean_t

    residuals: list[float] = []
    predicted: list[float] = []
    observed: list[float] = []
    for time, log_conc in pairs:
        pred = math.exp(intercept - lambda_z * time)
        dv = math.exp(log_conc)
        predicted.append(pred)
        observed.append(dv)
        residuals.append(dv - pred)
        points.append({"time": time, "dv": dv, "pred": pred, "residual": dv - pred})

    n = len(observed)
    mean_obs = sum(observed) / n
    ss_tot = sum((value - mean_obs) ** 2 for value in observed)
    ss_res = sum(error ** 2 for error in residuals)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
    return {"points": points, "metric": METRIC,
            "summary": {"n": n, "r2": r2,
                        "mean_residual": sum(residuals) / n,
                        "lambda_z": lambda_z, "intercept": intercept},
            "reason": ""}


def validate_points(points: Iterable[dict[str, Any]]) -> list[dict[str, float]]:
    """校验外部传入的诊断点：必须是有限的 dv/pred，否则丢弃（不静默修数）。"""
    clean: list[dict[str, float]] = []
    for point in points:
        dv = _as_float(point.get("dv"))
        pred = _as_float(point.get("pred"))
        if dv is None or pred is None:
            continue
        if not (math.isfinite(dv) and math.isfinite(pred)):
            continue
        clean.append({"dv": dv, "pred": pred, "time": _as_float(point.get("time")) or 0.0,
                      "residual": dv - pred})
    return clean
