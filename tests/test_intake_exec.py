# -*- coding: utf-8 -*-
"""受理单执行的验收测试：跑得动、失败就停、需要决策就停。

不测"happy path 好看"，测四件事：
  ① 有数据时四步依次跑完并给出对比结果；
  ② 导入/质检失败 → **立即停下**，不带着错往下跑；
  ③ 文档没有可比对数值 → 跳过对比并说明（而不是判失败）；
  ④ 跑完必须停在「要不要锁库」这个需要人决定的点上。
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from pmx.ai.intake import answer, create_session
from pmx.ai.intake_exec import execute_plan
from pmx.engine.registry import default_registry

ROWS = [{"USUBJID": "S1", "TIME": t, "CONC": c}
        for t, c in [(0, 0), (0.5, 9.28), (1, 8.61), (2, 7.41), (4, 5.49),
                     (6, 4.07), (8, 3.01), (12, 1.65)]]

DOC_WITH_VALUES = ("NCA study (doi:10.1234/x.2024). Results: Cmax = 9.28 mg/L, "
                   "AUC_inf = 66.66 mg/L*h.")
DOC_NO_VALUES = "NCA study (doi:10.1234/y.2024). 我们只是描述方法，没有给数值。"


@dataclass
class FakeImport:
    object_key: str = "l0/fake.csv"


@dataclass
class FakeQc:
    passed: bool = True
    id: str = "qc-fake"


def session_for(text: str):
    intake = create_session(filename="doc.txt", text=text)
    for key, value in (("data_source", "上传文件"), ("algorithm", "NCA")):
        intake = answer(intake.session_id, key=key, value=value)
    return intake


def run(intake, *, rows=ROWS, importer=lambda **kw: FakeImport(),
        qc_runner=lambda **kw: FakeQc()):
    return execute_plan(session_id=intake.session_id, project_id="prj-1",
                        dataset_code="DS-INTAKE", rows=rows, registry=default_registry(),
                        importer=importer, qc_runner=qc_runner)


def test_四步跑完并给出对比():
    outcome = run(session_for(DOC_WITH_VALUES))
    statuses = {step["step"]: step["status"] for step in outcome["steps"]}
    assert statuses["import"] == "ok"
    assert statuses["qc"] == "ok"
    assert statuses["run"] == "ok"
    assert statuses["compare"] == "ok"
    compare = next(step for step in outcome["steps"] if step["step"] == "compare")
    assert compare["deviations"]["cmax"] == pytest.approx(0.0, abs=1e-9)
    assert len(compare["fingerprint"]) == 64    # 复现记录的算法指纹是完整 sha256


def test_跑完停在锁库决策上():
    outcome = run(session_for(DOC_WITH_VALUES))
    assert outcome["awaiting"]["decision"] == "lock_dataset"
    assert "双签" in outcome["awaiting"]["question"]
    assert {option["value"] for option in outcome["awaiting"]["options"]} == {"lock", "later"}


def test_导入失败立即停下():
    def boom(**kwargs):
        raise RuntimeError("磁盘满了")

    intake = session_for(DOC_WITH_VALUES)
    outcome = run(intake, importer=boom)
    assert outcome["steps"][0]["status"] == "failed"
    assert outcome["awaiting"]["decision"] == "fix_import"
    assert len(outcome["steps"]) == 1, "失败后不应该继续跑后面的步骤"


def test_质检未通过立即停下():
    intake = session_for(DOC_WITH_VALUES)
    outcome = run(intake, qc_runner=lambda **kw: FakeQc(passed=False))
    statuses = [step["status"] for step in outcome["steps"]]
    assert "failed" in statuses
    assert outcome["awaiting"]["decision"] == "fix_qc"
    assert all(step["step"] != "run" for step in outcome["steps"])


def test_没有数据时先要数据():
    intake = session_for(DOC_WITH_VALUES)
    outcome = run(intake, rows=[])
    assert outcome["steps"] == []
    assert outcome["awaiting"]["decision"] == "data"


def test_文档无报告值时跳过对比并说明():
    intake = session_for(DOC_NO_VALUES)
    outcome = run(intake)
    compare = next((step for step in outcome["steps"] if step["step"] == "compare"), None)
    assert compare is not None
    assert compare["status"] == "skipped"
    assert "没有可比对" in compare["detail"]
    assert outcome["awaiting"]["decision"] == "lock_dataset"


def test_未注入服务时如实标skipped():
    intake = session_for(DOC_WITH_VALUES)
    outcome = execute_plan(session_id=intake.session_id, project_id="prj-1",
                           dataset_code="DS-X", rows=ROWS, registry=default_registry())
    statuses = {step["step"]: step["status"] for step in outcome["steps"]}
    assert statuses["import"] == "skipped"
    assert statuses["qc"] == "skipped"
    assert statuses["run"] == "ok"          # 引擎是真的，不需要注入
