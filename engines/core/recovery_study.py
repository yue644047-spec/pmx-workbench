# -*- coding: utf-8 -*-
"""FOCE / FO 的恢复性研究（recovery study）：多次重复拟合，统计偏差与精度。

为什么必须做：单组合成数据只能说明"能跑"，不能说明"估得准"。
恢复性研究要回答的是：**在预先设定的真值下，反复用同一流程拟合，估计的偏差与离散度是多少。**

设计（可改，但改动必须记进结论）：
  真值 CL=1.5, V=10, ω_CL=0.2（对数正态 20%）、残差 σ_prop=0.10（10%）
  个体数 20、重复次数见 R 参数；每次重复重新抽 η 与残差
  评价：相对偏差 %（bias）、均方根相对误差 %（RMSE%）、落在 ±20% 内的比例

诚实边界：这是本机的小规模模拟，用于暴露系统性问题（例如 FOCE 是否系统性偏低），
**不构成法规意义的验证**；正式验证需更大重复数、独立复核与预定分析计划。

用法：python engines/core/recovery_study.py [重复次数]
"""

from __future__ import annotations

import math
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "engines" / "core" / "build"))

import pmx_core  # noqa: E402

CL_TRUE, V_TRUE = 1.5, 10.0
DOSE = 100.0
OMEGA = 0.2
SIGMA = 0.10
N_SUBJECTS = 20
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]
SEED = 20261017


def simulate(rng: random.Random) -> list[dict]:
    subjects = []
    for _ in range(N_SUBJECTS):
        eta = rng.gauss(0.0, math.sqrt(OMEGA))
        cl = CL_TRUE * math.exp(eta)
        obs = []
        for t in TIMES:
            truth = (DOSE / V_TRUE) * math.exp(-(cl / V_TRUE) * t)
            obs.append(truth * (1.0 + rng.gauss(0.0, SIGMA)))   # 比例残差
        subjects.append({"times": TIMES, "obs": obs, "dose": DOSE, "route": "iv"})
    return subjects


def study(replicates: int, laplace: bool) -> dict:
    rng = random.Random(SEED)
    estimates = []
    for _ in range(replicates):
        subjects = simulate(rng)
        result = pmx_core.nlme_fit_cl(subjects, V_TRUE, ka=1.0, f=1.0, tlag=0.0,
                                      sigma_prop=SIGMA, sigma_add=0.0, omega_cl=OMEGA,
                                      lower=0.3, upper=8.0, laplace=laplace)
        estimates.append(result["cl"])
    mean = statistics.fmean(estimates)
    bias = 100.0 * (mean - CL_TRUE) / CL_TRUE
    rmse = 100.0 * math.sqrt(statistics.fmean([((e - CL_TRUE) / CL_TRUE) ** 2
                                              for e in estimates]))
    within = 100.0 * sum(1 for e in estimates if abs(e - CL_TRUE) / CL_TRUE <= 0.20) / len(estimates)
    return {"mean": mean, "bias": bias, "rmse": rmse, "within20": within,
            "min": min(estimates), "max": max(estimates)}


def main() -> int:
    replicates = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    print(f"真值 CL={CL_TRUE}  V={V_TRUE}  ω={OMEGA}  σ={SIGMA}  个体数={N_SUBJECTS}  "
          f"重复={replicates}  种子={SEED}")
    rows = []
    for label, laplace in (("FO  ", False), ("FOCE", True)):
        started = time.perf_counter()
        stats = study(replicates, laplace)
        elapsed = time.perf_counter() - started
        rows.append((label, stats, elapsed))
        print(f"{label}: 均值 {stats['mean']:.4f}  偏差 {stats['bias']:+.2f}%  "
              f"RMSE {stats['rmse']:.2f}%  落±20%内 {stats['within20']:.0f}%  "
              f"[{stats['min']:.3f}, {stats['max']:.3f}]  ({elapsed:.1f}s)")
    print()
    verdict = []
    for label, stats, _ in rows:
        if abs(stats["bias"]) <= 5.0 and stats["rmse"] <= 15.0:
            verdict.append(f"{label}: 偏差与离散度在本次模拟的可接受范围内（±5% / RMSE≤15%）")
        else:
            verdict.append(f"{label}: 未达 +-5% 偏差 / RMSE<=15% 的经验线（偏差 {stats['bias']:+.2f}%, "
                           f"RMSE {stats['rmse']:.2f}%）——需排查或调参")
    for line in verdict:
        print("结论:", line)
    print("\n提醒：这是小规模模拟，用于暴露系统性偏差，不构成法规意义的验证。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
