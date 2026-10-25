# -*- coding: utf-8 -*-
"""「一份报告进、剩下的自动跑」的验收。

判据：

1. 报告里有一张像个样子的浓度表 → 自动抽行、自动调引擎、自动比对，给出结论。
2. 报告里没有表 → **停在数据这一步**，说清还差什么，不能硬凑一个结果。
3. 报告值明显对不上 → 判「未复现」，不能因为「差不多」放过。
4. 抽表只认能对上的列（中文表头带单位也认），解析不了的行计数，不猜。
"""

from __future__ import annotations

import pytest

from pmx.ai.auto import auto_reproduce, summarise
from pmx.ai.tables import extract_dose, extract_rows
from pmx.engine.registry import default_registry

REPORT = """某研究：单次口服 300 mg，12 名受试者，采样至 8 小时。

| 受试者 | 时间 (h) | 浓度 (mg/L) |
| --- | --- | --- |
| S1 | 0.5 | 9.28 |
| S1 | 1 | 8.61 |
| S1 | 2 | 7.41 |
| S1 | 4 | 5.49 |
| S1 | 8 | 3.01 |
| S2 | 0.5 | 9.31 |
| S2 | 1 | 8.55 |
| S2 | 2 | 7.38 |
| S2 | 4 | 5.44 |
| S2 | 8 | 2.97 |

报告值：AUC_inf = 66.7 mg*h/L，Cmax = 9.3 mg/L。
"""


def test_报告里有表就一路跑到结论():
    outcome = auto_reproduce(text=REPORT, registry=default_registry(), project_id="admin")
    assert outcome["status"] == "done", outcome.get("reasons")
    assert outcome["data"]["rows"] == 10
    assert outcome["data"]["dose"] == pytest.approx(300.0)
    computed = outcome["reproduction"]["computed"]
    assert computed["auc_inf"] > 0 and computed["cmax"] > 0
    assert "复现成功" in summarise(outcome)


def test_报告值明显不对时判未复现():
    broken = REPORT.replace("AUC_inf = 66.7", "AUC_inf = 120.0")
    outcome = auto_reproduce(text=broken, registry=default_registry(), project_id="admin")
    assert outcome["status"] == "not_reproduced"
    assert outcome["reproduction"]["deviations"]["auc_inf"] > 0.1
    assert "未复现" in summarise(outcome)


def test_没有表的报告停在数据这一步():
    text = "这是一篇只有文字的论文，讨论茶碱的清除率，但没有给出浓度表。"
    outcome = auto_reproduce(text=text, registry=default_registry(), project_id="admin")
    assert outcome["status"] == "blocked"
    assert outcome["stage"] == "data"
    assert outcome["next_actions"]
    assert "浓度" in summarise(outcome)


def test_空文本直接拒绝():
    outcome = auto_reproduce(text="   ", registry=default_registry(), project_id="admin")
    assert outcome["status"] == "blocked"
    assert outcome["stage"] == "extract"


def test_认表能容忍带单位的表头与坏行():
    text = """受试者,时间 (h),浓度 (mg/L)
S1,0.5,9.28
S1,1,8.61
坏行,不是数字,8
S2,0.5,9.31
"""
    table = extract_rows(text)
    assert len(table.rows) == 3
    assert table.skipped_rows == 1
    assert table.rows[0] == {"USUBJID": "S1", "TIME": 0.5, "CONC": 9.28,
                             "source_line": 2}


def test_剂量从正文里找():
    assert extract_dose("单次口服 300 mg") == pytest.approx(300.0)
    assert extract_dose("剂量 4.5 mg/kg") == pytest.approx(4.5)
    assert extract_dose("没有提到给药量") is None


def test_只有文字没有表时不会调用引擎():
    """blocked 时不应出现 computed：没跑就是没跑。"""
    text = "论文正文，没有任何数据表。"
    outcome = auto_reproduce(text=text, registry=default_registry(), project_id="admin")
    assert outcome["reproduction"] is None
    assert outcome["status"] == "blocked"
