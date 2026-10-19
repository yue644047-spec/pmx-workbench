# -*- coding: utf-8 -*-
"""PBBM 基础版（生理药代动力学-生物药剂学模型）：口服吸收的最小可信实现。

范围（写明边界，避免被当成完整 PBBM）：
- 胃肠道分三段：胃（停滞）、小肠（溶出 + 吸收）、结肠（转运后段）；
- 固体 → 溶解（Noyes–Whitney 型，表面积随剩余固体 2/3 次方缩小）；
- 过饱和析出（浓度超溶解度时按一阶速率析出）；
- 跨膜吸收按渗透系数 × 有效表面积（**不**做转运体/外排）；
- 肝首过用 well-stirred 模型估提取率，未吸收部分按转运排出（相当于 Fa 损失）。

刻意不做：粒径分布、食物效应、pH 依赖溶解度、转运体动力学、肠肝循环、参数估算与个体间变异。

可验证的硬性质（测试用）：
  ① 零清除 + 零转运排出时**全系统质量守恒**；
  ② 完全溶解 + 高渗透 + 无转运排出时 Fa → 1；
  ③ 溶解度受限时**剂量越大 Fa 越低**（剂量数效应，PBBM 的核心机理）；
  ④ 渗透系数为 0 时 Fa = 0。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import solver as _solver


@dataclass(frozen=True)
class Segment:
    name: str
    volume: float          # L
    transit: float         # 1/h，向下一段的转运速率
    surface: float         # 有效吸收表面积（相对值，无量纲）


@dataclass(frozen=True)
class PbmmParams:
    dose: float
    solubility: float              # mg/L
    dissolution_rate: float        # 1/h（按剩余固体的 2/3 次方缩放）
    precipitation_rate: float      # 1/h
    permeability: float            # L/h per 表面积单位
    clearance: float               # 系统清除率 L/h
    central_volume: float          # L
    hepatic_blood_flow: float = 90.0     # L/h
    hepatic_clint: float = 0.0           # 内在清除 L/h
    fu_blood: float = 1.0
    segments: tuple[Segment, ...] = (
        Segment("stomach", 0.25, 1.0, 0.1),
        Segment("small_intestine", 0.5, 2.0, 1.0),
        Segment("colon", 0.5, 0.5, 0.3),
    )

    def validate(self) -> None:
        if self.dose <= 0:
            raise ValueError("剂量必须为正")
        if self.solubility <= 0:
            raise ValueError("溶解度必须为正")
        if self.dissolution_rate < 0 or self.precipitation_rate < 0:
            raise ValueError("溶出/析出速率不能为负")
        if self.permeability < 0:
            raise ValueError("渗透系数不能为负")
        if self.clearance < 0:
            raise ValueError("清除率不能为负")
        if self.central_volume <= 0:
            raise ValueError("中央室容积必须为正")
        if not self.segments:
            raise ValueError("至少需要一段胃肠道")
        for segment in self.segments:
            if segment.volume <= 0 or segment.transit < 0 or segment.surface < 0:
                raise ValueError(f"肠段 {segment.name} 参数非法")


def hepatic_extraction(params: PbmmParams) -> float:
    """well-stirred 肝提取率 E = fu·CLint / (Q + fu·CLint)。"""
    numerator = params.fu_blood * params.hepatic_clint
    denominator = params.hepatic_blood_flow + numerator
    return 0.0 if denominator <= 0 else numerator / denominator


def _build_rhs(params: PbmmParams):
    """构造右端项。状态：[每段 固体, 溶解]..., [中央室药量], [损失汇]。

    写法约束：**每一份离开某室的质量，必须在同一函数里显式加到另一室或损失汇**。
    这样"所有状态导数之和 = 0"是结构性成立的，不依赖调试去凑。
    """
    n = len(params.segments)
    solid_i = lambda seg: 2 * seg          # noqa: E731
    dissolved_i = lambda seg: 2 * seg + 1  # noqa: E731
    central_i = 2 * n
    discharged_i = 2 * n + 1    # 未吸收就被排出（不计入 Fa）
    eliminated_i = 2 * n + 2    # 首过损失 + 系统清除
    extraction = hepatic_extraction(params)
    survival = 1.0 - extraction

    def rhs(t: float, y: list[float]) -> list[float]:
        out = [0.0] * (eliminated_i + 1)
        c_central = y[central_i] / params.central_volume
        absorbed_total = 0.0
        for seg, segment in enumerate(params.segments):
            solid = y[solid_i(seg)]
            dissolved = y[dissolved_i(seg)]
            conc = dissolved / segment.volume

            # 1) 溶出：固体 -> 溶解（不超过固体存量）
            diss = 0.0
            if solid > 0.0 and conc < params.solubility:
                diss = min(params.dissolution_rate * solid ** (2.0 / 3.0)
                           * (params.solubility - conc), solid)
            # 2) 析出：溶解 -> 固体（不超过溶解存量）
            precip = 0.0
            if conc > params.solubility:
                precip = min(params.precipitation_rate * (conc - params.solubility)
                             * segment.volume, dissolved + diss)
            # 3) 吸收：溶解 -> 体循环（不超过溶解存量）
            absorbed = min(params.permeability * segment.surface * conc, dissolved + diss)

            solid_left = solid - diss + precip
            dissolved_left = dissolved + diss - precip - absorbed
            # 4) 转运：两态按同速率前移（不超过各自存量）
            transit_solid = max(min(segment.transit * solid_left, solid_left), 0.0)
            transit_dissolved = max(min(segment.transit * dissolved_left, dissolved_left), 0.0)

            out[solid_i(seg)] += -diss + precip - transit_solid
            out[dissolved_i(seg)] += diss - precip - absorbed - transit_dissolved

            if seg + 1 < n:
                out[solid_i(seg + 1)] += transit_solid
                out[dissolved_i(seg + 1)] += transit_dissolved
            else:
                out[discharged_i] += transit_solid + transit_dissolved   # 末段排出
            absorbed_total += absorbed

        out[central_i] += absorbed_total * survival - params.clearance * c_central
        out[eliminated_i] += absorbed_total * (1.0 - survival) + params.clearance * c_central
        return out

    return rhs


@dataclass
class PbmmResult:
    times: list[float]
    states: list[list[float]]
    segment_names: list[str] = field(default_factory=list)

    @property
    def central(self) -> list[float]:
        return [row[-3] for row in self.states]

    @property
    def discharged(self) -> list[float]:
        return [row[-2] for row in self.states]

    @property
    def eliminated(self) -> list[float]:
        return [row[-1] for row in self.states]

    def total_accounted(self, index: int) -> float:
        """系统内（含各段与中央室）+ 损失汇，应恒等于剂量。"""
        row = self.states[index]
        return sum(row[:-1]) + row[-1]

    def fraction_absorbed(self) -> float:
        """已吸收占剂量的比例。

        定义：**真正跨过肠壁进入体循环（含随后被首过或清除掉的）**占剂量的比例，
        因此分子 = 剂量 - 肠段残留 - 被排出的部分。分开记「排出」与「消除」正是为了
        让这个定义可算——早先把两者混在一个汇里时，未吸收的药被误算成了吸收。
        """
        if not self.states:
            return 0.0
        dose = sum(self.states[0])
        gut_residual = sum(self.states[-1][:2 * self.segment_names.__len__()])
        return (dose - gut_residual - self.discharged[-1]) / max(dose, 1e-300)

    def total_in_system(self, index: int) -> float:
        return sum(self.states[index])


def simulate(params: PbmmParams, t_end: float, *, rtol: float = 1e-9,
             atol: float = 1e-12) -> PbmmResult:
    params.validate()
    rhs = _build_rhs(params)
    y0 = [0.0] * (2 * len(params.segments) + 3)
    y0[0] = params.dose                # 起始全部在胃里的固体
    result = _solver.rk45(rhs, y0, 0.0, t_end, rtol=rtol, atol=atol)
    return PbmmResult(times=list(result.times),
                      states=[list(row) for row in result.states],
                      segment_names=[s.name for s in params.segments])
