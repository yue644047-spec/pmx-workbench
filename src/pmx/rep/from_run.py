# -*- coding: utf-8 -*-
"""把一次模拟运行翻译成报告取值与溯源清单。

为什么要单独一层：报告要求「取值 = L3 分析层、且每个字段都有出处」。
取值与溯源必须由**同一份运行结果**生成，不能一边手抄数字、一边补引用，
否则两处一旦不一致，报告生成会被拦下（那正是该拦的）。

当前只支持「模型模拟」运行；其他类型等各自的取值口径定清楚再接，
不在这里用通用 JSON 拍平——那样会把曲线数组也塞进报告。
"""

from __future__ import annotations

from typing import Any

from ..errors import BusinessRule
from ..run.models import RunTask


def values_from_run(task: RunTask) -> tuple[dict[str, Any], dict[str, dict[str, Any]],
                                            list[dict[str, Any]]]:
    if task.task_type != "模型模拟":
        raise BusinessRule(f"暂只支持从「模型模拟」运行起草报告，当前为 {task.task_type}")
    if task.status != "完成":
        raise BusinessRule(f"运行尚未完成（当前 {task.status}），不能作为报告来源")
    payload = (task.result_json or {}).get("parameters") or {}
    regimens = payload.get("regimens") or []
    if not regimens:
        raise BusinessRule("该运行没有方案比较结果，无法起草报告")

    simulation = (regimens[0].get("simulation") or {})
    values: dict[str, Any] = {
        "运行号": task.id,
        "引擎": task.engine_ref,
        "个体数": simulation.get("subjects", 0),
        "随机种子": simulation.get("seed", 0),
    }
    l3: dict[str, dict[str, Any]] = {
        "运行号": {"value": task.id, "ref": f"run:{task.id}"},
        "引擎": {"value": task.engine_ref, "ref": f"run:{task.id}:engine"},
        "个体数": {"value": simulation.get("subjects", 0),
                 "ref": f"run:{task.id}:regimens[0].simulation.subjects"},
        "随机种子": {"value": simulation.get("seed", 0),
                  "ref": f"run:{task.id}:regimens[0].simulation.seed"},
    }
    labels = ["方案一", "方案二"]
    for index, row in enumerate(regimens[:2]):
        label = labels[index]
        values[f"{label}名称"] = row.get("name", "")
        values[f"{label}的AUC"] = round(float(row.get("auc", 0.0)), 6)
        values[f"{label}的Cmax"] = round(float(row.get("cmax", 0.0)), 6)
        l3[f"{label}名称"] = {"value": row.get("name", ""),
                            "ref": f"run:{task.id}:regimens[{index}].name"}
        l3[f"{label}的AUC"] = {"value": values[f"{label}的AUC"],
                             "ref": f"run:{task.id}:regimens[{index}].auc"}
        l3[f"{label}的Cmax"] = {"value": values[f"{label}的Cmax"],
                              "ref": f"run:{task.id}:regimens[{index}].cmax"}
        pta = (row.get("simulation") or {}).get("pta")
        if pta is not None:
            values[f"{label}的达标概率"] = round(float(pta), 6)
            l3[f"{label}的达标概率"] = {
                "value": values[f"{label}的达标概率"],
                "ref": f"run:{task.id}:regimens[{index}].simulation.pta"}

    sections = [{
        "title": "剂量方案模拟",
        "body": (f"运行 {task.id}：比较 {len(regimens)} 个给药方案，"
                 f"个体数 {simulation.get('subjects', 0)}、种子 {simulation.get('seed', 0)}。"
                 "达标概率为个体指标落在目标区间内的比例，不是时间占比。"),
        "ai_drafted": False,
    }]
    return values, l3, sections
