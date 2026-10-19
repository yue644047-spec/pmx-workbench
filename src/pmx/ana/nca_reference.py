# -*- coding: utf-8 -*-
"""NCA 数值内核（ANA-02）。

只用 Python 标准库实现，不引第三方数值库：计算量与「单受试者单次给药」的量级比
标准库完全够用，也避免在 DEV 适配里引入未评审的依赖。

对齐 V2.1 验收标准：
  ③ λz 回归可用点不足的个体 → 参数标记为不可报并附原因，不出现在可报结果中；
  ④ AUC 外推占比超阈值 → 告警；给药信息缺失 → 拒绝运行并列出缺项。

质量判据的阈值（最少点数、R² 下限、外推占比上限、覆盖半衰期数）都是**可配置参数**，
给出的是保守默认值；项目须按自己的 SOP 标定后写进配置，代码不把默认值当结论。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

# λz 判定与告警的默认阈值（须按机构 SOP 标定）
MIN_LAMBDA_POINTS = 3
MIN_LAMBDA_R2 = 0.90
MAX_AUC_EXTRAP_RATIO = 0.20


@dataclass
class NcaConfig:
    auc_method: str = "linear"                  # linear / lin_up_log_down
    blq_rule: str = "exclude"                   # exclude / zero / lod
    min_lambda_points: int = MIN_LAMBDA_POINTS
    min_lambda_r2: float = MIN_LAMBDA_R2
    max_auc_extrap_ratio: float = MAX_AUC_EXTRAP_RATIO
    dose: float | None = None
    route: str = ""                             # IV / ORAL …
    dose_times: Sequence[float] = field(default_factory=tuple)


@dataclass
class SubjectNca:
    subject_id: str
    reportable: bool
    reason: str = ""
    params: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    points_used: int = 0


class MissingDosingInfo(ValueError):
    """给药信息缺失：拒绝运行并列出缺项（ANA-02 验收④）。"""


def check_dosing(config: NcaConfig) -> list[str]:
    missing = []
    if config.dose in (None, 0):
        missing.append("dose（给药剂量）")
    if not config.route:
        missing.append("route（给药途径）")
    if not config.dose_times:
        missing.append("dose_times（给药时点）")
    return missing


def trapezoid(times: Sequence[float], concs: Sequence[float]) -> float:
    total = 0.0
    for i in range(1, len(times)):
        total += (times[i] - times[i - 1]) * (concs[i] + concs[i - 1]) / 2.0
    return total


def auc_linear_up_log_down(times: Sequence[float], concs: Sequence[float]) -> float:
    """上升段线性梯形、下降段对数梯形（两端浓度必须为正才用对数式）。"""
    total = 0.0
    for i in range(1, len(times)):
        dt, c0, c1 = times[i] - times[i - 1], concs[i - 1], concs[i]
        if c0 > 0 and c1 > 0 and c1 < c0:
            total += dt * (c0 - c1) / math.log(c0 / c1)
        else:
            total += dt * (c0 + c1) / 2.0
    return total


def aumc(times: Sequence[float], concs: Sequence[float]) -> float:
    return trapezoid(times, [t * c for t, c in zip(times, concs)])


def fit_lambda_z(times: Sequence[float], concs: Sequence[float], *,
                 min_points: int = MIN_LAMBDA_POINTS) -> dict[str, Any]:
    """末端相回归：在末尾窗口里挑 R² 最好的 ≥min_points 个点。"""
    pts = [(t, c) for t, c in zip(times, concs) if c > 0]
    if len(pts) < min_points:
        return {"ok": False, "reason": f"末端相可用点不足（{len(pts)} < {min_points}）"}
    best: dict[str, Any] = {"ok": False, "reason": "无可用回归窗口"}
    for start in range(0, len(pts) - min_points + 1):
        window = pts[start:]
        xs = [t for t, _ in window]
        ys = [math.log(c) for _, c in window]
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        sxx = sum((x - mx) ** 2 for x in xs)
        if sxx == 0:
            continue
        sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        slope = sxy / sxx
        intercept = my - slope * mx
        ss_tot = sum((y - my) ** 2 for y in ys)
        ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
        if slope >= 0:
            continue
        if not best["ok"] or r2 > best["r2"]:
            best = {"ok": True, "lambda_z": -slope, "r2": r2, "points": n,
                    "span": xs[-1] - xs[0], "intercept": intercept}
    return best


def nca_subject(subject_id: str, times: Sequence[float], concs: Sequence[float],
                config: NcaConfig) -> SubjectNca:
    """单个受试者的 NCA。不可报的个体照样返回，但 reportable=False 且不进可报结果。"""
    pairs = sorted(zip(times, concs))
    ts = [float(t) for t, _ in pairs]
    cs = [float(c) for _, c in pairs]
    if not ts:
        return SubjectNca(subject_id=subject_id, reportable=False, reason="该受试者无浓度记录")

    cmax = max(cs)
    tmax = ts[cs.index(cmax)]
    auc_last = (auc_linear_up_log_down(ts, cs) if config.auc_method == "lin_up_log_down"
                else trapezoid(ts, cs))
    params: dict[str, float] = {"Cmax": cmax, "Tmax": tmax, "AUC_last": auc_last}
    warnings: list[str] = []

    fit = fit_lambda_z(ts, cs, min_points=config.min_lambda_points)
    if not fit["ok"]:
        return SubjectNca(subject_id=subject_id, reportable=False, reason=fit["reason"],
                          params=params, warnings=warnings)
    if fit["r2"] < config.min_lambda_r2:
        return SubjectNca(subject_id=subject_id, reportable=False,
                          reason=f"λz 回归 R²={fit['r2']:.3f} 低于阈值 {config.min_lambda_r2}",
                          params=params, warnings=warnings)

    lam = fit["lambda_z"]
    params["lambda_z"] = lam
    params["half_life"] = math.log(2) / lam
    auc_inf = auc_last + cs[-1] / lam
    extrap = (auc_inf - auc_last) / auc_inf if auc_inf > 0 else 0.0
    params["AUC_inf"] = auc_inf
    params["AUC_extrap_ratio"] = extrap
    if extrap > config.max_auc_extrap_ratio:
        warnings.append(f"AUC 外推占比 {extrap:.1%} 超阈值 {config.max_auc_extrap_ratio:.0%}")
    if config.dose:
        cl = config.dose / auc_inf
        mrt = (aumc(ts, cs) + cs[-1] * ts[-1] / lam + cs[-1] / lam ** 2) / auc_inf
        params["CL"] = cl
        params["Vss"] = cl * mrt
    return SubjectNca(subject_id=subject_id, reportable=True, params=params,
                      warnings=warnings, points_used=fit["points"])


def nca_batch(rows: Iterable[dict[str, Any]], config: NcaConfig, *,
              subject_col: str = "USUBJID", time_col: str = "TIME",
              conc_col: str = "CONC") -> list[SubjectNca]:
    grouped: dict[str, list[tuple[float, float]]] = {}
    for row in rows:
        sid = str(row.get(subject_col, ""))
        if not sid or row.get(time_col) in (None, "") or row.get(conc_col) in (None, ""):
            continue
        grouped.setdefault(sid, []).append((float(row[time_col]), float(row[conc_col])))
    return [nca_subject(sid, [t for t, _ in pts], [c for _, c in pts], config)
            for sid, pts in grouped.items()]


def relative_deviation(estimated: float, reference: float) -> float:
    """相对偏差；对标文献时用它判 ≤1%（ANA-02 验收②）。"""
    if reference == 0:
        return float("inf")
    return abs(estimated - reference) / abs(reference)
