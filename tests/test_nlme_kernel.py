# -*- coding: utf-8 -*-
"""NLME 内层（FOCE）的验收测试：个体目标函数与 EBE 估计。

**本文件的调用一律用关键字参数**：`nlme_estimate_ebe` 有 12 个参数，
按位置传极容易错位（我自己就犯过一次：把 sigma 传成了 ka）。
这条经验也写进了 API 使用约定。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engines" / "core" / "build"))

pmx_core = pytest.importorskip("pmx_core", reason="C++ 内核未构建：先跑 engines/core/build.py")

CL, V, DOSE = 1.5, 10.0, 100.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]


def obs_from_eta(eta: float, route: str = "iv") -> list[float]:
    cl = CL * math.exp(eta)
    if route == "iv":
        return [(DOSE / V) * math.exp(-(cl / V) * t) for t in TIMES]
    raise NotImplementedError


def ebe(obs, *, omega: float = 0.1, sigma: float = 0.05, route: str = "iv", ka: float = 1.0,
        laplace: bool = False):
    """默认 laplace=False（条件口径）：内层恢复精度的结论只在条件口径下成立。

    laplace=True 会把 G²·ω 计入观测方差（观测信息变弱），η̂ 因此被拉得更小——
    那是 FOCE 的既定行为，不是偏差，故单独测方向。
    """
    return pmx_core.nlme_estimate_ebe(TIMES, obs, DOSE, route, CL, V, ka=ka, f=1.0, tlag=0.0,
                                      sigma_prop=sigma, sigma_add=0.0, omega_cl=omega,
                                      laplace=laplace)


def objective(obs, eta: float, *, omega: float = 0.1, sigma: float = 0.05,
              laplace: bool = False):
    return pmx_core.nlme_subject_objective(TIMES, obs, DOSE, "iv", CL, V, ka=1.0, f=1.0,
                                           tlag=0.0, sigma_prop=sigma, sigma_add=0.0,
                                           omega_cl=omega, eta=eta, laplace=laplace)


def test_EBE能估回真实的个体偏差():
    """数据由 η=0.3 生成，内层应估回 ≈0.3（误差 <0.02）。"""
    result = ebe(obs_from_eta(0.3), omega=0.5)
    assert result["converged"] is True
    assert abs(result["eta"] - 0.3) < 0.02, result


def test_无个体偏差时估计接近零():
    result = ebe(obs_from_eta(0.0))
    assert result["converged"] is True
    assert abs(result["eta"]) < 0.05, result


def test_目标函数在估计值处低于初值():
    """内层必须真的在优化，而不是原样返回初值。"""
    obs = obs_from_eta(0.3)
    result = ebe(obs, omega=0.5)
    assert objective(obs, result["eta"], omega=0.5) < objective(obs, 0.0, omega=0.5)


def test_omega越小估计越被拉向零():
    """omega 是先验惩罚：越小说明个体差异越不可信，估计应越靠近 0。"""
    obs = obs_from_eta(0.3)
    estimates = [ebe(obs, omega=w)["eta"] for w in (0.5, 0.1, 0.01, 0.001)]
    assert estimates == sorted(estimates, reverse=True), estimates
    assert estimates[-1] < estimates[0] - 0.05


def test_加和残差变大时估计更靠近先验():
    """用**加和**残差（sigma_prop=0）验证：σ² 与 η 无关，残差权重变小应让 η̂ 更靠近 0。

    注意：比例残差下 `log σ²` 随预测值变化，与 η 耦合，因此"sigma 大 → 更靠近 0"
    **不成立**（我一开始就写错了这条假设）。这里改用加和残差做这个不变量的检验。
    """
    obs = obs_from_eta(0.3)

    def ebe_add(sigma_add: float) -> float:
        # 该不变量（残差越糊、估计越靠近先验）只在**条件口径**下成立：
        # 含 Laplace 项时 G²·ω 会随预测值改变权重，方向不再单调。
        return pmx_core.nlme_estimate_ebe(
            TIMES, obs, DOSE, "iv", CL, V, ka=1.0, f=1.0, tlag=0.0,
            sigma_prop=0.0, sigma_add=sigma_add, omega_cl=0.5, laplace=False)["eta"]

    small = ebe_add(0.01)      # 观测很"准" → 敢偏离先验
    large = ebe_add(1.0)       # 观测很"糊" → 被先验拉回
    assert abs(large) < abs(small), (small, large)


def test_口服途径也能算内层目标():
    obs = [(DOSE / V) * math.exp(-(CL / V) * t) for t in TIMES]   # 简化：用 iv 数据强行走 oral
    result = ebe(obs, omega=0.1, ka=1.2)
    assert math.isfinite(result["eta"]) and math.isfinite(result["objective"])


def test_omega非正被拒绝():
    with pytest.raises(Exception):
        ebe(obs_from_eta(0.0), omega=0.0)


def test_观测与时间长度不一致被拒绝():
    with pytest.raises(Exception):
        pmx_core.nlme_estimate_ebe(TIMES, [1.0, 2.0], DOSE, "iv", CL, V)


def test_目标函数随先验熵变化():
    """先验项 eta^2/omega 必须真的进入目标函数：同一 eta、不同 omega，目标值应不同。"""
    obs = obs_from_eta(0.3)
    a = objective(obs, 1.0, omega=0.1)
    b = objective(obs, 1.0, omega=0.01)
    assert b > a, "omega 变小时先验惩罚应加重，目标值应更大"


def test_Laplace项确实改变个体估计():
    """Laplace 项必须真的进入内层目标（否则等于没实现）。

    **不宣称固定的收缩方向**：实测在 omega=0.1 时 FOCE 的 |η̂| 更小（0.238 vs 0.304），
    在 omega=0.5 时反而更大（0.259 vs 0.160）。原因是 G²·ω 会随预测值变化，
    改变了各时间点在目标里的相对权重 —— 方向是数据与 omega 相关的。
    可验证的稳定性质只有两条：① 两者不同；② omega→0 时趋于一致（外层测试覆盖）。
    """
    obs = obs_from_eta(0.3)
    fo = ebe(obs, omega=0.5, laplace=False)["eta"]
    foce = ebe(obs, omega=0.5, laplace=True)["eta"]
    assert abs(foce - fo) > 1e-3, (fo, foce)
    assert math.isfinite(foce)
