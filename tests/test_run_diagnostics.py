# -*- coding: utf-8 -*-
"""GOF 诊断数据的验收测试。

判据：
  ① 数据来自真实指数衰减时，末端相拟合的预测应与观测几乎重合（R²≈1）；
  ② 参数变了 R² 应明显下降（说明图真的反映拟合质量，不是画着好看）；
  ③ 没有可用点 / λz 非法时明确报错或返回空并说明；
  ④ 脏点（NaN、缺字段）被丢弃，不被静默"修成"一个数。
"""

from __future__ import annotations

import math

import pytest

from pmx.run.diagnostics import gof_from_terminal_fit, validate_points


def decay_rows(k: float = 0.15, c0: float = 10.0, times=(0.5, 1, 2, 4, 6, 8, 12)):
    return [{"TIME": str(t), "CONC": str(c0 * math.exp(-k * t))} for t in times]


def test_真实数据上R2接近1():
    result = gof_from_terminal_fit(decay_rows(), lambda_z=0.15)
    assert len(result["points"]) == 7
    assert result["summary"]["r2"] == pytest.approx(1.0, abs=1e-6)
    assert abs(result["summary"]["mean_residual"]) < 1e-9


def test_参数不对时R2明显下降():
    """λz 用错值时拟合应明显变差——否则说明图不反映真实质量。"""
    good = gof_from_terminal_fit(decay_rows(k=0.15), lambda_z=0.15)["summary"]["r2"]
    bad = gof_from_terminal_fit(decay_rows(k=0.15), lambda_z=0.45)["summary"]["r2"]
    assert good > 0.99
    assert bad < 0.9


def test_没有正浓度点时返回空并说明():
    rows = [{"TIME": "0", "CONC": "0"}, {"TIME": "1", "CONC": "-1"}]
    result = gof_from_terminal_fit(rows, lambda_z=0.1)
    assert result["points"] == []
    assert "正浓度" in result["reason"]


def test_lambda非正被拒绝():
    with pytest.raises(ValueError):
        gof_from_terminal_fit(decay_rows(), lambda_z=0.0)


def test_脏点被丢弃():
    points = [{"dv": 1.0, "pred": 0.9}, {"dv": "x", "pred": 1.0},
              {"dv": float("nan"), "pred": 1.0}, {"pred": 1.0}]
    clean = validate_points(points)
    assert len(clean) == 1
    assert clean[0]["residual"] == pytest.approx(0.1)


def test_点集带残差与时间():
    result = gof_from_terminal_fit(decay_rows(), lambda_z=0.15)
    first = result["points"][0]
    assert set(first) == {"time", "dv", "pred", "residual"}
    assert first["residual"] == pytest.approx(first["dv"] - first["pred"])
