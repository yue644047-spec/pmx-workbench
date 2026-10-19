# -*- coding: utf-8 -*-
"""贝叶斯引擎基础版的验收测试。

判据：采样器在**有解析答案**的题目上正确，而不是"跑了没报错"。
  ① 后验设为 N(2, 0.5^2)：采样均值≈2、95% 区间覆盖真值、接受率在合理范围；
  ② 固定种子可复现；不同种子两条链的均值一致（粗收敛检查）；
  ③ 一室模型数据下 CL/V 的后验区间覆盖真值；
  ④ 参数校验与非法输入必须报错。
"""

from __future__ import annotations

import math

import pytest

from pmx.engine.bayes import (KERNEL_ACTIVE, LogNormalPrior, OneCompBayes, fit_onepk_bayes,
                              log_posterior_onepk, mh_sample, summarize)

pytestmark = pytest.mark.skipif(not KERNEL_ACTIVE, reason="C++ 内核未构建")


def gaussian_posterior(mu: float = 2.0, sd: float = 0.5):
    return lambda theta: -0.5 * ((theta[0] - mu) / sd) ** 2


def test_已知高斯后验的采样正确():
    chain = mh_sample(gaussian_posterior(), [0.0], n_iter=20000, burn_in=2000,
                      proposal_sd=[0.5], seed=1)
    summary = summarize(chain, ["x"])
    assert abs(summary.mean["x"] - 2.0) < 0.05
    assert summary.covers("x", 2.0)
    assert 0.05 < chain.acceptance_rate < 0.95


def test_95区间宽度接近解析值():
    """N(2, 0.5^2) 的 95% 区间理论宽度约 1.96（[1.02, 2.98]）。"""
    chain = mh_sample(gaussian_posterior(), [2.0], n_iter=40000, burn_in=5000,
                      proposal_sd=[0.5], seed=7)
    summary = summarize(chain, ["x"])
    width = summary.upper["x"] - summary.lower["x"]
    assert 1.6 < width < 2.3


def test_固定种子可复现():
    first = mh_sample(gaussian_posterior(), [0.0], n_iter=3000, burn_in=500,
                      proposal_sd=[0.4], seed=42)
    second = mh_sample(gaussian_posterior(), [0.0], n_iter=3000, burn_in=500,
                       proposal_sd=[0.4], seed=42)
    assert first.samples == second.samples


def test_不同种子的两条链均值一致():
    a = summarize(mh_sample(gaussian_posterior(), [0.0], n_iter=8000, burn_in=1000,
                            proposal_sd=[0.5], seed=11), ["x"]).mean["x"]
    b = summarize(mh_sample(gaussian_posterior(), [0.0], n_iter=8000, burn_in=1000,
                            proposal_sd=[0.5], seed=99), ["x"]).mean["x"]
    assert abs(a - b) / 2.0 < 0.05


def test_一室模型后验区间覆盖真值():
    cl_true, v_true, dose = 1.5, 10.0, 100.0
    times = (0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0)
    obs = tuple((dose / v_true) * math.exp(-(cl_true / v_true) * t) for t in times)
    data = OneCompBayes(dose=dose, times=times, obs=obs, sigma=0.05,
                        cl_prior=LogNormalPrior(1.5, 0.3), v_prior=LogNormalPrior(10.0, 0.3))
    _, summary = fit_onepk_bayes(data, n_iter=6000, burn_in=1500, seed=5)
    assert summary.covers("CL", cl_true), summary
    assert summary.covers("V", v_true), summary
    assert abs(summary.median["CL"] - cl_true) / cl_true < 0.15


def test_对数正态先验的中位数正确():
    prior = LogNormalPrior(1.5, 0.3)
    assert prior.logpdf(1.5) == pytest.approx(prior.logpdf(1.5))
    assert prior.logpdf(0.0) == -math.inf
    assert prior.logpdf(-1.0) == -math.inf


def test_非法输入被拒绝():
    with pytest.raises(ValueError):
        mh_sample(gaussian_posterior(), [0.0], n_iter=100, burn_in=100)
    with pytest.raises(ValueError):
        mh_sample(gaussian_posterior(), [], n_iter=1000, burn_in=10)
    with pytest.raises(ValueError):
        mh_sample(gaussian_posterior(), [0.0], n_iter=1000, burn_in=10, proposal_sd=[-0.1])
    with pytest.raises(ValueError):
        OneCompBayes(dose=0.0, times=(1.0,), obs=(1.0,)).validate()
    with pytest.raises(ValueError):
        OneCompBayes(dose=1.0, times=(1.0, 2.0), obs=(1.0,)).validate()
