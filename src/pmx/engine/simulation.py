# -*- coding: utf-8 -*-
"""给药方案比较与 Monte Carlo（W2 第二件）。

为什么单独一层：`model.py` 负责「一个模型 + 一个方案」的确定性模拟；
剂量决策要回答的是「哪种方案更稳、有多大比例的人能达标」，也就是
**多方案并列** 与 **个体间变异下的达标概率**。

实现口径（写清楚，避免被当成完整的群体模拟）：
  * 解析解覆盖**一室**（推注 / 输注 / 口服）与**二室**（推注 / 输注），
    可叠加多次给药；二室口服没有闭式解，直接报错，不偷偷退回数值积分；
  * 解析解与数值积分同一套参数，单测逐点对齐（误差 1e-6 以内）；
  * 个体间变异按对数正态：参数 × exp(η)，η ~ N(0, omega)；不引入协变量；
  * 达标概率（PTA）定义为个体指标落在 [min, max] 内的比例；
  * 时间在目标浓度窗内比例（TTR）用 1000 点密采样算（模型点数的上限），属于数值近似，
    不给「精确解析积分」的假承诺。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Sequence

from .model import Dose, ModelSpec, Regimen, simulate

MAX_SUBJECTS = 5000
METRICS = ("cmax", "auc", "trough", "t_in_range")
SAMPLES_FOR_TTR = 1000


@dataclass(frozen=True)
class Target:
    metric: str
    minimum: float | None = None
    maximum: float | None = None

    def validate(self, *, has_window: bool = False) -> None:
        if self.metric not in METRICS:
            raise ValueError(f"未知达标指标：{self.metric}（限 {METRICS}）")
        if self.metric == "t_in_range" and not has_window:
            raise ValueError("达标指标为 t_in_range 时必须给出浓度窗（window）")
        if self.minimum is None and self.maximum is None:
            raise ValueError("达标区间至少要给出下限或上限")
        if self.minimum is not None and self.maximum is not None \
                and self.minimum > self.maximum:
            raise ValueError("达标区间下限不能大于上限")

    def contains(self, value: float) -> bool:
        if self.minimum is not None and value < self.minimum:
            return False
        if self.maximum is not None and value > self.maximum:
            return False
        return True


@dataclass(frozen=True)
class Window:
    """目标浓度窗：用于算「时间在窗内的比例」。"""

    minimum: float = 0.0
    maximum: float = float("inf")

    def validate(self) -> None:
        if self.minimum < 0:
            raise ValueError("浓度窗下限不能为负")
        if self.maximum <= self.minimum:
            raise ValueError("浓度窗上限必须大于下限")


# ---------------- 解析解（一室 / 二室，多次给药叠加） ----------------

def one_comp_curve(spec: ModelSpec, regimen: Regimen) -> tuple[list[float], list[float]]:
    """一室模型的解析浓度曲线；用于 Monte Carlo 的快速路径。"""
    spec.validate()
    regimen.validate()
    if spec.compartments != 1:
        raise ValueError("一室解析解只支持 compartments=1；二室请用 two_comp_curve")
    if spec.ke0 > 0:
        raise ValueError("Monte Carlo 暂不支持效应室（ke0>0）")

    k = spec.cl / spec.v1
    times = _grid(regimen)
    doses = sorted(regimen.doses, key=lambda dose: dose.time)
    conc = []
    for t in times:
        total = 0.0
        for dose in doses:
            if t < dose.time:
                continue
            if dose.duration > 0:
                total += _infusion_contrib(dose, t, k, spec.v1)
            elif spec.route == "oral":
                total += _oral_contrib(dose, t, k, spec)
            else:
                total += dose.amount / spec.v1 * math.exp(-k * (t - dose.time))
        conc.append(total)
    return times, conc


def two_comp_curve(spec: ModelSpec, regimen: Regimen) -> tuple[list[float], list[float]]:
    """二室模型的解析解：中央室浓度 = 双指数按给药事件叠加。

    参数关系：k10 = CL/V1、k12 = Q/V1、k21 = Q/V2，
    双指数速率 α > β 由 α+β = k10+k12+k21、αβ = k10·k21 解出。
    """
    spec.validate()
    regimen.validate()
    if spec.compartments != 2:
        raise ValueError("二室解析解只支持 compartments=2")
    if spec.route == "oral":
        raise ValueError("二室口服没有闭式解；请改用一室口服或数值模拟")
    if spec.ke0 > 0:
        raise ValueError("Monte Carlo 暂不支持效应室（ke0>0）")

    k10 = spec.cl / spec.v1
    k12 = spec.q / spec.v1
    k21 = spec.q / spec.v2
    total_rate = k10 + k12 + k21
    product = k10 * k21
    discriminant = total_rate * total_rate - 4 * product
    if discriminant < 0:
        raise ValueError("二室参数不合法：速率常数无法解出实数 α/β")
    alpha = (total_rate + math.sqrt(discriminant)) / 2
    beta = (total_rate - math.sqrt(discriminant)) / 2
    coef_a = (alpha - k21) / (alpha - beta)
    coef_b = (k21 - beta) / (alpha - beta)

    times = _grid(regimen)
    doses = sorted(regimen.doses, key=lambda dose: dose.time)
    conc = []
    for t in times:
        total = 0.0
        for dose in doses:
            elapsed = t - dose.time
            if elapsed < 0:
                continue
            if dose.duration > 0:
                total += _two_comp_infusion(dose, elapsed, spec.v1, alpha, beta,
                                            coef_a, coef_b)
            else:
                total += dose.amount / spec.v1 * (
                    coef_a * math.exp(-alpha * elapsed)
                    + coef_b * math.exp(-beta * elapsed))
        conc.append(total)
    return times, conc


def curve(spec: ModelSpec, regimen: Regimen) -> tuple[list[float], list[float]]:
    return (one_comp_curve(spec, regimen) if spec.compartments == 1
            else two_comp_curve(spec, regimen))


def _grid(regimen: Regimen) -> list[float]:
    return [regimen.t_end * i / (regimen.points - 1) for i in range(int(regimen.points))]


def _infusion_contrib(dose: Dose, t: float, k: float, v1: float) -> float:
    rate = dose.amount / dose.duration
    elapsed = t - dose.time
    if k == 0:
        amount = rate * min(elapsed, dose.duration)
    elif elapsed <= dose.duration:
        amount = rate / k * (1 - math.exp(-k * elapsed))
    else:
        amount = rate / k * (1 - math.exp(-k * dose.duration)) * math.exp(-k * (elapsed - dose.duration))
    return amount / v1


def _two_comp_infusion(dose: Dose, elapsed: float, v1: float, alpha: float,
                       beta: float, coef_a: float, coef_b: float) -> float:
    rate = dose.amount / dose.duration
    active = min(elapsed, dose.duration)
    value = (coef_a * (1 - math.exp(-alpha * active)) / alpha
             + coef_b * (1 - math.exp(-beta * active)) / beta)
    if elapsed > dose.duration:
        value = (coef_a * (1 - math.exp(-alpha * dose.duration)) / alpha
                 * math.exp(-alpha * (elapsed - dose.duration))
                 + coef_b * (1 - math.exp(-beta * dose.duration)) / beta
                 * math.exp(-beta * (elapsed - dose.duration)))
    return rate / v1 * value


def _oral_contrib(dose: Dose, t: float, k: float, spec: ModelSpec) -> float:
    elapsed = t - dose.time - spec.tlag
    if elapsed <= 0:
        return 0.0
    ka = spec.ka
    if abs(ka - k) < 1e-12:
        return spec.f * dose.amount / spec.v1 * k * elapsed * math.exp(-k * elapsed)
    return (spec.f * dose.amount * ka / (spec.v1 * (ka - k))
            * (math.exp(-k * elapsed) - math.exp(-ka * elapsed)))


# ---------------- 指标 ----------------

def metrics(spec: ModelSpec, regimen: Regimen, window: Window | None = None) -> dict[str, float]:
    times, conc = curve(spec, regimen)
    auc = sum((conc[i] + conc[i - 1]) / 2 * (times[i] - times[i - 1])
              for i in range(1, len(times)))
    peak = max(conc)
    result = {"cmax": peak, "tmax": times[conc.index(peak)], "auc": auc,
              "trough": conc[-1]}
    if window is not None:
        window.validate()
        dense_times, dense_conc = _dense_curve(spec, regimen)
        inside = sum(1 for value in dense_conc if window.minimum <= value <= window.maximum)
        result["t_in_range"] = inside / len(dense_conc)
    return result


def _dense_curve(spec: ModelSpec, regimen: Regimen) -> tuple[list[float], list[float]]:
    dense = Regimen(doses=regimen.doses, t_end=regimen.t_end, points=SAMPLES_FOR_TTR)
    return curve(spec, dense)


# ---------------- 多方案比较 ----------------

def compare(spec: ModelSpec, regimens: Sequence[tuple[str, Regimen]],
            window: Window | None = None) -> list[dict[str, Any]]:
    if not regimens:
        raise ValueError("至少需要一个给药方案")
    rows = []
    for name, regimen in regimens:
        row = metrics(spec, regimen, window)
        row.update({"name": name, "t_end": regimen.t_end,
                    "doses": len(regimen.doses)})
        rows.append(row)
    best = max(rows, key=lambda item: item["auc"])
    for row in rows:
        row["auc_ratio_vs_best"] = round(row["auc"] / best["auc"], 6) if best["auc"] else 0.0
    return rows


# ---------------- Monte Carlo ----------------

def monte_carlo(spec: ModelSpec, regimen: Regimen, *, subjects: int, seed: int,
                omega: dict[str, float], target: Target,
                window: Window | None = None) -> dict[str, Any]:
    if not 1 <= int(subjects) <= MAX_SUBJECTS:
        raise ValueError(f"个体数须在 1–{MAX_SUBJECTS} 之间")
    if spec.compartments not in (1, 2):
        raise ValueError("Monte Carlo 只支持一室或二室模型")
    if spec.compartments == 2 and spec.route == "oral":
        raise ValueError("二室口服没有解析解，无法做 Monte Carlo")
    allowed = {"cl", "v1", "f"}
    unknown = set(omega) - allowed
    if unknown:
        raise ValueError(f"不支持的个体间变异参数：{sorted(unknown)}（限 {sorted(allowed)}）")
    for name, value in omega.items():
        if value < 0:
            raise ValueError(f"个体间变异 {name} 不能为负")
    target.validate(has_window=window is not None)
    if window is not None:
        window.validate()

    rng = random.Random(seed)
    rows: list[dict[str, float]] = []
    hits = 0
    for _ in range(int(subjects)):
        params = {"v1": spec.v1, "cl": spec.cl, "compartments": spec.compartments,
                  "route": spec.route, "ka": spec.ka, "f": spec.f,
                  "tlag": spec.tlag, "v2": spec.v2, "q": spec.q}
        for name, cv in omega.items():
            params[name] = params[name] * math.exp(rng.gauss(0.0, cv))
        subject = ModelSpec(**params)
        if subject.v1 <= 0 or subject.cl < 0 or not 0 < subject.f <= 1:
            continue
        row = metrics(subject, regimen, window)
        rows.append(row)
        if target.contains(row[target.metric]):
            hits += 1

    if not rows:
        raise ValueError("所有个体参数都越界，无法给出结果（检查变异设定）")

    metrics_keys = ["cmax", "auc", "trough"] + (["t_in_range"] if window else [])

    def quantile(key: str, q: float) -> float:
        values = sorted(row[key] for row in rows)
        position = (len(values) - 1) * q
        low = int(math.floor(position))
        high = int(math.ceil(position))
        if low == high:
            return values[low]
        return values[low] + (values[high] - values[low]) * (position - low)

    return {"subjects": len(rows), "seed": seed,
            "median": {key: quantile(key, 0.5) for key in metrics_keys},
            "p05": {key: quantile(key, 0.05) for key in metrics_keys},
            "p95": {key: quantile(key, 0.95) for key in metrics_keys},
            "pta": round(hits / len(rows), 6),
            "target": {"metric": target.metric, "min": target.minimum,
                       "max": target.maximum},
            "window": ({"min": window.minimum, "max": window.maximum}
                       if window is not None else None),
            "omega": dict(omega),
            "note": "个体间变异为对数正态；不含协变量；TTR 为 2001 点密采样近似"}


# ---------------- 参数解析 ----------------

def regimens_from_params(items: Sequence[dict[str, Any]]) -> list[tuple[str, Regimen]]:
    if not items:
        raise ValueError("regimens 不能为空")
    out = []
    for index, item in enumerate(items):
        doses = tuple(Dose(**dose) for dose in item.get("doses", ()))
        regimen = Regimen(doses=doses, t_end=float(item.get("t_end", 24.0)),
                          points=int(item.get("points", 241)))
        out.append((str(item.get("name") or f"方案{index + 1}"), regimen))
    return out


def target_from_params(params: dict[str, Any]) -> Target:
    return Target(metric=str(params.get("metric", "")),
                  minimum=None if params.get("min") is None else float(params["min"]),
                  maximum=None if params.get("max") is None else float(params["max"]))


def window_from_params(params: dict[str, Any] | None) -> Window | None:
    if not params:
        return None
    return Window(minimum=float(params.get("min", 0.0)),
                  maximum=float(params.get("max", float("inf"))))
