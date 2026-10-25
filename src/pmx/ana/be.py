# -*- coding: utf-8 -*-
"""生物等效性（BE）统计：W4 的第一件。

为什么要有：NCA 只回答「每个受试者的 AUC/Cmax 是多少」，BE 要回答的是
「换了制剂之后，暴露的平均水平有没有跑出 80%–125%」。后者是审评结论，
不能靠人眼看着两组均值差不多就算等效。

做法（2×2 交叉的标准做法，也是最常见的情形）：

1. 取每人的同一种指标（AUC、Cmax），成对做对数比 `d_i = ln(试验) − ln(参照)`；
2. 几何均值比 = `exp(mean d)`；
3. **90% 置信区间** = `exp(mean d ± t(0.95, n−1)·sd/√n)`；
4. 判定：区间整体落在 80.00%–125.00% 内才算等效；
5. 同时给 TOST（两个单侧检验）的 p 值，避免只报区间不给判据。

平行设计（两組独立受试者）用 Welch 近似：不要求两组人数或方差相同。

边界（这几条不写清就无法被审计）：

1. **只做统计学判定，不做制剂学判断**。模型假设（对数正态、无序列/周期效应）
   没有检验；真实 2×2 交叉的方差分析版本（含 period、sequence 项）这里没做。
2. 缺失配对直接丢弃并计数，不插补。
3. 区间取 90%（对应 α=0.10 的双单侧），上下限默认 80.00/125.00，按需可改。
4. Cmax 的生物等效性本身在监管上就有争议，工具只给数字，不给政策。
5. 样本量很小（n < 6）时区间会宽得没有信息量，结果里会提示。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence

T_LOWER = 0.80
T_UPPER = 1.25


# ---------------- 学生 t 分布（不引 scipy） ----------------

def _betacf(a: float, b: float, x: float) -> float:
    """正则化不完全 Beta 函数的连分式部分（Numerical Recipes 6.4）。"""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, 200):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-12:
            break
    return h


def _betai(a: float, b: float, x: float) -> float:
    """正则化不完全 Beta 函数 I_x(a, b)。"""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                     + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_cdf(t: float, df: float) -> float:
    """学生 t 的累积分布。df 非整数（Welch）也支持。"""
    if df <= 0:
        raise ValueError("自由度必须为正")
    x = df / (df + t * t)
    tail = 0.5 * _betai(df / 2.0, 0.5, x)
    return 1.0 - tail if t >= 0 else tail


def t_quantile(p: float, df: float) -> float:
    """分位数：二分反解 t_cdf。p ∈ (0, 1)。"""
    if not 0.0 < p < 1.0:
        raise ValueError("概率必须落在 0 与 1 之间")
    if df <= 0:
        raise ValueError("自由度必须为正")
    low, high = -100.0, 100.0
    for _ in range(200):
        middle = (low + high) / 2.0
        if t_cdf(middle, df) < p:
            low = middle
        else:
            high = middle
        if high - low < 1e-10:
            break
    return (low + high) / 2.0


# ---------------- BE 计算 ----------------

@dataclass
class BeConfig:
    design: str = "crossover"        # "crossover" | "crossover_anova" | "parallel"
    alpha: float = 0.10              # 90% 置信区间
    lower: float = T_LOWER
    upper: float = T_UPPER

    def validate(self) -> None:
        if self.design not in ("crossover", "crossover_anova", "parallel"):
            raise ValueError("design 只能是 crossover、crossover_anova 或 parallel")
        if not 0.0 < self.alpha < 1.0:
            raise ValueError("alpha 必须在 0 与 1 之间")
        if not 0.0 < self.lower < 1.0 < self.upper:
            raise ValueError("等效限必须满足 0 < 下限 < 1 < 上限")


@dataclass
class BeMetric:
    name: str
    n: int
    ratio: float                     # 几何均值比
    ci: tuple[float, float]           # 90% 置信区间（比例形式）
    tost_p: float
    equivalent: bool
    warnings: list[str] = field(default_factory=list)
    period_ratio: float | None = None      # 仅方差分析版：第 2 周期相对第 1 周期的效应
    residual_df: float | None = None


@dataclass
class BeResult:
    metrics: list[BeMetric]
    config: BeConfig
    notes: list[str] = field(default_factory=list)

    @property
    def all_equivalent(self) -> bool:
        return bool(self.metrics) and all(item.equivalent for item in self.metrics)


def _positive(values: Sequence[float], label: str) -> list[float]:
    out = []
    for value in values:
        number = float(value)
        if not math.isfinite(number) or number <= 0.0:
            raise ValueError(f"{label} 必须为正的有限数：{value}")
        out.append(number)
    return out


def _paired(name: str, test: Sequence[float], reference: Sequence[float],
            config: BeConfig) -> BeMetric:
    test_values = _positive(test, f"{name} 试验组")
    ref_values = _positive(reference, f"{name} 参照组")
    if len(test_values) != len(ref_values):
        raise ValueError(f"{name} 的试验组与参照组人数不一致（交叉设计必须成对）")
    differences = [math.log(a) - math.log(b) for a, b in zip(test_values, ref_values)]
    n = len(differences)
    if n < 2:
        raise ValueError(f"{name} 至少需要 2 对完整数据")
    mean = sum(differences) / n
    variance = sum((value - mean) ** 2 for value in differences) / (n - 1)
    se = math.sqrt(variance / n)
    df = n - 1
    tcrit = t_quantile(1.0 - config.alpha / 2.0, df)
    ratio = math.exp(mean)
    if se == 0.0:
        ci = (ratio, ratio)
        tost_p = 0.0 if config.lower <= ratio <= config.upper else 1.0
        warnings = ["所有配对差值完全相同（标准差为 0），区间退化成一个点"]
    else:
        ci = (math.exp(mean - tcrit * se), math.exp(mean + tcrit * se))
        # TOST：两个单侧检验，各自的原假设都是「不在等效侧」
        p_lower = 1.0 - t_cdf((mean - math.log(config.lower)) / se, df)
        p_upper = t_cdf((mean - math.log(config.upper)) / se, df)
        tost_p = min(max(max(p_lower, p_upper), 0.0), 1.0)
        warnings = []
    if n < 6:
        warnings.append(f"只有 {n} 对完整数据：区间会很宽，结论参考价值有限")
    equivalent = ci[0] >= config.lower and ci[1] <= config.upper
    return BeMetric(name=name, n=n, ratio=ratio, ci=ci, tost_p=tost_p,
                    equivalent=equivalent, warnings=warnings)


def _parallel(name: str, test: Sequence[float], reference: Sequence[float],
              config: BeConfig) -> BeMetric:
    test_values = [math.log(value) for value in _positive(test, f"{name} 试验组")]
    ref_values = [math.log(value) for value in _positive(reference, f"{name} 参照组")]
    if len(test_values) < 2 or len(ref_values) < 2:
        raise ValueError(f"{name} 两组各自至少需要 2 个数据点")

    def mean(values: Sequence[float]) -> float:
        return sum(values) / len(values)

    def variance(values: Sequence[float]) -> float:
        center = mean(values)
        return sum((value - center) ** 2 for value in values) / (len(values) - 1)

    n1, n2 = len(test_values), len(ref_values)
    v1, v2 = variance(test_values), variance(ref_values)
    diff = mean(test_values) - mean(ref_values)
    se = math.sqrt(v1 / n1 + v2 / n2)
    if se == 0.0:
        ratio = math.exp(diff)
        ci = (ratio, ratio)
        df = n1 + n2 - 2
        warnings = ["两组方差都为 0，区间退化成一个点"]
        tost_p = 0.0 if config.lower <= ratio <= config.upper else 1.0
    else:
        df = (v1 / n1 + v2 / n2) ** 2 / (
            (v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
        tcrit = t_quantile(1.0 - config.alpha / 2.0, df)
        ratio = math.exp(diff)
        ci = (math.exp(diff - tcrit * se), math.exp(diff + tcrit * se))
        p_lower = 1.0 - t_cdf((diff - math.log(config.lower)) / se, df)
        p_upper = t_cdf((diff - math.log(config.upper)) / se, df)
        tost_p = min(max(max(p_lower, p_upper), 0.0), 1.0)
        warnings = []
    if n1 + n2 < 6:
        warnings.append(f"两组合计只有 {n1 + n2} 人：区间会很宽，结论参考价值有限")
    equivalent = ci[0] >= config.lower and ci[1] <= config.upper
    return BeMetric(name=name, n=n1 + n2, ratio=ratio, ci=ci, tost_p=tost_p,
                    equivalent=equivalent, warnings=warnings)


def _anova(name: str, test: Sequence[float], reference: Sequence[float],
           sequences: Sequence[str], config: BeConfig) -> BeMetric:
    """2×2 交叉的方差分析版：把周期效应从处理效应里剥出来。

    每人算 d = ln(试验) − ln(参照)。测试在 1 周期的人，d 里混的是 +周期效应；
    测试在 2 周期的人混的是 −周期效应。所以：
      处理效应 θ = (mean(TR) + mean(RT)) / 2
      周期效应 π = (mean(TR) − mean(RT)) / 2
    残差方差用两序列的合并方差，自由度 n − 2（每序列至少 2 人）。
    """
    test_values = _positive(test, f"{name} 试验组")
    ref_values = _positive(reference, f"{name} 参照组")
    if len(test_values) != len(ref_values):
        raise ValueError(f"{name} 的试验组与参照组人数不一致")
    if len(sequences) != len(test_values):
        raise ValueError(f"{name} 的序列标记数量与人数不一致")
    differences = [math.log(a) - math.log(b) for a, b in zip(test_values, ref_values)]
    groups: dict[str, list[float]] = {"TR": [], "RT": []}
    for difference, label in zip(differences, sequences):
        key = str(label).strip().upper()
        if key not in groups:
            raise ValueError(f"{name} 的序列标记只能是 TR 或 RT：{label}")
        groups[key].append(difference)
    if len(groups["TR"]) < 2 or len(groups["RT"]) < 2:
        raise ValueError(f"{name} 两个序列各自至少需要 2 人（方差分析版要估残差）")

    n1, n2 = len(groups["TR"]), len(groups["RT"])
    n = n1 + n2
    df = n - 2

    def mean(values: Sequence[float]) -> float:
        return sum(values) / len(values)

    def variance(values: Sequence[float]) -> float:
        center = mean(values)
        return sum((value - center) ** 2 for value in values) / (len(values) - 1)

    pooled = ((n1 - 1) * variance(groups["TR"]) + (n2 - 1) * variance(groups["RT"])) / df
    theta = (mean(groups["TR"]) + mean(groups["RT"])) / 2.0
    period = (mean(groups["TR"]) - mean(groups["RT"])) / 2.0
    se = math.sqrt(pooled * (1.0 / n1 + 1.0 / n2) / 4.0)
    ratio = math.exp(theta)
    warnings: list[str] = []
    if se == 0.0:
        ci = (ratio, ratio)
        tost_p = 0.0 if config.lower <= ratio <= config.upper else 1.0
        warnings.append("残差方差为 0，区间退化成一个点")
    else:
        critical = t_quantile(1.0 - config.alpha / 2.0, df)
        ci = (math.exp(theta - critical * se), math.exp(theta + critical * se))
        p_lower = 1.0 - t_cdf((theta - math.log(config.lower)) / se, df)
        p_upper = t_cdf((theta - math.log(config.upper)) / se, df)
        tost_p = min(max(max(p_lower, p_upper), 0.0), 1.0)
    if n < 6:
        warnings.append(f"两序列合计只有 {n} 人：区间会很宽")
    equivalent = ci[0] >= config.lower and ci[1] <= config.upper
    return BeMetric(name=name, n=n, ratio=ratio, ci=ci, tost_p=tost_p,
                    equivalent=equivalent, warnings=warnings,
                    period_ratio=math.exp(period), residual_df=df)


def analyse(metrics: dict[str, tuple[Sequence[float], Sequence[float]]], *,
            config: BeConfig | None = None,
            sequences: dict[str, Sequence[str]] | None = None) -> BeResult:
    """`metrics` 形如 `{"AUC": (试验组, 参照组), "Cmax": (...)}`。"""
    settings = config or BeConfig()
    settings.validate()
    if not metrics:
        raise ValueError("至少给一个指标")
    results = []
    for name, (test, reference) in metrics.items():
        if settings.design == "crossover":
            results.append(_paired(name, test, reference, settings))
        elif settings.design == "crossover_anova":
            if not sequences or name not in sequences:
                raise ValueError(f"方差分析版需要 {name} 的 sequences（TR/RT 序列标记）")
            results.append(_anova(name, test, reference, sequences[name], settings))
        else:
            results.append(_parallel(name, test, reference, settings))
    design_text = {'crossover': '2×2 交叉（成对）',
                   'crossover_anova': '2×2 交叉（方差分析：剥离周期效应）',
                   'parallel': '平行（两组独立）'}[settings.design]
    notes = [f"设计：{design_text}；"
             f"{100 * (1 - settings.alpha):.0f}% 置信区间；"
             f"等效限 {settings.lower * 100:.2f}%–{settings.upper * 100:.2f}%"]
    notes.append("未检验序列/周期效应；缺失配对直接丢弃")
    if not all(item.equivalent for item in results):
        notes.append("有指标未落在等效限内：不等效就是不等效，不因为「接近」而改判")
    return BeResult(metrics=results, config=settings, notes=notes)
