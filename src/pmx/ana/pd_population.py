# -*- coding: utf-8 -*-
"""群体 PK-PD：两阶段法（先每人拟合，再汇总）。

为什么先用两阶段而不是一步法：现有内核只支持 CL 一个个体间变异，PD 参数（E0、Emax、
EC50）没有对应结构。两阶段能在不改内核的前提下给出**可解释**的群体描述，
代价是忽略了个体估计的不确定性。这一点在结果里写清楚，不假装是混合效应模型。

输出：

- 每个受试者的参数（找不到的如实列为失败，不填补）
- 群体中位数与四分位距
- 收缩（shrinkage）：1 − 个体间方差 / 群体间方差，接近 1 说明个体估计被拉回群体均值
- 提示：两阶段法的已知偏差
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Sequence

from .pd import PdConfig, PdFit, fit_pd


@dataclass
class PopulationPdFit:
    n_subjects: int
    n_used: int
    params: dict[str, dict[str, float]]          # 参数 → {median, q1, q3}
    per_subject: list[dict]                       # 每人的参数与拟合优度
    failures: list[dict]                          # 拟合失败的人与原因
    between_subject_cv: dict[str, float]
    model: str
    notes: list[str] = field(default_factory=list)


def _quantile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("空序列没有分位数")
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[int(position)]
    return ordered[lower] * (upper - position) + ordered[upper] * (position - lower)


def fit_population_pd(subjects: Sequence[dict], *,
                      config: PdConfig | None = None,
                      min_r2: float = 0.5) -> PopulationPdFit:
    """`subjects` 形如 [{"id": "S1", "concentrations": [...], "effects": [...]}, ...]。"""
    settings = config or PdConfig()
    settings.validate()
    if len(subjects) < 3:
        raise ValueError("群体拟合至少需要 3 名受试者（两阶段法要估个体间分布）")

    fits: list[tuple[str, PdFit]] = []
    failures: list[dict] = []
    for index, subject in enumerate(subjects):
        subject_id = str(subject.get("id") or f"S{index + 1}")
        try:
            fit = fit_pd(subject.get("concentrations") or [], subject.get("effects") or [],
                         config=settings)
        except (ValueError, KeyError, TypeError) as exc:
            failures.append({"id": subject_id, "reason": str(exc)})
            continue
        if fit.r2 < min_r2:
            failures.append({"id": subject_id,
                             "reason": f"R² {fit.r2:.3f} 低于 {min_r2}：这条曲线不适合该模型"})
            continue
        fits.append((subject_id, fit))

    if len(fits) < 3:
        raise ValueError(f"可用曲线只有 {len(fits)} 条（< 3），无法汇总群体参数")

    names = ("e0", "emax", "ec50", "hill")
    summary: dict[str, dict[str, float]] = {}
    for name in names:
        values = [getattr(fit, name) for _, fit in fits]
        summary[name] = {"median": statistics.median(values),
                         "q1": _quantile(values, 0.25),
                         "q3": _quantile(values, 0.75)}

    # 两阶段法不做经验贝叶斯，所以没有「收缩」可言——这里给的是观察到的个体间变异。
    between_subject_cv: dict[str, float] = {}
    for name in names:
        values = [getattr(fit, name) for _, fit in fits]
        center = statistics.median(values)
        sd = statistics.stdev(values) if len(values) > 1 else 0.0
        between_subject_cv[name] = (sd / center) if center else 0.0

    notes = ["两阶段法：先逐人拟合再汇总，未考虑个体估计的不确定性（不是混合效应模型）",
             "两阶段不做经验贝叶斯，因此不给 shrinkage；给的是观察到的个体间变异（CV）",
             f"{len(failures)} 条曲线被排除，原因见 failures"]
    if len(fits) < len(subjects):
        notes.append("被排除的曲线不参与汇总，也不做插补")
    if len(fits) < 8:
        notes.append(f"只有 {len(fits)} 条可用曲线：群体中位数的精度有限")
    return PopulationPdFit(
        n_subjects=len(subjects), n_used=len(fits), params=summary,
        per_subject=[{"id": subject_id, "e0": fit.e0, "emax": fit.emax,
                      "ec50": fit.ec50, "hill": fit.hill, "r2": fit.r2,
                      "converged": fit.converged} for subject_id, fit in fits],
        failures=failures, between_subject_cv=between_subject_cv,
        model=settings.model, notes=notes)
