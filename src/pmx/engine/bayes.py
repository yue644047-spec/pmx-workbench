# -*- coding: utf-8 -*-
"""贝叶斯引擎基础版：随机游走 Metropolis–Hastings 采样。

范围与取舍（写明边界）：
- 只做**随机游走 MH**：不做 NUTS/HMC、不做变分推断、不做多链并行收敛诊断（R-hat 由调用方算）。
- 似然用比例残差、参数用对数正态先验；预测走 C++ 内核（`pmx_core.pk_predict`）。
- 验收靠**有解析答案的题目**：把后验设成已知高斯，检查采样均值/分位数是否落在解析值附近；
  以及"数据多时后验收敛到真值"这类可证伪的性质。

刻意不做：分层先验、模型比较（WAIC/LOO）、个体间变异的完整 NLME 贝叶斯（那是后续工作）。
"""

from __future__ import annotations

import math
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

_BUILD_DIR = Path(__file__).resolve().parents[3] / "engines" / "core" / "build"


def _load_kernel():
    try:
        import pmx_core  # type: ignore

        return pmx_core
    except ImportError:
        pass
    if _BUILD_DIR.exists() and str(_BUILD_DIR) not in sys.path:
        sys.path.insert(0, str(_BUILD_DIR))
        try:
            import pmx_core  # type: ignore

            return pmx_core
        except ImportError:
            return None


_kernel = _load_kernel()
KERNEL_ACTIVE = _kernel is not None


@dataclass(frozen=True)
class LogNormalPrior:
    """对数正态先验：median 与 cv（变异系数）描述，符合 PK 参数的惯例表达。"""

    median: float
    cv: float

    def logpdf(self, value: float) -> float:
        if value <= 0:
            return -math.inf
        sigma = math.sqrt(math.log1p(self.cv ** 2))
        mu = math.log(self.median)
        return -0.5 * ((math.log(value) - mu) / sigma) ** 2 - math.log(value * sigma)


@dataclass
class Chain:
    samples: list[tuple[float, ...]]
    accepted: int
    iterations: int

    @property
    def acceptance_rate(self) -> float:
        return self.accepted / max(self.iterations, 1)

    def column(self, index: int) -> list[float]:
        return [sample[index] for sample in self.samples]


def mh_sample(log_posterior: Callable[[Sequence[float]], float],
              initial: Sequence[float], *, n_iter: int = 5000, burn_in: int = 1000,
              proposal_sd: Sequence[float] | None = None,
              seed: int | None = None) -> Chain:
    """随机游走高维 Metropolis–Hastings（对称提议）。"""
    if n_iter <= burn_in:
        raise ValueError("迭代次数必须大于预热期")
    dims = len(initial)
    if dims == 0:
        raise ValueError("至少需要一个参数")
    steps = list(proposal_sd) if proposal_sd else [0.1] * dims
    if len(steps) != dims or any(step <= 0 for step in steps):
        raise ValueError("提议标准差必须与参数维数一致且为正")

    rng = random.Random(seed)
    current = list(initial)
    current_lp = log_posterior(current)
    samples: list[tuple[float, ...]] = []
    accepted = 0
    for index in range(n_iter):
        proposal = [current[d] + rng.gauss(0.0, steps[d]) for d in range(dims)]
        proposal_lp = log_posterior(proposal)
        log_ratio = proposal_lp - current_lp
        if log_ratio >= 0.0 or rng.random() < math.exp(max(log_ratio, -700.0)):
            current, current_lp = proposal, proposal_lp
            if index >= burn_in:
                accepted += 1
        if index >= burn_in:
            samples.append(tuple(current))
    return Chain(samples=samples, accepted=accepted, iterations=n_iter - burn_in)


@dataclass
class PosteriorSummary:
    names: list[str]
    mean: dict[str, float]
    median: dict[str, float]
    lower: dict[str, float]          # 2.5%
    upper: dict[str, float]          # 97.5%
    acceptance_rate: float = 0.0

    def covers(self, name: str, value: float) -> bool:
        return self.lower[name] <= value <= self.upper[name]


def summarize(chain: Chain, names: Sequence[str]) -> PosteriorSummary:
    if not chain.samples:
        raise ValueError("链为空")
    rows = len(chain.samples)

    def quantile(values: list[float], q: float) -> float:
        ordered = sorted(values)
        position = q * (len(ordered) - 1)
        low = int(math.floor(position))
        high = min(low + 1, len(ordered) - 1)
        weight = position - low
        return ordered[low] * (1 - weight) + ordered[high] * weight

    result: dict[str, dict[str, float]] = {}
    for index, name in enumerate(names):
        values = chain.column(index)
        result[name] = {"mean": sum(values) / rows, "median": quantile(values, 0.5),
                        "lower": quantile(values, 0.025), "upper": quantile(values, 0.975)}
    return PosteriorSummary(names=list(names),
                            mean={k: v["mean"] for k, v in result.items()},
                            median={k: v["median"] for k, v in result.items()},
                            lower={k: v["lower"] for k, v in result.items()},
                            upper={k: v["upper"] for k, v in result.items()},
                            acceptance_rate=chain.acceptance_rate)


@dataclass(frozen=True)
class OneCompBayes:
    dose: float
    times: tuple[float, ...]
    obs: tuple[float, ...]
    cl_prior: LogNormalPrior = LogNormalPrior(1.5, 0.3)
    v_prior: LogNormalPrior = LogNormalPrior(10.0, 0.3)
    sigma: float = 0.10                       # 比例残差（固定，不做联合估计）
    route: str = "iv"

    def validate(self) -> None:
        if self.dose <= 0:
            raise ValueError("剂量必须为正")
        if len(self.times) != len(self.obs) or not self.times:
            raise ValueError("时间与观测必须等长且非空")
        if self.sigma <= 0:
            raise ValueError("残差标准差必须为正")
        if self.route not in ("iv", "oral"):
            raise ValueError("给药途径只能是 iv 或 oral")


def log_posterior_onepk(data: OneCompBayes) -> Callable[[Sequence[float]], float]:
    """CL、V 的联合对数后验（比例残差的对数似然 + 对数正态先验）。"""
    if not KERNEL_ACTIVE:
        raise RuntimeError("未找到 C++ 内核：贝叶斯引擎的预测依赖 pmx_core")
    data.validate()
    times = list(data.times)

    def log_posterior(theta: Sequence[float]) -> float:
        cl, v = theta[0], theta[1]
        if cl <= 0 or v <= 0:
            return -math.inf
        preds = _kernel.pk_predict(data.route, cl, v, dose=data.dose, times=times)
        total = 0.0
        for prediction, observed in zip(preds, data.obs):
            if prediction <= 0:
                total += -0.5 * ((observed - prediction) / (data.sigma * 1e-6)) ** 2
                continue
            scale = data.sigma * prediction
            total += -0.5 * ((observed - prediction) / scale) ** 2 - math.log(scale)
        return total + data.cl_prior.logpdf(cl) + data.v_prior.logpdf(v)

    return log_posterior


def fit_onepk_bayes(data: OneCompBayes, *, n_iter: int = 8000, burn_in: int = 2000,
                    proposal_sd: Sequence[float] = (0.05, 0.05),
                    seed: int | None = None) -> tuple[Chain, PosteriorSummary]:
    """一室模型 CL/V 的贝叶斯估计（其余参数固定）。"""
    chain = mh_sample(log_posterior_onepk(data), [data.cl_prior.median, data.v_prior.median],
                      n_iter=n_iter, burn_in=burn_in, proposal_sd=proposal_sd, seed=seed)
    return chain, summarize(chain, ["CL", "V"])
