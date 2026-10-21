# -*- coding: utf-8 -*-
"""房室模型模拟引擎（通用模型执行的第一步）。

能做什么：
  * 一室 / 二室（中央 + 外周），线性消除（CL、V1、Q、V2）；
  * 给药：静脉推注、静脉输注（有持续时间）、口服（一级吸收、滞后时间、生物利用度）；
  * 多次给药（任意给药时刻，可混合推注与输注）；
  * 效应室（ke0）——把血药浓度转成效应部位浓度。

不做什么（写清楚，免得被当成 NONMEM 的模型语言）：
  * 不支持用户自定义 ODE 网络（那是下一步）；
  * 不支持非线性消除（米氏）、时间依赖参数、协变量进模型；
  * 不做参数估计，只做正向模拟。

数值方法：固定步长四阶 Runge–Kutta，事件时刻（给药、输注结束、输出点）全部打断步长，
给药按瞬时脉冲处理，所以不会出现「给药时间被网格吃掉」的偏差。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

# 输出序列最多保留这么多点：接口/界面都不该被一条几万点的曲线拖死
MAX_POINTS = 1000
_H_MAX = 0.005          # 积分步长上限（小时）；误差远小于单测容差


@dataclass(frozen=True)
class Dose:
    amount: float                    # 剂量（与 V 的量纲一致，通常 mg）
    time: float = 0.0                # 给药开始时间（小时）
    duration: float = 0.0            # >0 表示输注；0 表示推注/口服瞬时给药


@dataclass(frozen=True)
class ModelSpec:
    v1: float                        # 中央室分布容积（L 或 L/kg）
    cl: float                        # 清除率（L/h）
    compartments: int = 1            # 1 = 一室；2 = 二室
    v2: float = 0.0                  # 外周室容积（二室必填）
    q: float = 0.0                   # 室间清除率（二室必填）
    route: str = "iv_bolus"          # iv_bolus | iv_infusion | oral
    ka: float = 0.0                  # 口服吸收速率常数（1/h）
    f: float = 1.0                   # 生物利用度
    tlag: float = 0.0                # 口服滞后时间（小时）
    ke0: float = 0.0                 # 效应室平衡速率（1/h），0 表示不算效应室

    def validate(self) -> None:
        if self.v1 <= 0:
            raise ValueError("中央室容积 v1 必须为正")
        if self.cl < 0:
            raise ValueError("清除率 cl 不能为负")
        if self.compartments not in (1, 2):
            raise ValueError("compartments 只能是 1 或 2")
        if self.compartments == 2:
            if self.v2 <= 0 or self.q <= 0:
                raise ValueError("二室模型必须给出正的 v2 与 q")
        if self.route not in ("iv_bolus", "iv_infusion", "oral"):
            raise ValueError(f"未知给药途径：{self.route}")
        if self.route == "oral" and self.ka <= 0:
            raise ValueError("口服途径的 ka 必须为正")
        if not 0 < self.f <= 1:
            raise ValueError("生物利用度 f 必须在 (0, 1] 内")
        if self.tlag < 0:
            raise ValueError("滞后时间 tlag 不能为负")
        if self.ke0 < 0:
            raise ValueError("效应室速率 ke0 不能为负")


@dataclass(frozen=True)
class Regimen:
    doses: tuple[Dose, ...]
    t_end: float = 24.0
    points: int = 241

    def validate(self) -> None:
        if not self.doses:
            raise ValueError("至少需要一个给药事件")
        if any(dose.amount <= 0 for dose in self.doses):
            raise ValueError("剂量必须为正")
        if any(dose.time < 0 for dose in self.doses):
            raise ValueError("给药时间不能为负")
        if any(dose.duration < 0 for dose in self.doses):
            raise ValueError("输注持续时间不能为负")
        if self.t_end <= 0:
            raise ValueError("模拟结束时间必须为正")
        if self.t_end <= max(dose.time for dose in self.doses):
            raise ValueError("模拟结束时间必须晚于最后一次给药")
        if not 2 <= int(self.points) <= MAX_POINTS:
            raise ValueError(f"输出点数须在 2–{MAX_POINTS} 之间")


@dataclass
class SimulationResult:
    times: list[float]
    central: list[float]             # 中央室浓度（mg/L 或同量纲）
    peripheral: list[float] = field(default_factory=list)
    effect: list[float] = field(default_factory=list)
    doses: tuple[Dose, ...] = ()

    @property
    def cmax(self) -> float:
        return max(self.central) if self.central else 0.0

    @property
    def tmax(self) -> float:
        if not self.central:
            return 0.0
        return self.times[self.central.index(self.cmax)]

    def auc(self) -> float:
        """线性梯形 AUC（到最后一个输出点）。"""
        total = 0.0
        for index in range(1, len(self.times)):
            total += ((self.central[index] + self.central[index - 1]) / 2
                      * (self.times[index] - self.times[index - 1]))
        return total


def simulate(spec: ModelSpec, regimen: Regimen) -> SimulationResult:
    spec.validate()
    regimen.validate()

    y = _initial_state(spec)
    doses = sorted(regimen.doses, key=lambda dose: dose.time)
    output_times = [regimen.t_end * index / (regimen.points - 1)
                    for index in range(int(regimen.points))]

    # 事件点：每次给药开始、每次输注结束、每个输出时刻。全部打断步长。
    stops: set[float] = {0.0}
    for dose in doses:
        stops.add(round(dose.time, 9))
        if dose.duration > 0:
            stops.add(round(dose.time + dose.duration, 9))
    stops.update(round(t, 9) for t in output_times)
    # 输注结束时刻：积分到「结束前一瞬」，避免 RK4 的最后一级落在
    # 速率已关闭的那一侧，造成一次 h/6·rate 的系统偏差
    infusion_ends = {round(dose.time + dose.duration, 9)
                     for dose in doses if dose.duration > 0}
    ordered = sorted(stops)

    result = SimulationResult(times=[], central=[], peripheral=[], effect=[], doses=doses)
    output_index = 0
    t = 0.0
    y = _apply_doses_at(spec, doses, t, y)
    _dump(result, spec, t, y)
    output_index = 1

    for stop in ordered:
        if stop <= 0:
            continue
        target = stop - 1e-9 if round(stop, 9) in infusion_ends else stop
        while t < target - 1e-12:
            step = min(_H_MAX, target - t)
            y = _rk4(spec, doses, t, y, step)
            t += step
        t = stop
        # 采样口径：先落实恰在此时刻的给药，再取值（即「给药后」浓度）。
        # 多次给药在给药时刻采样时会看到峰前值，这与临床「给药后即刻采样」一致。
        y = _apply_doses_at(spec, doses, t, y)
        while output_index < len(output_times) and abs(output_times[output_index] - stop) < 1e-9:
            _dump(result, spec, t, y)
            output_index += 1
    return result


def _initial_state(spec: ModelSpec) -> list[float]:
    # [depot, central, peripheral, effect]
    return [0.0, 0.0, 0.0, 0.0]


def _apply_doses_at(spec: ModelSpec, doses: Sequence[Dose], t: float,
                    y: list[float]) -> list[float]:
    state = list(y)
    for dose in doses:
        if abs(dose.time - t) > 1e-9 or dose.duration > 0:
            continue                      # 输注按速率给药，不在这里加药量
        if spec.route == "oral":
            state[0] += dose.amount * spec.f
        else:
            state[1] += dose.amount
    return state


def _rhs(spec: ModelSpec, doses: Sequence[Dose], t: float, y: list[float]) -> list[float]:
    depot, central, peripheral, effect = y
    k10 = spec.cl / spec.v1
    oral = spec.route == "oral"
    absorbing = oral and t >= spec.tlag - 1e-12

    d_depot = -spec.ka * depot if absorbing else 0.0
    inflow = spec.ka * depot if absorbing else 0.0
    infusion = 0.0
    for dose in doses:
        if dose.duration > 0 and dose.time - 1e-12 <= t < dose.time + dose.duration - 1e-12:
            infusion += dose.amount / dose.duration

    if spec.compartments == 2:
        flow_out = spec.q * central / spec.v1
        flow_in = spec.q * peripheral / spec.v2
    else:
        flow_out = flow_in = 0.0
    d_central = inflow + infusion - k10 * central - flow_out + flow_in
    d_peripheral = flow_out - flow_in
    d_effect = spec.ke0 * (central / spec.v1 - effect) if spec.ke0 > 0 else 0.0
    return [d_depot, d_central, d_peripheral, d_effect]


def _rk4(spec: ModelSpec, doses: Sequence[Dose], t: float, y: list[float],
         h: float) -> list[float]:
    k1 = _rhs(spec, doses, t, y)
    k2 = _rhs(spec, doses, t + h / 2, _add(y, k1, h / 2))
    k3 = _rhs(spec, doses, t + h / 2, _add(y, k2, h / 2))
    k4 = _rhs(spec, doses, t + h, _add(y, k3, h))
    return [value + h / 6 * (a + 2 * b + 2 * c + d)
            for value, a, b, c, d in zip(y, k1, k2, k3, k4)]


def _add(y: Sequence[float], k: Sequence[float], scale: float) -> list[float]:
    return [value + k_value * scale for value, k_value in zip(y, k)]


def _dump(result: SimulationResult, spec: ModelSpec, t: float, y: list[float]) -> None:
    result.times.append(round(t, 9))
    result.central.append(y[1] / spec.v1)
    result.peripheral.append(y[2] / spec.v2 if spec.compartments == 2 else 0.0)
    result.effect.append(y[3] if spec.ke0 > 0 else 0.0)


def spec_from_params(params: dict[str, Any]) -> ModelSpec:
    """接口层参数 → 模型规格。只认已知字段，避免拼错字段静默生效。"""
    allowed = set(ModelSpec.__dataclass_fields__)
    unknown = set(params) - allowed
    if unknown:
        raise ValueError(f"未知模型参数：{sorted(unknown)}（可用：{sorted(allowed)}）")
    return ModelSpec(**params)


def regimen_from_params(params: dict[str, Any]) -> Regimen:
    doses = [Dose(**item) for item in params.get("doses", ())]
    return Regimen(doses=tuple(doses), t_end=float(params.get("t_end", 24.0)),
                   points=int(params.get("points", 241)))
