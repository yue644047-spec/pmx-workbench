# -*- coding: utf-8 -*-
"""单室模型解析预测的验收测试（NLME / FOCE 的地基）。

核对方式：与闭式解析解逐点比对。预测错了，后面的 FOCE 优化只会更快地收敛到错误答案，
所以这一层必须先用解析解钉死，才谈得上做目标函数。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engines" / "core" / "build"))

pmx_core = pytest.importorskip("pmx_core", reason="C++ 内核未构建：先跑 engines/core/build.py")

CL, V, KA, F, DOSE = 1.5, 10.0, 1.2, 0.85, 100.0
TIMES = [0.0, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]
K = CL / V


def test_静脉推注与解析解一致():
    got = pmx_core.pk_predict("iv", CL, V, dose=DOSE, times=TIMES)
    expected = [(DOSE / V) * math.exp(-K * t) for t in TIMES]
    for a, b in zip(got, expected):
        assert abs(a - b) <= 1e-12 * max(abs(b), 1e-12)
    assert got[0] == pytest.approx(DOSE / V)      # t=0 即峰值


def test_一室口服与解析解一致():
    got = pmx_core.pk_predict("oral", CL, V, KA, F, 0.0, DOSE, TIMES)
    expected = [(F * DOSE * KA) / (V * (KA - K)) * (math.exp(-K * t) - math.exp(-KA * t))
                for t in TIMES]
    for a, b in zip(got, expected):
        assert abs(a - b) <= 1e-12 * max(abs(b), 1e-12)


def test_滞后时间前浓度为0():
    got = pmx_core.pk_predict("oral", CL, V, KA, F, 1.0, DOSE, TIMES)
    assert got[0] == 0.0 and got[1] == 0.0        # t=0、0.5 都还在滞后窗内
    assert got[3] > 0.0                            # t=2 已开始吸收


def test_ka等于k的退化情形不除零且与极限公式一致():
    """这是最容易写崩的边界：ka==k 时标准公式分母为 0，必须走极限式。"""
    got = pmx_core.pk_predict("oral", CL, V, K, F, 0.0, DOSE, [1.0, 2.0, 4.0])
    expected = [F * DOSE * K * t / V * math.exp(-K * t) for t in (1.0, 2.0, 4.0)]
    for a, b in zip(got, expected):
        assert abs(a - b) <= 1e-12 * max(abs(b), 1e-12)


def test_口服峰值晚于静脉推注():
    iv = pmx_core.pk_predict("iv", CL, V, dose=DOSE, times=TIMES)
    oral = pmx_core.pk_predict("oral", CL, V, KA, F, 0.0, DOSE, TIMES)
    assert iv.index(max(iv)) < oral.index(max(oral))


def test_生物利用度线性缩放():
    full = pmx_core.pk_predict("oral", CL, V, KA, 1.0, 0.0, DOSE, TIMES)
    half = pmx_core.pk_predict("oral", CL, V, KA, 0.5, 0.0, DOSE, TIMES)
    for a, b in zip(full, half):
        assert a * 0.5 == pytest.approx(b, rel=1e-12)


def test_非法参数被拒绝():
    with pytest.raises(Exception):
        pmx_core.pk_predict("iv", CL, 0.0, dose=DOSE, times=TIMES)      # 容积为 0
    with pytest.raises(Exception):
        pmx_core.pk_predict("iv", CL, V, dose=DOSE, times=[-1.0])       # 负时间
    with pytest.raises(Exception):
        pmx_core.pk_predict("oral", CL, V, -1.0, F, 0.0, DOSE, TIMES)   # 负 ka


def test_预测结果长度与时间轴一致():
    got = pmx_core.pk_predict("iv", CL, V, dose=DOSE, times=TIMES)
    assert len(got) == len(TIMES)
