# -*- coding: utf-8 -*-
"""NLME 服务层的验收测试：口径限制与调用约束。

重点不在"能不能算"，而在**不能算的情形必须拒绝**：
FOCE 未经参考实现对照、内核缺失无参考实现可降级、配置非法。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pmx.ana import nlme  # noqa: E402

CL_TRUE, V, DOSE = 1.5, 10.0, 100.0
TIMES = [0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 8.0, 12.0]
ETAS = [-0.3, -0.15, 0.0, 0.15, 0.3]


def subjects():
    out = []
    for eta in ETAS:
        cl = CL_TRUE * math.exp(eta)
        out.append({"times": TIMES,
                    "obs": [(DOSE / V) * math.exp(-(cl / V) * t) for t in TIMES],
                    "dose": DOSE})
    return out


def config(**kwargs):
    params = dict(v=V, dose=DOSE, route="iv", sigma_prop=0.01, omega_cl=0.2,
                  lower=0.3, upper=8.0)
    params.update(kwargs)
    return nlme.NlmeConfig(**params)


def test_内核在场():
    assert nlme.KERNEL_ACTIVE is True, nlme.KERNEL_NOTE


def test_默认FO能拟合且带恢复性研究说明():
    result = nlme.fit_cl(subjects(), config())
    assert result.experimental is False
    assert result.converged is True
    assert abs(result.cl - CL_TRUE) / CL_TRUE < 0.02
    assert any("FO 偏差" in note for note in result.notes)


def test_FOCE默认被拒绝():
    with pytest.raises(PermissionError) as err:
        nlme.fit_cl(subjects(), config(), laplace=True)
    assert "未与参考实现对照" in str(err.value) or "未经参考实现对照" in str(err.value)


def test_显式开启FOCE后结果被标记为实验性():
    result = nlme.fit_cl(subjects(), config(), laplace=True, allow_experimental_foce=True)
    assert result.experimental is True
    assert any("FOCE 偏差" in note for note in result.notes)


@pytest.mark.parametrize("bad", [
    {"v": 0.0}, {"dose": 0.0}, {"route": "im"}, {"sigma_prop": 0.0},
    {"omega_cl": 0.0}, {"lower": 5.0, "upper": 1.0},
])
def test_非法配置被拒绝(bad):
    with pytest.raises(ValueError):
        nlme.fit_cl(subjects(), config(**bad))


def test_口服途径缺ka被拒绝():
    with pytest.raises(ValueError):
        nlme.fit_cl(subjects(), config(route="oral", ka=0.0))


def test_空数据被拒绝():
    with pytest.raises(ValueError):
        nlme.fit_cl([], config())


def test_观测长度不一致被拒绝():
    bad = [{"times": [1.0, 2.0], "obs": [1.0]}]
    with pytest.raises(ValueError):
        nlme.fit_cl(bad, config())


def test_内层不收敛时结果带警示():
    weird = [{"times": TIMES, "obs": [(DOSE / V) * math.exp(-(30.0 / V) * t) for t in TIMES]}]
    result = nlme.fit_cl(weird, config(omega_cl=1.0))
    if not result.all_inner_converged:
        assert any("未收敛" in note for note in result.notes)
