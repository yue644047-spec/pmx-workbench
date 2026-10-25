# -*- coding: utf-8 -*-
"""把一份自动复现的结果落成：审计事件 + 可导出的记录（Markdown）。

为什么审计要单独写：自动化最怕「跑过但没留痕」。一次复现用了哪份数据、认了哪张表、
跑出什么、差多少、指纹是什么——这些不进审计，等于没法追溯。
"""

from __future__ import annotations

from typing import Any

from .auto import summarise

OBJECT_TYPE = "paper_reproduction"


def record_reproduction(audit: Any, outcome: dict[str, Any], *, actor: str,
                        trace_id: str = "") -> None:
    """写一条审计。blocked 记为拒绝（deny），跑完的记为成功（allow）并带上偏差。"""
    reproduction = outcome.get("reproduction") or {}
    object_id = (f"{reproduction.get('fingerprint') or outcome.get('status')}"
                 f"@{outcome.get('stage')}")
    if outcome.get("status") == "blocked":
        audit.record_standalone(actor_id=actor, action="reproduce",
                                object_type=OBJECT_TYPE, object_id=object_id,
                                outcome="deny",
                                reason="；".join(outcome.get("reasons") or ["停在半路"]),
                                trace_id=trace_id)
        return
    audit.record_standalone(
        actor_id=actor, action="reproduce", object_type=OBJECT_TYPE,
        object_id=object_id, outcome="allow",
        reason=summarise(outcome),
        trace_id=trace_id,
        after={"status": outcome.get("status"),
               "rows": (outcome.get("data") or {}).get("rows"),
               "dose": (outcome.get("data") or {}).get("dose"),
               "deviations": reproduction.get("deviations"),
               "unmatched": reproduction.get("unmatched"),
               "engine_ref": reproduction.get("engine_ref"),
               "fingerprint": reproduction.get("fingerprint")})


def to_markdown(outcome: dict[str, Any]) -> str:
    """一份能直接存档的记录：结论、数据来源、逐项偏差、缺口、指纹。"""
    data = outcome.get("data") or {}
    reproduction = outcome.get("reproduction") or {}
    status_text = {"done": "已复现", "not_reproduced": "未复现",
                   "blocked": "停在半路"}.get(outcome.get("status"), outcome.get("status"))
    stage_text = {"extract": "读报告", "data": "取数据",
                  "compare": "比对"}.get(outcome.get("stage"), outcome.get("stage"))
    lines = ["# 论文复现记录", "",
             f"- 结论：{summarise(outcome)}",
             f"- 状态：{status_text}（流程：{stage_text}）", ""]

    paper = outcome.get("paper") or {}
    lines += ["## 抽取到的信息", "",
              f"- 标题：{paper.get('title') or '—'}",
              f"- DOI：{paper.get('doi') or '—'}",
              f"- 数据源：{'、'.join((paper.get('accessions') or []) + (paper.get('dataset_urls') or [])) or '—'}",
              f"- 算法：{'、'.join(paper.get('algorithms') or []) or '—'}", ""]

    lines += ["## 数据", "",
              f"- 认到的表：{data.get('tables_used', 0)} 张（识别 {data.get('tables_seen', 0)} 个表块）",
              f"- 使用的行：{data.get('rows', 0)} 行；跳过 {data.get('skipped_rows', 0)} 行",
              f"- 剂量：{data.get('dose') if data.get('dose') else '报告中未给出'}", ""]

    computed = reproduction.get("computed") or {}
    deviations = reproduction.get("deviations") or {}
    if computed:
        lines += ["## 重算与比对", "", "| 指标 | 重算值 | 与报告偏差 |", "| --- | --- | --- |"]
        for name, value in computed.items():
            deviation = deviations.get(name)
            lines.append(f"| {name} | {float(value):.4f} | "
                         f"{'—' if deviation is None else f'{100 * deviation:+.1f}%'} |")
        lines.append("")
        lines.append(f"容差：{100 * float(reproduction.get('tolerance', 0)):.0f}%")
        lines.append("")

    actions = outcome.get("next_actions") or []
    if actions:
        lines += ["## 还差什么", ""] + [f"- {item}" for item in actions] + [""]

    if reproduction.get("fingerprint"):
        lines += ["## 可追溯性", "",
                  f"- 指纹：`{reproduction.get('fingerprint')}`",
                  f"- 引擎：{reproduction.get('engine_ref')}", ""]
    return "\n".join(lines)
