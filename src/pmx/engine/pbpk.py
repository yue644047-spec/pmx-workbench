# -*- coding: utf-8 -*-
"""PBPK 基础版（血流限速、灌流型多室）：最小可信实现。

设计取舍（写明，避免被当成完整 PBPK）：
- **只做血流限速（perfusion-limited）**：各组织视为充分混合的一室，组织分配系数 Kp 直接给出。
  扩散限速、转运体、肠肝循环、非线性清除都不在本版范围。
- **求解走共享内核**：优先用 C++ `pmx_core`（RK45），没有内核时用 Python 参考实现。
- **可验证的硬性质**：① 全系统质量守恒（微分方程本身要求）；
  ② 去掉组织（只有中央室 + 清除）时退化为单室解析解；③ 稳态分布容积 = V_central + Σ Kp_i·V_i。

刻意不做的事：参数估算、个体间变异、Bayes 更新（那是 PBPK 完善版与 NLME 的工作）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from . import solver as _solver


@dataclass(frozen=True)
class Tissue:
    name: str
    volume: float          # L
    blood_flow: float      # L/h
    kp: float              # 组织/血分配系数


@dataclass(frozen=True)
class PbpkParams:
    central_volume: float               # 中央室（血）容积 L
    clearance: float                    # 总清除率 L/h
    tissues: tuple[Tissue, ...] = ()
    dose: float = 1.0
    route: str = "iv"                   # iv | oral
    ka: float = 1.0                     # 口服吸收速率 1/h（简化：直接进中央室）
    f: float = 1.0

    def validate(self) -> None:
        if self.central_volume <= 0:
            raise ValueError("中央室容积必须为正")
        if self.clearance < 0:
            raise ValueError("清除率不能为负")
        if self.dose <= 0:
            raise ValueError("剂量必须为正")
        if self.route not in ("iv", "oral"):
            raise ValueError("给药途径只能是 iv 或 oral")
        for tissue in self.tissues:
            if tissue.volume <= 0 or tissue.blood_flow < 0 or tissue.kp <= 0:
                raise ValueError(f"组织 {tissue.name} 参数非法")
        if self.tissues and sum(t.blood_flow for t in self.tissues) <= 0:
            raise ValueError("组织血流总和必须为正")


def steady_state_volume(params: PbpkParams) -> float:
    """稳态分布容积：中央室 + Σ Kp·V_tissue（血流限速模型下的定义式）。"""
    return params.central_volume + sum(t.kp * t.volume for t in params.tissues)


def _build_rhs(params: PbpkParams) -> Callable[[float, list[float]], list[float]]:
    """构造 ODE 右端项。状态顺序：[中央室, 组织1, 组织2, ...]（以及口服时首位的吸收室）。

    血流限速模型：组织浓度上升速率 = Q·(C_art - C_tissue/Kp) / V_tissue
    中央室：dA/dt = 输入 - 清除 - Σ Q·(C_art - C_tissue/Kp)
    """
    tissues = params.tissues
    flows = [t.blood_flow for t in tissues]
    vols = [t.volume for t in tissues]
    kps = [t.kp for t in tissues]
    v_central = params.central_volume
    cl = params.clearance
    oral = params.route == "oral"

    def rhs(t: float, y: list[float]) -> list[float]:
        offset = 1 if oral else 0
        a_central = y[offset]
        if oral:
            a_gut = y[0]
            c_central = a_central / v_central
        else:
            a_gut = 0.0
            c_central = a_central / v_central
        out: list[float] = []
        if oral:
            absorbed = params.ka * a_gut
            out.append(-absorbed)
        # 组织交换：血流限速，组织视为一室
        net_from_central = 0.0
        tissue_terms: list[float] = []
        for index, tissue in enumerate(tissues):
            c_tissue = y[offset + 1 + index] / vols[index]
            flux = flows[index] * (c_central - c_tissue / kps[index])   # L/h * (mg/L)
            net_from_central -= flux
            tissue_terms.append(flux)
        elimination = cl * c_central
        input_rate = params.f * params.ka * a_gut if oral else 0.0
        out.append(net_from_central - elimination + input_rate)
        out.extend(tissue_terms)
        return out

    return rhs


@dataclass
class PbpkResult:
    times: list[float]
    amounts: list[list[float]]           # 每行：[中央室, 组织...]（口服含吸收室）
    tissue_names: list[str] = field(default_factory=list)

    @property
    def total_amount(self) -> float:
        return self.amounts[-1][0] + sum(self.amounts[-1][1:]) if self.amounts else 0.0

    def concentration(self, index: int = 0) -> list[float]:
        return [row[index] for row in self.amounts]


def simulate(params: PbpkParams, t_end: float, *, rtol: float = 1e-9,
             atol: float = 1e-12, dt: float = 0.1) -> PbpkResult:
    """求解 PBPK 系统。返回各室**药量**（不是浓度；浓度需除以容积）。"""
    params.validate()
    rhs = _build_rhs(params)
    oral = params.route == "oral"
    y0: list[float] = []
    if oral:
        y0.append(params.dose * params.f)
        y0.append(0.0)
    else:
        y0.append(params.dose)
    y0.extend([0.0] * len(params.tissues))

    result = _solver.rk45(rhs, y0, 0.0, t_end, rtol=rtol, atol=atol)
    times = list(result.times)
    states = [list(row) for row in result.states]
    return PbpkResult(times=times, amounts=states,
                      tissue_names=[t.name for t in params.tissues])
