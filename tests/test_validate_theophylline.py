# -*- coding: utf-8 -*-
"""茶碱真实数据复现的回归保护。

为什么要有这条测试：`scripts/validate_theophylline.py` 是一次性的验证脚本，
但如果哪天拟合口径被改坏（比如又忘了去掉给药前的点），脚本不会自动跑。
这里把「在真实数据上得到的群体参数」钉成验收线：

- 清除率与分布容积必须落在文献典型值的 ±15% / ±20% 内；
- CWRES 的标准差不能失控（给药前点没去掉时曾高达 7）。

注意断言的宽度：这是真实数据的复现，不是数值恒等式，不能按 1% 去卡。
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import pytest

from pmx.ana.nlme import KERNEL_ACTIVE, NlmeMultiConfig, fit_clvka
from pmx.ana.nlme_residuals import cwres

pytestmark = pytest.mark.skipif(not KERNEL_ACTIVE, reason="NLME 只有 C++ 内核，未构建则跳过")

DATA = Path(__file__).resolve().parents[1] / "docs" / "验证数据" / "theophylline.csv"


def _subjects() -> list[dict]:
    if not DATA.exists():
        pytest.skip("缺少茶碱验证数据")
    rows = list(csv.DictReader(DATA.open(encoding="utf-8-sig")))
    grouped: dict[int, dict] = {}
    for row in rows:
        subject = int(float(row["Subject"]))
        entry = grouped.setdefault(subject, {"wt": float(row["Wt"]),
                                             "dose_kg": float(row["Dose"]),
                                             "times": [], "concs": []})
        entry["times"].append(float(row["Time"]))
        entry["concs"].append(float(row["conc"]))
    subjects = []
    for subject, entry in sorted(grouped.items()):
        pairs = [(t, c) for t, c in zip(entry["times"], entry["concs"]) if t > 0]
        subjects.append({"times": [t for t, _ in pairs],
                         "concs": [c for _, c in pairs],
                         "dose": entry["wt"] * entry["dose_kg"],
                         "wt": entry["wt"]})
    return subjects


def _fit(subjects: list[dict]):
    prepared = [{"times": item["times"], "obs": item["concs"],
                 "dose": item["dose"], "route": "oral"} for item in subjects]
    config = NlmeMultiConfig(dose=320.0, route="oral", sigma_prop=0.15,
                             sigma_add=0.01, omega_cl=0.1, tlag=0.0,
                             init_cl=3.0, init_v=32.0, init_ka=1.5)
    return prepared, config, fit_clvka(prepared, config)


def test_真实茶碱数据的群体参数与文献典型值一致():
    subjects = _subjects()
    mean_wt = sum(item["wt"] for item in subjects) / len(subjects)
    _, _, fit = _fit(subjects)
    assert fit.converged and fit.all_inner_converged
    assert abs(fit.cl / mean_wt - 0.040) / 0.040 < 0.15, f"CL/kg = {fit.cl / mean_wt:.4f}"
    assert abs(fit.v / mean_wt - 0.450) / 0.450 < 0.20, f"V/kg = {fit.v / mean_wt:.4f}"
    assert 0.7 <= fit.ka <= 3.0, f"Ka = {fit.ka:.3f} 不在物理合理区间"


def test_残差没有因为给药前点而失控():
    subjects = _subjects()
    prepared, config, fit = _fit(subjects)
    result = cwres(prepared, config, fit=fit)
    assert abs(result.cwres_mean) < 0.6
    assert result.cwres_sd < 3.0, f"CWRES 标准差 {result.cwres_sd:.2f} 说明残差口径又坏了"
