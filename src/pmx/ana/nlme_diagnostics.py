# -*- coding: utf-8 -*-
"""NLME 诊断：bootstrap 置信区间与 VPC 预测检查。

为什么要有：`fit_clvka` 给的是**点估计**，而点估计回答不了两个问题——

1. 「CL 大概是 3，可它有多不确定」——没有区间，就没法判断结果能不能支撑决策；
2. 「模型的预测区间包不包得住实测」——拟合优度好不代表预测对，这是过拟合的分水岭。

两个口径都写死在这里，而不是散在脚本里：

- **bootstrap**：按受试者重抽样（case bootstrap），保留个体内的相关结构；
  每次重抽样重新拟合，取经验分位数。受试者太少（< 6）时区间会偏窄，结果里标注。
- **VPC**：从拟合值模拟（eta ~ N(0, omega_cl)，残差方差与内核一致：
  `(sigma_prop * pred)^2 + sigma_add^2`），比每个时间点上实测分位数与模拟分位数。
  这是**模型预测检查**，不是拟合优度。

已知边界（这几条要读，不然会误用区间）：

- 外层仍是 Nelder-Mead 局部搜索，bootstrap 只反映**抽样不确定性**，
  不反映局部最优带来的偏差，也**不修正估计偏差**。
- 实测口径：本模型只对 CL 设个体间变异（`omega_cl`），Ka 没有 IIV，
  在稀疏采样下 Ka 存在约 +2.5% 的系统正偏（6 次模拟均值 1.539 vs 真值 1.5）。
  因此「真值一定落在 bootstrap 区间内」并不成立，区间窄不等于无偏。
- VPC 只在「参数与变异都估得对」的前提下有意义；设定错了它应该看得出来。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Sequence

from .nlme import KERNEL_ACTIVE, KERNEL_NOTE, KernelUnavailable, NlmeMultiConfig, NlmeMultiFit, fit_clvka

# 诊断要重算很多次：不限次等于给自己留一个 CPU 后门。上限写在这里，端点与脚本共用。
MAX_BOOTSTRAP_REPLICATES = 2000
MAX_VPC_SIMULATIONS = 5000


def clamp_bootstrap_replicates(raw: int) -> int:
    return max(10, min(int(raw), MAX_BOOTSTRAP_REPLICATES))


def clamp_vpc_simulations(raw: int) -> int:
    return max(50, min(int(raw), MAX_VPC_SIMULATIONS))



@dataclass(frozen=True)
class BootstrapConfig:
    replicates: int = 200
    seed: int = 20261019
    alpha: float = 0.05              # 双侧显著性：0.05 → 95% 区间
    min_subjects: int = 6            # 少于这个数，区间偏窄，需在结果里提示

    def validate(self) -> None:
        if self.replicates < 10:
            raise ValueError("bootstrap 次数太少（至少 10 次，建议 200）")
        if not 0.0 < self.alpha < 1.0:
            raise ValueError("alpha 必须在 (0, 1) 之间")


@dataclass
class BootstrapResult:
    estimates: dict[str, float]              # 原始数据的点估计
    ci: dict[str, tuple[float, float]]       # 参数 → (下界, 上界)
    replicates: int
    n_success: int
    n_failed: int
    alpha: float
    notes: list[str] = field(default_factory=list)

    @property
    def relative_width(self) -> dict[str, float]:
        """区间宽度相对点估计的比例，用来一眼看出哪个参数最不确定。"""
        out = {}
        for name, estimate in self.estimates.items():
            low, high = self.ci[name]
            out[name] = (high - low) / estimate if estimate else float("inf")
        return out


def _percentile(values: Sequence[float], q: float) -> float:
    """线性插值分位数（q ∈ [0,1]），不依赖 numpy。"""
    if not values:
        raise ValueError("空样本无法求分位数")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = q * (len(ordered) - 1)
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[int(position)]
    weight = position - low
    return ordered[low] * (1.0 - weight) + ordered[high] * weight


def bootstrap_ci(subjects: Sequence[dict[str, Any]], config: NlmeMultiConfig, *,
                 boot: BootstrapConfig | None = None,
                 base_fit: NlmeMultiFit | None = None) -> BootstrapResult:
    """按受试者重抽样，给出参数的百分位置信区间。"""
    if not KERNEL_ACTIVE:
        raise KernelUnavailable(KERNEL_NOTE)
    settings = boot or BootstrapConfig()
    settings.validate()
    if not subjects:
        raise ValueError("没有受试者数据")

    fit = base_fit or fit_clvka(subjects, config)
    estimates = {"CL": fit.cl, "V": fit.v, "Ka": fit.ka}

    rng = random.Random(settings.seed)
    samples: dict[str, list[float]] = {"CL": [], "V": [], "Ka": []}
    failed = 0
    for _ in range(settings.replicates):
        draw = [subjects[rng.randrange(len(subjects))] for _ in range(len(subjects))]
        try:
            refit = fit_clvka(draw, config)
        except (ValueError, ZeroDivisionError, OverflowError):
            failed += 1
            continue
        if not refit.all_inner_converged or not math.isfinite(refit.ofv):
            failed += 1
            continue
        samples["CL"].append(refit.cl)
        samples["V"].append(refit.v)
        samples["Ka"].append(refit.ka)

    if not samples["CL"]:
        raise ValueError("所有 bootstrap 重抽样都未收敛，无法给出区间")

    ci = {}
    for name, values in samples.items():
        ci[name] = (_percentile(values, settings.alpha / 2.0),
                    _percentile(values, 1.0 - settings.alpha / 2.0))

    notes = [f"bootstrap {len(samples['CL'])}/{settings.replicates} 次重抽样收敛（case bootstrap）"]
    if len(subjects) < settings.min_subjects:
        notes.append(f"受试者只有 {len(subjects)} 人，区间偏窄，不宜用于正式决策")
    if failed:
        notes.append(f"{failed} 次重抽样未收敛，已从分位数中剔除")
    return BootstrapResult(estimates=estimates, ci=ci, replicates=settings.replicates,
                           n_success=len(samples["CL"]), n_failed=failed,
                           alpha=settings.alpha, notes=notes)


@dataclass(frozen=True)
class VpcConfig:
    n_sim: int = 500
    seed: int = 20261019
    n_bins: int = 0                  # 0 = 按实测时间点分组；>0 = 按时间等宽分箱
    pi: float = 0.90                 # 预测区间的名义覆盖：0.90 → 5%/95% 分位

    def validate(self) -> None:
        if self.n_sim < 50:
            raise ValueError("VPC 模拟次数太少（至少 50 次，建议 500 以上）")
        if not 0.5 < self.pi < 1.0:
            raise ValueError("预测区间覆盖率必须在 (0.5, 1.0) 之间")


@dataclass
class VpcBin:
    label: str
    n_observed: int
    observed: dict[str, float]       # p_lo / p_50 / p_hi
    simulated: dict[str, float]      # 模拟分位数的中位数
    simulated_band: dict[str, tuple[float, float]]   # 模拟分位数自身的 5%–95% 区间
    coverage: float                  # 实测落在预测区间内的比例


@dataclass
class VpcResult:
    bins: list[VpcBin]
    overall_coverage: float
    n_sim: int
    pi: float
    notes: list[str] = field(default_factory=list)


def _residual_sd(pred: float, sigma_prop: float, sigma_add: float) -> float:
    variance = (sigma_prop * pred) ** 2 + sigma_add ** 2
    return math.sqrt(max(variance, 1e-12))


def vpc(subjects: Sequence[dict[str, Any]], fit: NlmeMultiFit, config: NlmeMultiConfig, *,
        vpc_config: VpcConfig | None = None) -> VpcResult:
    """从拟合值模拟，比较实测与模拟的分位数（预测检查）。"""
    if not KERNEL_ACTIVE:
        raise KernelUnavailable(KERNEL_NOTE)
    settings = vpc_config or VpcConfig()
    settings.validate()
    if not subjects:
        raise ValueError("没有受试者数据")

    kernel = _kernel_or_raise()
    rng = random.Random(settings.seed)
    lo_q = (1.0 - settings.pi) / 2.0
    hi_q = 1.0 - lo_q

    # 时间分组：默认按实测时间点，避免引入额外的主观选择
    observed_by_time: dict[float, list[float]] = {}
    for subject in subjects:
        for t, y in zip(subject["times"], subject["obs"]):
            observed_by_time.setdefault(round(float(t), 6), []).append(float(y))
    times = sorted(observed_by_time)

    # 模拟一次，按复本保留每个时间点的三分位数：
    # 先把 500×12 个点混在一起算，会把「个体间变异」和「模拟噪声」搅成一块。
    per_replicate: list[dict[float, tuple[float, float, float]]] = []
    for _ in range(settings.n_sim):
        values: dict[float, list[float]] = {t: [] for t in times}
        for subject in subjects:
            eta = rng.gauss(0.0, config.omega_cl)
            cl_i = fit.cl * math.exp(eta)
            preds = kernel.pk_predict(subject.get("route", config.route), cl_i, fit.v,
                                      fit.ka, 1.0, config.tlag,
                                      float(subject.get("dose", config.dose)),
                                      [float(t) for t in subject["times"]])
            for t, pred in zip(subject["times"], preds):
                key = round(float(t), 6)
                if key not in values:
                    continue
                values[key].append(pred + rng.gauss(
                    0.0, _residual_sd(pred, config.sigma_prop, config.sigma_add)))
        per_replicate.append({t: (_percentile(v, lo_q), _percentile(v, 0.5),
                                  _percentile(v, hi_q))
                              for t, v in values.items() if v})

    bins: list[VpcBin] = []
    total_inside = 0
    total_points = 0
    for time in times:
        observed = observed_by_time[time]
        lows = [rep[time][0] for rep in per_replicate]
        medians = [rep[time][1] for rep in per_replicate]
        highs = [rep[time][2] for rep in per_replicate]
        pi_lo = _percentile(lows, 0.05)
        pi_hi = _percentile(highs, 0.95)
        inside = sum(1 for y in observed if pi_lo <= y <= pi_hi)
        total_inside += inside
        total_points += len(observed)
        bins.append(VpcBin(
            label=f"{time:g}", n_observed=len(observed),
            observed={"p_lo": _percentile(observed, lo_q),
                      "p_50": _percentile(observed, 0.5),
                      "p_hi": _percentile(observed, hi_q)},
            simulated={"p_lo": _percentile(lows, 0.5),
                       "p_50": _percentile(medians, 0.5),
                       "p_hi": _percentile(highs, 0.5)},
            simulated_band={"p_lo": (pi_lo, pi_hi),
                            "p_50": (_percentile(medians, 0.05),
                                     _percentile(medians, 0.95))},
            coverage=inside / len(observed)))

    if not bins:
        raise ValueError("没有可用于 VPC 的时间点")
    notes = [f"VPC 用 {settings.n_sim} 次模拟、名义 {settings.pi:.0%} 预测区间",
             "实测点在区间外的比例明显偏高，说明模型低估了变异或均值有偏"]
    return VpcResult(bins=bins, overall_coverage=total_inside / total_points,
                     n_sim=settings.n_sim, pi=settings.pi, notes=notes)


def _kernel_or_raise():
    from . import nlme as nlme_module

    kernel = getattr(nlme_module, "_kernel", None)
    if kernel is None:
        raise KernelUnavailable(KERNEL_NOTE)
    return kernel
