# -*- coding: utf-8 -*-
"""复现留痕的验收：审计事件与可导出的记录。

判据：

1. 跑完的复现留一条成功审计，带指纹、偏差、行数——不是「跑过就算了」。
2. 停在半路的留一条拒绝审计，原因是「还差什么」。
3. 导出的记录要自解释：结论、数据来源、逐项偏差、缺口、指纹都在，脱离界面也能读。
"""

from __future__ import annotations

from pmx.ai.auto import auto_reproduce
from pmx.ai.reproduce_record import OBJECT_TYPE, record_reproduction, to_markdown
from pmx.engine.registry import default_registry

REPORT = """报告：口服 300 mg。

| 受试者 | 时间 (h) | 浓度 (mg/L) |
| --- | --- | --- |
| S1 | 0.5 | 9.28 |
| S1 | 1 | 8.61 |
| S1 | 2 | 7.41 |
| S1 | 4 | 5.49 |
| S2 | 0.5 | 9.31 |
| S2 | 1 | 8.55 |
| S2 | 2 | 7.38 |
| S2 | 4 | 5.44 |

AUC_inf = 60.0 mg*h/L
"""


class FakeAudit:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def record_standalone(self, **kwargs) -> None:
        self.calls.append(kwargs)


def test_跑完的复现留成功审计且带指纹():
    outcome = auto_reproduce(text=REPORT, registry=default_registry(), project_id="admin")
    audit = FakeAudit()
    record_reproduction(audit, outcome, actor="admin")
    assert len(audit.calls) == 1
    call = audit.calls[0]
    assert call["outcome"] == "allow"
    assert call["object_type"] == OBJECT_TYPE
    assert call["after"]["fingerprint"]
    assert call["after"]["rows"] == 8


def test_停在半路留拒绝审计并写明原因():
    outcome = auto_reproduce(text="只有文字，没有表。", registry=default_registry(),
                             project_id="admin")
    audit = FakeAudit()
    record_reproduction(audit, outcome, actor="admin")
    assert audit.calls[0]["outcome"] == "deny"
    assert "浓度" in audit.calls[0]["reason"]


def test_导出的记录能被独立读懂():
    outcome = auto_reproduce(text=REPORT, registry=default_registry(), project_id="admin")
    markdown = to_markdown(outcome)
    for key in ("# 论文复现记录", "## 数据", "## 重算与比对", "指纹", "容差"):
        assert key in markdown, key
    assert "| auc_inf |" in markdown
    assert "已复现" in markdown


def test_停在半路的记录也写清缺口():
    outcome = auto_reproduce(text="只有文字，没有表。", registry=default_registry(),
                             project_id="admin")
    markdown = to_markdown(outcome)
    assert "停在半路" in markdown
    assert "还差什么" in markdown
