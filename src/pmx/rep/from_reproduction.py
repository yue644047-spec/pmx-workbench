# -*- coding: utf-8 -*-
"""把一次论文复现翻译成报告取值与溯源清单。

与 `from_run.py` 的分工：那边从「模型模拟运行」取数，这边从「论文复现结论」取数。
两边都遵守同一条规矩：**取值与出处由同一份结果生成**，不允许一边手抄数字、一边补引用。

溯源路径写成 `repro:<指纹>:<字段>`：指纹本身已经包含数据哈希、引擎与种子，
所以从报告里的指纹就能回到那次复现。
"""

from __future__ import annotations

from typing import Any

from ..ai.auto import summarise
from ..errors import BusinessRule


def fingerprint_of(outcome: dict[str, Any]) -> str:
    reproduction = outcome.get("reproduction") or {}
    fingerprint = reproduction.get("fingerprint") or ""
    if not fingerprint:
        raise BusinessRule("这次复现没有指纹（可能没有真正跑引擎），不能作为报告来源")
    return fingerprint


def values_from_reproduction(outcome: dict[str, Any]) -> tuple[dict[str, Any],
                                                               dict[str, dict[str, Any]],
                                                               list[dict[str, Any]]]:
    fingerprint = fingerprint_of(outcome)
    reproduction = outcome.get("reproduction") or {}
    data = outcome.get("data") or {}
    computed = reproduction.get("computed") or {}
    deviations = reproduction.get("deviations") or {}

    values: dict[str, Any] = {
        "复现结论": summarise(outcome),
        "复现指纹": fingerprint,
        "引擎": reproduction.get("engine_ref", ""),
        "模式": data.get("mode", ""),
        "数据行数": data.get("rows", 0),
        "剂量": data.get("dose"),
    }
    l3: dict[str, dict[str, Any]] = {
        "复现结论": {"value": summarise(outcome), "ref": f"repro:{fingerprint}:status"},
        "复现指纹": {"value": fingerprint, "ref": f"repro:{fingerprint}"},
        "引擎": {"value": reproduction.get("engine_ref", ""),
                "ref": f"repro:{fingerprint}:engine"},
        "模式": {"value": data.get("mode", ""), "ref": f"repro:{fingerprint}:mode"},
        "数据行数": {"value": data.get("rows", 0), "ref": f"repro:{fingerprint}:rows"},
        "剂量": {"value": data.get("dose"), "ref": f"repro:{fingerprint}:dose"},
    }
    for name, value in computed.items():
        values[f"重算·{name}"] = round(float(value), 6)
        l3[f"重算·{name}"] = {"value": round(float(value), 6),
                            "ref": f"repro:{fingerprint}:computed.{name}"}
    for name, value in deviations.items():
        values[f"偏差·{name}"] = round(float(value), 6)
        l3[f"偏差·{name}"] = {"value": round(float(value), 6),
                            "ref": f"repro:{fingerprint}:deviations.{name}"}

    sections = [{
        "title": "复现结论",
        "body": summarise(outcome),
        "ai_drafted": False,
    }, {
        "title": "数据与口径",
        "body": (f"从报告正文识别到 {data.get('tables_used', 0)} 张表、{data.get('rows', 0)} 行数据；"
                 f"剂量 {data.get('dose') if data.get('dose') else '未给出'}；"
                 f"分析模式 {'群体模型（一室口服）' if data.get('mode') == 'nlme' else '非房室逐人'}。"
                 "数据只来自报告本身，未从网络获取。"),
        "ai_drafted": False,
    }]
    actions = outcome.get("next_actions") or []
    if actions:
        sections.append({"title": "待处理事项", "body": "；".join(actions), "ai_drafted": False})
    return values, l3, sections
