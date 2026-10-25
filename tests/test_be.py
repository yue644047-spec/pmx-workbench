# -*- coding: utf-8 -*-
"""生物等效性统计（W4 第一件）的验收。

判据：

1. t 分布分位数要对得上查表值（这是整个区间的地基，错了后面全错）。
2. 交叉设计的区间要能用手算公式复算出来，而不是「跑出来一个数」。
3. 等效/不等效的判定要按 90% 区间是否整段落在 80%–125% 内，不能按点估计看。
4. TOST 的 p 值与区间判定方向一致（等效时 p 小）。
"""

from __future__ import annotations

import math
import random
import statistics

import pytest

from pmx.ana.be import BeConfig, analyse, t_cdf, t_quantile


def test_t分布分位数与查表值一致():
    assert t_quantile(0.95, 10) == pytest.approx(1.812461, abs=1e-5)
    assert t_quantile(0.95, 30) == pytest.approx(1.697261, abs=1e-5)
    assert t_quantile(0.95, 1) == pytest.approx(6.313752, abs=1e-4)
    assert t_quantile(0.975, 12) == pytest.approx(2.178813, abs=1e-5)
    assert t_cdf(0.0, 7) == pytest.approx(0.5)


def test_交叉设计的区间可以用手算公式复算():
    test = [10.0, 11.0, 12.0, 13.0, 12.5, 9.5]
    ref = [10.0, 10.0, 11.0, 12.0, 11.5, 9.0]
    differences = [math.log(a) - math.log(b) for a, b in zip(test, ref)]
    n = len(differences)
    mean = statistics.mean(differences)
    se = statistics.stdev(differences) / math.sqrt(n)
    critical = t_quantile(0.95, n - 1)
    expected = (math.exp(mean - critical * se), math.exp(mean + critical * se))

    metric = analyse({"AUC": (test, ref)}).metrics[0]
    assert metric.n == n
    assert metric.ratio == pytest.approx(math.exp(mean))
    assert metric.ci[0] == pytest.approx(expected[0], rel=1e-9)
    assert metric.ci[1] == pytest.approx(expected[1], rel=1e-9)


def test_真实比值接近1时判为等效且TOST显著():
    rng = random.Random(20261025)
    test = [10.0 * math.exp(rng.gauss(0.0, 0.04)) for _ in range(24)]
    ref = [10.0 * math.exp(rng.gauss(0.0, 0.04)) for _ in range(24)]
    metric = analyse({"AUC": (test, ref)}).metrics[0]
    assert metric.equivalent is True
    assert metric.tost_p < 0.05
    assert metric.ci[0] >= 0.80 and metric.ci[1] <= 1.25


def test_比值明显偏离时判为不等效():
    rng = random.Random(7)
    test = [7.0 * math.exp(rng.gauss(0.0, 0.05)) for _ in range(24)]
    ref = [10.0 * math.exp(rng.gauss(0.0, 0.05)) for _ in range(24)]
    metric = analyse({"AUC": (test, ref)}).metrics[0]
    assert metric.equivalent is False
    assert metric.ci[1] < 1.0 or metric.ci[0] > 1.25


def test_区间跨出等效限但点估计在限内时仍判不等效():
    """点估计 0.95 看着没问题，但样本少、波动大 → 区间越界 → 不能判等效。"""
    test = [6.0, 13.0, 8.0, 12.0, 7.0, 11.0]
    ref = [10.0, 10.0, 10.0, 10.0, 10.0, 10.0]
    metric = analyse({"AUC": (test, ref)}).metrics[0]
    assert metric.ratio < 1.25
    assert metric.equivalent is False


def test_平行设计用Welch公式():
    test = [10.0, 10.5, 9.8, 11.0, 10.2, 9.9]
    ref = [10.0, 9.7, 10.3, 9.9, 10.1, 10.4]
    logged_t = [math.log(value) for value in test]
    logged_r = [math.log(value) for value in ref]
    n1, n2 = len(logged_t), len(logged_r)
    v1, v2 = statistics.variance(logged_t), statistics.variance(logged_r)
    diff = statistics.mean(logged_t) - statistics.mean(logged_r)
    se = math.sqrt(v1 / n1 + v2 / n2)
    df = (v1 / n1 + v2 / n2) ** 2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
    critical = t_quantile(0.95, df)

    metric = analyse({"AUC": (test, ref)},
                     config=BeConfig(design="parallel")).metrics[0]
    assert metric.ratio == pytest.approx(math.exp(diff))
    assert metric.ci[0] == pytest.approx(math.exp(diff - critical * se), rel=1e-9)
    assert metric.ci[1] == pytest.approx(math.exp(diff + critical * se), rel=1e-9)


def test_多个指标逐个判定():
    rng = random.Random(3)
    good = ([10.0 * math.exp(rng.gauss(0, 0.03)) for _ in range(12)],
            [10.0 * math.exp(rng.gauss(0, 0.03)) for _ in range(12)])
    shifted = ([6.5 * math.exp(rng.gauss(0, 0.03)) for _ in range(12)],
               [10.0 * math.exp(rng.gauss(0, 0.03)) for _ in range(12)])
    result = analyse({"AUC": good, "Cmax": shifted})
    assert result.all_equivalent is False
    assert any("不等效" in note for note in result.notes)
    assert len(result.metrics) == 2


def test_方差分析版能剥离周期效应():
    """构造：真实处理效应 0.95，周期效应 1.10。

    成对均值法（不看序列）会被周期效应带偏；方差分析版应该把处理效应还原成 0.95。
    """
    theta, period = math.log(0.95), math.log(1.10)
    sequences = ["TR", "TR", "TR", "RT", "RT", "RT"]
    ratios = [theta + period if s == "TR" else theta - period for s in sequences]
    test = [10.0 * math.exp(r) for r in ratios]
    ref = [10.0] * len(ratios)
    result = analyse({"AUC": (test, ref)}, config=BeConfig(design="crossover_anova"),
                     sequences={"AUC": sequences})
    metric = result.metrics[0]
    assert metric.ratio == pytest.approx(0.95, rel=1e-9)
    assert metric.period_ratio == pytest.approx(1.10, rel=1e-9)
    assert metric.residual_df == len(sequences) - 2


def test_方差分析版区间可手算复算():
    sequences = ["TR", "TR", "RT", "RT", "TR", "RT"]
    test = [10.2, 9.4, 10.6, 9.1, 11.0, 8.8]
    ref = [10.0, 10.1, 9.9, 9.8, 10.0, 9.2]
    result = analyse({"AUC": (test, ref)}, config=BeConfig(design="crossover_anova"),
                     sequences={"AUC": sequences})
    metric = result.metrics[0]

    diffs = [math.log(a) - math.log(b) for a, b in zip(test, ref)]
    tr = [d for d, s in zip(diffs, sequences) if s == "TR"]
    rt = [d for d, s in zip(diffs, sequences) if s == "RT"]
    n1, n2 = len(tr), len(rt)
    df = n1 + n2 - 2
    pooled = ((n1 - 1) * statistics.variance(tr) + (n2 - 1) * statistics.variance(rt)) / df
    theta = (statistics.mean(tr) + statistics.mean(rt)) / 2
    se = math.sqrt(pooled * (1 / n1 + 1 / n2) / 4)
    critical = t_quantile(0.95, df)
    assert metric.ratio == pytest.approx(math.exp(theta))
    assert metric.ci[0] == pytest.approx(math.exp(theta - critical * se), rel=1e-9)
    assert metric.ci[1] == pytest.approx(math.exp(theta + critical * se), rel=1e-9)


def test_方差分析版需要合法序列标记():
    body = {"AUC": ([10.0, 10.1, 10.2, 9.9, 10.3, 9.8], [10.0] * 6)}
    with pytest.raises(ValueError):
        analyse(body, config=BeConfig(design="crossover_anova"))
    with pytest.raises(ValueError):
        analyse(body, config=BeConfig(design="crossover_anova"),
                sequences={"AUC": ["TR"] * 6})
    with pytest.raises(ValueError):
        analyse(body, config=BeConfig(design="crossover_anova"),
                sequences={"AUC": ["XX", "TR", "RT", "TR", "RT", "TR"]})
    with pytest.raises(ValueError):
        analyse(body, config=BeConfig(design="crossover_anova"),
                sequences={"AUC": ["TR", "TR", "TR", "RT", "RT"]})


def test_非正数与长度不一致被拒绝():
    with pytest.raises(ValueError):
        analyse({"AUC": ([10.0, 0.0, 9.0], [10.0, 10.0, 10.0])})
    with pytest.raises(ValueError):
        analyse({"AUC": ([10.0, 9.0], [10.0, 10.0, 10.0])})
    with pytest.raises(ValueError):
        analyse({"AUC": ([10.0], [10.0])})


def test_等效限配置非法时被拒绝():
    with pytest.raises(ValueError):
        BeConfig(lower=1.2, upper=1.1).validate()
    with pytest.raises(ValueError):
        BeConfig(design="crossover2").validate()
