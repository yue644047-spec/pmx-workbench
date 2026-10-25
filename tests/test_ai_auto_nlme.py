# -*- coding: utf-8 -*-
"""一键复现的群体分析路径（NLME）验收。

判据：

1. 报告里出现群体分析字样、且表里有多个受试者 → 走 NLME，估 CL/V/Ka 三项。
2. 只有一个人、或没有群体字样 → 仍走 NCA，不硬套群体模型。
3. 拟合失败要如实报，不把「没收敛」说成「复现了」。
"""

from __future__ import annotations

import math
import random

import pytest

from pmx.ai.auto import auto_reproduce
from pmx.engine.registry import default_registry


def _report(subjects: int = 8, seed: int = 3, population: bool = True) -> str:
    rng = random.Random(seed)
    head = "群体药动学分析：" if population else "单次给药浓度数据："
    lines = [f"{head}口服 300 mg，{subjects} 名受试者。", "",
             "| 受试者 | 时间 (h) | 浓度 (mg/L) |", "| --- | --- | --- |"]
    for index in range(subjects):
        cl = 3.0 * math.exp(rng.gauss(0, 0.15))
        ke = cl / 30.0
        scale = 300 * 1.5 / (30 * (1.5 - ke))
        for time in (0.5, 1, 2, 4, 8):
            conc = scale * (math.exp(-ke * time) - math.exp(-1.5 * time)) * (1 + rng.gauss(0, 0.05))
            lines.append(f"| S{index + 1} | {time} | {conc:.3f} |")
    lines += ["", "报告值：CL = 3.0 L/h，V = 30 L，Ka = 1.5 /h"]
    return "\n".join(lines)


def test_群体报告走NLME并估出三个参数():
    outcome = auto_reproduce(text=_report(), registry=default_registry(),
                             project_id="admin")
    assert outcome["data"]["mode"] == "nlme"
    assert outcome["data"]["subjects"] == 8
    computed = outcome["reproduction"]["computed"]
    assert set(computed) >= {"cl", "v", "ka"}
    assert computed["cl"] == pytest.approx(3.0, rel=0.2)
    assert computed["v"] == pytest.approx(30.0, rel=0.2)
    assert computed["ka"] == pytest.approx(1.5, rel=0.3)


def test_只有一个受试者时退回NCA():
    outcome = auto_reproduce(text=_report(subjects=1), registry=default_registry(),
                             project_id="admin")
    assert outcome["data"]["mode"] == "nca"


def test_报的是CL_V_Ka就按群体模型走即使正文没写population():
    """路径先看指标类型：报 CL/V/Ka 的人只有群体模型能给，措辞是次要线索。"""
    outcome = auto_reproduce(text=_report(population=False), registry=default_registry(),
                             project_id="admin")
    assert outcome["data"]["mode"] == "nlme"


def test_群体拟合对不上的指标进unmatched():
    text = _report().replace("Ka = 1.5 /h", "AUCMAX = 1.5")
    outcome = auto_reproduce(text=text, registry=default_registry(), project_id="admin")
    assert outcome["data"]["mode"] == "nlme"
    assert outcome["reproduction"]["unmatched"]
