# -*- coding: utf-8 -*-
"""QSP 基础版：靶点介导的药物处置（TMDD）+ 下游生物标志物级联。

为什么选这个骨架：它是 QSP 里最常见、也最容易被误做的机制——药物不只是被清除，
还会被靶点"吸走"。做对一个 TMDD 比堆十个没有验证的机制有价值得多（原文如此：价值）。

模型（单室、well-stirred，状态用**药量/物质量**而非浓度）：
  D'  = -kon*D*R/V + koff*C - kd*D + 给药
  C'  = +kon*D*R/V - koff*C - kint*C
  R'  = +ksyn - kdeg*R - kon*D*R/V + koff*C
  B'  = +kprod*(1 + E*C/(C+EC50)) - kdegB*B
  汇总：sink' = kd*D + kint*C + kdeg*R + kdegB*B   （消除与降解全部记账）

可验证的硬性质：
  ① 总账守恒：D + C + R 的变化只能来自给药、合成（ksyn）与 sink（清除/降解/内化）；
  ② 无药稳态：R = ksyn/kdeg，B = kprod/kdegB（平衡条件可解析核对）；
  ③ 结合平衡：关掉 kd/kint/kdeg 后，C/(D*R/V) 收敛到 1/Kd（Kd = koff/kon）；
  ④ 剂量升高 → 结合物占比升高、游离药占比下降（靶点介导的方向性）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import solver as _solver


@dataclass(frozen=True)
class QspParams:
    volume: float = 3.0            # L
    kon: float = 0.1               # 1/(h·nM) 级别的结合速率（用量纲一致的单位）
    koff: float = 0.01             # 1/h
    kint: float = 0.05             # 复合物内化 1/h
    kd: float = 0.02               # 游离药清除 1/h
    ksyn: float = 1.0              # 靶点合成 nM/h
    kdeg: float = 0.1              # 靶点降解 1/h
    kprod: float = 1.0             # 生物标志物基础生成
    kdegB: float = 0.2             # 生物标志物降解 1/h
    ec50: float = 10.0             # 效应半饱和浓度
    effect: float = 2.0            # 最大效应倍数（相对基础生成）
    dose: float = 0.0              # 初始药量（iv bolus）
    kd_units: str = "nM"           # 仅用于提示，不参与计算
    # 降解为 0（无周转）时稳态式不可用，此时必须显式给初值；None 表示用稳态式
    receptor_initial: float | None = None
    biomarker_initial: float | None = None

    def validate(self) -> None:
        if self.volume <= 0:
            raise ValueError("分布容积必须为正")
        for name in ("kon", "koff", "kint", "kd", "ksyn", "kdeg", "kprod", "kdegB",
                     "ec50", "effect"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} 不能为负")
        if self.kon <= 0 or self.koff <= 0:
            raise ValueError("结合速率与解离速率必须为正")
        if self.kdeg == 0 and self.receptor_initial is None:
            raise ValueError("靶点降解为 0 时必须显式给 receptor_initial")
        if self.kdegB == 0 and self.biomarker_initial is None:
            raise ValueError("生物标志物降解为 0 时必须显式给 biomarker_initial")
        if self.receptor_initial is not None and self.receptor_initial < 0:
            raise ValueError("受体初值不能为负")
        if self.biomarker_initial is not None and self.biomarker_initial < 0:
            raise ValueError("生物标志物初值不能为负")
        if self.ec50 <= 0:
            raise ValueError("EC50 必须为正")

    @property
    def kd_affinity(self) -> float:
        """平衡解离常数 Kd = koff / kon。"""
        return self.koff / self.kon

    @property
    def receptor_steady_state(self) -> float:
        """无药稳态；降解为 0 时返回显式初值（没有稳态可算）。"""
        if self.kdeg > 0:
            return self.ksyn / self.kdeg
        return float(self.receptor_initial or 0.0)

    @property
    def biomarker_baseline(self) -> float:
        if self.kdegB > 0:
            return self.kprod / self.kdegB
        return float(self.biomarker_initial or 0.0)


def _build_rhs(params: QspParams):
    """状态：[游离药 D, 复合物 C, 游离靶点 R, 生物标志物 B, 汇 sink]。"""
    v = params.volume

    def rhs(t: float, y: list[float]) -> list[float]:
        drug, complex_, receptor, biomarker = y[0], y[1], y[2], y[3]
        binding = params.kon * (drug / v) * receptor
        unbinding = params.koff * complex_
        internalized = params.kint * complex_
        cleared = params.kd * drug
        degraded_receptor = params.kdeg * receptor
        degraded_biomarker = params.kdegB * biomarker
        stimulus = 1.0 + params.effect * complex_ / (complex_ + params.ec50)
        produced = params.kprod * stimulus

        d_drug = -binding + unbinding - cleared
        d_complex = binding - unbinding - internalized
        d_receptor = params.ksyn - degraded_receptor - binding + unbinding
        d_biomarker = produced - degraded_biomarker
        d_sink = cleared + internalized + degraded_receptor + degraded_biomarker
        return [d_drug, d_complex, d_receptor, d_biomarker, d_sink]

    return rhs


@dataclass
class QspResult:
    times: list[float]
    states: list[list[float]]

    @property
    def drug(self) -> list[float]:
        return [row[0] for row in self.states]

    @property
    def complex(self) -> list[float]:
        return [row[1] for row in self.states]

    @property
    def receptor(self) -> list[float]:
        return [row[2] for row in self.states]

    @property
    def biomarker(self) -> list[float]:
        return [row[3] for row in self.states]

    @property
    def sink(self) -> list[float]:
        return [row[4] for row in self.states]


def simulate(params: QspParams, t_end: float, *, rtol: float = 1e-9,
             atol: float = 1e-12) -> QspResult:
    """求解 QSP 系统。初始靶点与生物标志物取无药稳态，药物按 dose 给入。"""
    params.validate()
    rhs = _build_rhs(params)
    y0 = [params.dose, 0.0, params.receptor_steady_state, params.biomarker_baseline, 0.0]
    result = _solver.rk45(rhs, y0, 0.0, t_end, rtol=rtol, atol=atol)
    return QspResult(times=list(result.times), states=[list(row) for row in result.states])
