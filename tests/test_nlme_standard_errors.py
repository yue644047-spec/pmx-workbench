# -*- coding: utf-8 -*-
"""NLME 标准误（W3 第一件）的验收。

判据不是「能跑出数字」，而是三条可证伪的性质：

1. **量级要对**：用与模型假设一致的模拟数据，标准误应与多次重复拟合的经验标准差同量级
   （比值落在 0.6–1.6）。只验「大于零」等于没验。
2. **样本量要对**：受试者数量翻四倍，标准误应减半（信息量与人数成正比）。
   用同一批受试者复制四份，设计完全不变，这条几乎没有随机噪声。
3. **该没有的不能有**：固定不估的参数不产生标准误，不能凑一个数出来。

注意 `omega_cl` 在核心里是**方差**（目标函数里是 eta²/ω），不是标准差。
模拟时用 `sqrt(omega)` 才是同一个假设——这一点在旧文档里写混过。
"""

from __future__ import annotations

import math
import random
import statistics

import pytest

from pmx.ana.nlme import KERNEL_ACTIVE, NlmeMultiConfig, fit_clvka
from pmx.ana.nlme_standard_errors import SeConfig, standard_errors

pytestmark = pytest.mark.skipif(not KERNEL_ACTIVE, reason="NLME 只有 C++ 内核，未构建则跳过")

CL, V, KA, DOSE = 3.0, 30.0, 1.5, 300.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]
OMEGA_VAR = 0.15


def _simulate(n: int = 12, seed: int = 7, omega_var: float = OMEGA_VAR) -> list[dict]:
    rng = random.Random(seed)
    omega_sd = math.sqrt(omega_var)
    subjects = []
    for _ in range(n):
        cl_i = CL * math.exp(rng.gauss(0.0, omega_sd))
        ke = cl_i / V
        scale = DOSE * KA / (V * (KA - ke))
        obs = [max(scale * (math.exp(-ke * t) - math.exp(-KA * t))
                   * (1 + rng.gauss(0.0, 0.08)), 0.0) for t in TIMES]
        subjects.append({"times": list(TIMES), "obs": obs, "dose": DOSE})
    return subjects


def _config(**overrides) -> NlmeMultiConfig:
    base = dict(dose=DOSE, omega_cl=OMEGA_VAR, sigma_prop=0.08)
    base.update(overrides)
    return NlmeMultiConfig(**base)


def test_三参数都拿到标准误且相对标准误可读():
    subjects = _simulate()
    result = standard_errors(subjects, _config())
    assert result.usable
    assert set(result.se) == {"CL", "V", "Ka"}
    for name in ("CL", "V", "Ka"):
        assert result.se[name] is not None and result.se[name] > 0, f"{name} 标准误非正"
        assert 0.0 < result.rse[name] < 100.0, f"{name} 相对标准误不在可读范围：{result.rse[name]}"
    assert result.subjects == 12
    # 协方差与相关系数要自洽：对角线平方根应等于对数尺度标准误
    assert result.correlation["CL"]["CL"] == pytest.approx(1.0)


def test_受试者翻四倍标准误减半():
    base = _simulate(n=12)
    four = base * 4
    small = standard_errors(base, _config(), fit=fit_clvka(base, _config()))
    large = standard_errors(four, _config(), fit=fit_clvka(four, _config()))
    for name in ("CL", "V", "Ka"):
        ratio = small.se[name] / large.se[name]
        assert 1.8 <= ratio <= 2.2, f"{name} 未按 1/√n 缩小：比值 {ratio:.2f}"


def test_固定参数不给标准误():
    subjects = _simulate()
    config = _config(estimate_v=False, init_v=V)
    result = standard_errors(subjects, config)
    assert set(result.se) == {"CL", "Ka"}
    assert "V" not in result.estimates or result.se.get("V") is None


def test_差分步长变化不改变量级():
    subjects = _simulate()
    fit = fit_clvka(subjects, _config())
    coarse = standard_errors(subjects, _config(), fit=fit, settings=SeConfig(step=0.02))
    fine = standard_errors(subjects, _config(), fit=fit, settings=SeConfig(step=0.10))
    for name in ("CL", "V", "Ka"):
        ratio = coarse.se[name] / fine.se[name]
        assert 0.85 <= ratio <= 1.15, f"{name} 对步长敏感：比值 {ratio:.3f}"


def test_步长越界显式报错():
    with pytest.raises(ValueError):
        SeConfig(step=2.0).validate()
    with pytest.raises(ValueError):
        standard_errors(_simulate(n=4), _config(), settings=SeConfig(step=1.0))


def test_标准误与重复模拟的经验标准差同量级():
    """最硬的一条：40 次独立模拟，比较估计量的经验标准差与平均标准误。

    40 次不足以把比值压得很紧，所以区间给 0.6–1.6——它拦得住数量级错误
    （例如把方差当标准差、或漏掉因子 2），拦不住 20% 的慢漂移。
    """
    config = _config()
    estimates = {"CL": [], "V": [], "Ka": []}
    errors = {"CL": [], "V": [], "Ka": []}
    for replicate in range(40):
        subjects = _simulate(n=12, seed=9000 + replicate)
        fit = fit_clvka(subjects, config)
        if not fit.all_inner_converged:
            continue
        result = standard_errors(subjects, config, fit=fit)
        if not result.usable:
            continue
        for name, value in (("CL", fit.cl), ("V", fit.v), ("Ka", fit.ka)):
            estimates[name].append(value)
            errors[name].append(result.se[name])
    assert len(estimates["CL"]) >= 30, "可用重复次数太少，判据不成立"
    for name in ("CL", "V", "Ka"):
        empirical = statistics.stdev(estimates[name])
        model = statistics.mean(errors[name])
        assert 0.6 <= empirical / model <= 1.6, (
            f"{name} 经验标准差 {empirical:.4f} 与标准误 {model:.4f} 不同量级")
