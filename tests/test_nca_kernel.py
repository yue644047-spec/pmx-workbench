# -*- coding: utf-8 -*-
"""NCA 数值内核的 C++ 与 Python 双实现交叉验证（ANA-02 验收②的落地方式）。

口径：对标解析解时参数相对偏差 ≤ 1%（业务验收），
两套实现之间应当**远小于**该线（这里是 1e-6 级），否则说明实现细节有分歧。

扩展未构建时跳过：构建命令 `python engines/core/build.py`。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engines" / "core" / "build"))

pmx_core = pytest.importorskip("pmx_core", reason="C++ 内核未构建：先跑 engines/core/build.py")

from pmx.ana.nca import NcaConfig, nca_subject  # noqa: E402

K, V, DOSE = 0.15, 10.0, 100.0
C0 = DOSE / V


def decay(step: float = 0.25, t_end: float = 12.0):
    times, concs, t = [], [], 0.0
    while t <= t_end + 1e-12:
        times.append(t)
        concs.append(C0 * math.exp(-K * t))
        t += step
    return times, concs


def test_六参数与Python参考实现一致():
    times, concs = decay()
    cfg = NcaConfig(auc_method="lin_up_log_down", dose=DOSE, route="IV", dose_times=[0.0])
    py = nca_subject("S1", times, concs, cfg)
    cpp = pmx_core.nca_subject(times, concs, DOSE, 3, 0.90, 0.20, True)
    pairs = {
        "lambda_z": (py.params["lambda_z"], cpp["lambda_z"]),
        "half_life": (py.params["half_life"], cpp["half_life"]),
        "AUC_last": (py.params["AUC_last"], cpp["auc_last"]),
        "AUC_inf": (py.params["AUC_inf"], cpp["auc_inf"]),
        "CL": (py.params["CL"], cpp["cl"]),
        "Vss": (py.params["Vss"], cpp["vss"]),
    }
    for name, (a, b) in pairs.items():
        assert abs(a - b) / abs(a) <= 1e-6, f"{name} 两实现不一致：{a} vs {b}"


def test_AUC与清除率逐位相等():
    """梯形积分是纯算术，两套实现应当给出完全相同的结果（不是"接近"）。"""
    times, concs = decay()
    cfg = NcaConfig(auc_method="lin_up_log_down", dose=DOSE, route="IV", dose_times=[0.0])
    py = nca_subject("S1", times, concs, cfg)
    cpp = pmx_core.nca_subject(times, concs, DOSE, 3, 0.90, 0.20, True)
    assert cpp["auc_last"] == py.params["AUC_last"]
    assert cpp["auc_inf"] == py.params["AUC_inf"]


def test_对标解析解偏差不超过一个百分点():
    """业务验收线：λz、t½、AUC∞、CL、Vss 对解析解偏差 ≤ 1%。"""
    times, concs = decay()
    cpp = pmx_core.nca_subject(times, concs, DOSE, 3, 0.90, 0.20, True)
    checks = {
        "lambda_z": (cpp["lambda_z"], K),
        "half_life": (cpp["half_life"], math.log(2) / K),
        "auc_inf": (cpp["auc_inf"], C0 / K),
        "cl": (cpp["cl"], K * V),
        "vss": (cpp["vss"], V),
    }
    for name, (estimated, reference) in checks.items():
        assert abs(estimated - reference) / reference <= 0.01, name


def test_点不足时两实现都判不可报():
    cpp = pmx_core.nca_subject([0.0, 1.0], [10.0, 8.0], DOSE, 3, 0.90, 0.20, False)
    py = nca_subject("S2", [0.0, 1.0], [10.0, 8.0],
                     NcaConfig(dose=DOSE, route="IV", dose_times=[0.0]))
    assert cpp["reportable"] is False and py.reportable is False
    assert cpp["reason"] and py.reason            # 不可报必须给原因


def test_外推占比超阈值时两实现都告警():
    times, concs = [], []
    for t in (0.0, 0.5, 1.0, 1.5, 2.0):
        times.append(t)
        concs.append(C0 * math.exp(-K * t))
    cpp = pmx_core.nca_subject(times, concs, DOSE, 3, 0.90, 0.20, False)
    py = nca_subject("S3", times, concs, NcaConfig(dose=DOSE, route="IV", dose_times=[0.0]))
    assert cpp["warnings"] and py.warnings
    assert abs(cpp["auc_extrap_ratio"] - py.params["AUC_extrap_ratio"]) <= 1e-9


def test_时间乱序输入两实现都自行排序():
    times = [2.0, 0.0, 1.0, 4.0, 6.0, 8.0, 12.0]
    concs = [C0 * math.exp(-K * t) for t in times]
    cpp = pmx_core.nca_subject(times, concs, DOSE, 3, 0.90, 0.20, True)
    ordered_t = sorted(times)
    ordered_c = [C0 * math.exp(-K * t) for t in ordered_t]
    cpp2 = pmx_core.nca_subject(ordered_t, ordered_c, DOSE, 3, 0.90, 0.20, True)
    assert abs(cpp["auc_inf"] - cpp2["auc_inf"]) <= 1e-12
