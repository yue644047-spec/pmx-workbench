# -*- coding: utf-8 -*-
"""NLME 协变量筛选（W3 第四件）：一次只加一个协变量，按 OFV 降幅排序。

要解决的事：建模师手上常有一堆候选（体重、年龄、肾功能、合并用药……），
挨个手试很慢，而且"加了 OFV 就降"不等于"值得加"——参数变多了，
要有统计判据。这里用最简单的标准做法：

- 模型：`CL_i = CL · exp(η_i) · (cov_i / 中位数)^θ`
- 与不含协变量的基准比 `ΔOFV = OFV_基准 − OFV_含协变量`
- 单自由度似然比检验：`p = erfc(sqrt(ΔOFV / 2))`，等价于 ΔOFV > 3.84 时 p < 0.05

边界（这几条不写清就会误用）：

1. **一次只加一个**（one-at-a-time）。两个相关协变量（如体重与体表面积）会互相抢显著性，
   结果只能当"候选排序"，不是最终模型。真正的选型要走逐步法或全模型比较。
2. 其他参数（V、Ka）固定在基准拟合值上，不随协变量重估——这是筛查的代价，
   不是最终模型的估计。
3. 多重比较没有自动校正：候选越多，偶然"显著"的概率越高。结果里同时给出
   Bonferroni 阈值下的判断，别只看 p < 0.05。
4. 协变量必须每个受试者都有值且为正（做比值的幂），缺失就跳过并在说明里写清。
5. θ 只在对数尺度上是线性的；极端值（|θ| > 4）视为不可信，直接判为不显著区间外。
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Any, Sequence

from .nlme import (KERNEL_ACTIVE, KERNEL_NOTE, KernelUnavailable, NlmeMultiConfig,
                   NlmeMultiFit, _build_ofv, _nelder_mead, _prepare_subjects,
                   fit_clvka)


@dataclass
class CovariateCandidate:
    name: str
    exponent: float                 # θ：CL 随 (协变量/中位数) 的幂次
    delta_ofv: float                # 基准 OFV − 含协变量 OFV，越大越好
    p_value: float
    significant: bool               # p < alpha
    significant_bonferroni: bool    # p < alpha / 候选数
    direction: str                  # 协变量越大 CL 越高 / 越低

    @property
    def summary(self) -> str:
        return (f"{self.name}: θ={self.exponent:.3f}, ΔOFV={self.delta_ofv:.2f}, "
                f"p={self.p_value:.4f}")


@dataclass
class CovariateScreenResult:
    base_ofv: float
    candidates: list[CovariateCandidate]
    n_subjects: int
    alpha: float = 0.05
    skipped: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def best(self) -> CovariateCandidate | None:
        return self.candidates[0] if self.candidates else None


def _chi2_1df_p(delta: float) -> float:
    """单自由度卡方尾概率：p = erfc(sqrt(Δ/2))。Δ 为负时按 0 处理（p=1）。"""
    if delta <= 0.0:
        return 1.0
    return math.erfc(math.sqrt(delta / 2.0))


def _candidate_values(subjects: Sequence[dict[str, Any]],
                      name: str) -> list[float] | None:
    values: list[float] = []
    for subject in subjects:
        covariates = subject.get("covariates") or {}
        if name not in covariates:
            return None
        try:
            value = float(covariates[name])
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value) or value <= 0.0:
            return None
        values.append(value)
    return values


def screen_covariates(subjects: Sequence[dict[str, Any]], config: NlmeMultiConfig, *,
                      base_fit: NlmeMultiFit | None = None,
                      names: Sequence[str] | None = None,
                      alpha: float = 0.05,
                      laplace: bool = False,
                      allow_experimental_foce: bool = False,
                      max_iter: int = 120) -> CovariateScreenResult:
    """逐个候选协变量估计幂次，按 ΔOFV 从大到小排序。"""
    if not KERNEL_ACTIVE:
        raise KernelUnavailable(KERNEL_NOTE)
    config.validate()
    if laplace and not allow_experimental_foce:
        raise PermissionError(
            "FOCE（Laplace）口径尚未与外部参考实现对照，默认拒绝执行。"
            "如确需实验，请显式传 allow_experimental_foce=True。")
    if not subjects:
        raise ValueError("没有受试者数据")

    prepared = _prepare_subjects(subjects, config.dose, config.route)
    base = base_fit or fit_clvka(prepared, config, laplace=laplace,
                                 allow_experimental_foce=allow_experimental_foce)

    # 基准模型：参数固定在基准拟合值，倍率全为 1
    fixed = NlmeMultiConfig(
        dose=config.dose, route=config.route, sigma_prop=config.sigma_prop,
        sigma_add=config.sigma_add, omega_cl=config.omega_cl, tlag=config.tlag,
        estimate_v=False, estimate_ka=False,
        init_cl=base.cl, init_v=base.v, init_ka=base.ka)
    base_ofv = _build_ofv(prepared, fixed, (), laplace=laplace, on_failure="raise")([])

    if names is None:
        names = sorted({key for subject in subjects
                        for key in (subject.get("covariates") or {})})
    if not names:
        raise ValueError("没有候选协变量：每个受试者需要 covariates 字段")

    candidates: list[CovariateCandidate] = []
    skipped: dict[str, str] = {}
    for name in names:
        values = _candidate_values(subjects, name)
        if values is None:
            skipped[name] = "有受试者缺这个协变量，或取值非正"
            continue
        reference = statistics.median(values)
        if reference <= 0:
            skipped[name] = "协变量中位数非正，无法做比值"
            continue

        def objective(theta: Sequence[float], *, _values=values, _reference=reference) -> float:
            exponent = float(theta[0])
            if abs(exponent) > 4.0:
                return 1e9
            factors = [(value / _reference) ** exponent for value in _values]
            return _build_ofv(prepared, fixed, (), laplace=laplace, on_failure="penalty",
                              cl_factors=factors)([])

        try:
            best, best_ofv, _ = _nelder_mead(objective, [0.0], step=0.1,
                                             max_iter=max_iter, tol=1e-6)
        except Exception as exc:                      # noqa: BLE001 单个候选失败不拖垮整轮
            skipped[name] = f"拟合失败：{exc}"
            continue

        exponent = float(best[0])
        if best_ofv >= 1e9 or abs(exponent) > 4.0:
            skipped[name] = "内层不收敛或幂次越界，判为不可用"
            continue
        delta = base_ofv - best_ofv
        p_value = _chi2_1df_p(delta)
        candidates.append(CovariateCandidate(
            name=name, exponent=exponent, delta_ofv=delta, p_value=p_value,
            significant=p_value < alpha,
            significant_bonferroni=p_value < alpha / max(len(names), 1),
            direction="协变量越大 CL 越高" if exponent > 0 else "协变量越大 CL 越低"))

    candidates.sort(key=lambda item: item.delta_ofv, reverse=True)
    notes = ["一次只加一个协变量（one-at-a-time）；V 与 Ka 固定在基准拟合值，不随协变量重估"]
    if len(names) > 1:
        notes.append(f"候选 {len(names)} 个：多重比较未自动校正，"
                     f"Bonferroni 阈值为 p < {alpha / len(names):.4f}")
    if skipped:
        notes.append("有候选被跳过：" + "；".join(f"{key}（{value}）" for key, value in skipped.items()))
    return CovariateScreenResult(base_ofv=base_ofv, candidates=candidates,
                                 n_subjects=len(prepared), alpha=alpha,
                                 skipped=skipped, notes=notes)
