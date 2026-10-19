# -*- coding: utf-8 -*-
"""复现编排的验收测试：抽取 → 跑引擎 → 对齐 → 比对 → 指纹。"""

from __future__ import annotations

import pytest

from pmx.ai.reproduce import align_metrics, run_reproduction
from pmx.engine.registry import default_registry

ROWS = [{"USUBJID": "S1", "TIME": t, "CONC": c}
        for t, c in [(0, 0), (0.5, 9.28), (1, 8.61), (2, 7.41), (4, 5.49),
                     (6, 4.07), (8, 3.01), (12, 1.65)]]
TEXT = "NCA study (doi:10.1234/x.2024). Results: Cmax = 9.28 mg/L, AUC_inf = 66.66 mg/L*h."


def test_端到端复现判定为真():
    out = run_reproduction(text=TEXT, rows=ROWS, engine_ref="nca@1.0.0",
                           registry=default_registry(), project_id="p1",
                           dataset_ref="DS-X@1", dataset_hash="abc")
    assert out["reproduced"] is True
    assert out["deviations"]["cmax"] == pytest.approx(0.0, abs=1e-9)
    assert out["deviations"]["auc_inf"] < 0.10
    assert len(out["fingerprint"]) == 64


def test_报告值明显不符时判未复现():
    text = "NCA study. Results: Cmax = 20.0 mg/L."          # 实际约 9.28
    out = run_reproduction(text=text, rows=ROWS, engine_ref="nca@1.0.0",
                           registry=default_registry(), project_id="p1")
    assert out["reproduced"] is False
    assert any("超过容差" in reason for reason in out["reasons"])


def test_对不上的指标进unmatched而不是硬配():
    text = "NCA study. Results: foobar = 42."
    out = run_reproduction(text=text, rows=ROWS, engine_ref="nca@1.0.0",
                           registry=default_registry(), project_id="p1")
    assert out["reproduced"] is False
    assert out["unmatched"]


def test_引擎不可用时如实失败():
    out = run_reproduction(text=TEXT, rows=ROWS, engine_ref="nope@9.9.9",
                           registry=default_registry(), project_id="p1")
    assert out["reproduced"] is False
    assert out["reasons"]


def test_指纹随引擎与数据变化():
    first = run_reproduction(text=TEXT, rows=ROWS, engine_ref="nca@1.0.0",
                             registry=default_registry(), project_id="p1",
                             dataset_hash="abc")
    second = run_reproduction(text=TEXT, rows=ROWS, engine_ref="nca@1.0.0",
                              registry=default_registry(), project_id="p1",
                              dataset_hash="def")
    assert first["fingerprint"] != second["fingerprint"]


def test_指标别名对齐():
    aligned, unmatched = align_metrics({"clearance": 1.5, "cmax": 9.0, "奇怪": 1.0},
                                       {"cl": 1.55, "cmax": 9.1})
    assert aligned == {"cl": 1.5, "cmax": 9.0}
    assert unmatched == ["奇怪"]
