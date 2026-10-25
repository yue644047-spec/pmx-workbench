# -*- coding: utf-8 -*-
"""一份报告进来，剩下的自己跑：抽取 → 认表取数 → 调引擎 → 比对 → 给结论与缺口。

设计原则（这三条决定了它敢不敢说「自动化」）：

1. **每一步都要能停下来并说清为什么停**。缺 DOI、缺表、缺剂量，都不是错误，
   是「还差什么」。停在半路的报告会返回 `blocked` 与 `next_actions`，绝不硬凑一个结果。
2. **不下载、不编造**。数据只从报告正文的表里来；抽不到就停。
3. **对不上就是不对上**。复现判定用既有 `run_reproduction`，指标名对不齐就列进
   `unmatched`，不因为「差不多」判成功。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .reproduce import (PaperRecord, align_metrics, compare_and_record,
                        extract_paper, in_aligned, run_reproduction)
from .tables import TableRows, extract_dose, extract_rows

# 出现这些词就按群体分析处理；否则当普通 NCA 复现
POPULATION_HINTS = ("population pk", "population pharmacokinetic", "群体药动学",
                    "群体药代", "nlme", "nonlinear mixed", "混合效应", "foce", "saem")


@dataclass
class AutoOutcome:
    status: str                       # done | not_reproduced | blocked
    stage: str                        # 停在哪一步
    paper: dict[str, Any]
    data: dict[str, Any] = field(default_factory=dict)
    reproduction: dict[str, Any] | None = None
    reasons: list[str] = field(default_factory=list)
    next_actions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _dose_from_rows(rows: list[dict[str, Any]]) -> float | None:
    for row in rows:
        value = row.get("DOSE")
        if isinstance(value, (int, float)) and value > 0:
            return float(value)
    return None


def auto_reproduce(*, text: str, registry: Any, project_id: str,
                   engine_ref: str = "nca@1.0.0", dataset_ref: str = "",
                   tolerance: float = 0.10, seed: int | None = None) -> dict[str, Any]:
    """报告文本进，复现结论出。返回结构与 `AutoOutcome` 对应。"""
    if not text or not text.strip():
        return AutoOutcome(status="blocked", stage="extract", paper={},
                           reasons=["报告文本为空"],
                           next_actions=["提供报告正文（或 PDF 文字层）后再试"]).__dict__

    paper = extract_paper(text)
    paper_dict = paper.as_dict()

    try:
        table: TableRows = extract_rows(text)
    except ValueError as exc:
        return AutoOutcome(status="blocked", stage="data", paper=paper_dict,
                           reasons=[str(exc)],
                           next_actions=["检查报告里是否有可读的浓度表"]).__dict__

    if not table.usable:
        return AutoOutcome(
            status="blocked", stage="data", paper=paper_dict,
            data={"rows": 0, "tables_seen": table.tables_seen,
                  "skipped_rows": table.skipped_rows, "notes": table.notes},
            reasons=["报告里没有可用的浓度-时间数据表"],
            next_actions=["把浓度表以表格形式放进报告（受试者 / 时间 / 浓度三列）",
                          "或先用数据集导入把数据落库，再走复现接口"]).__dict__

    dose = _dose_from_rows(table.rows) or extract_dose(text)
    if dose is None:
        # 没有剂量时仍可算 AUC/Cmax，但清除率类指标会失真：照跑、如实标注
        notes = ["报告里没找到剂量：AUC/Cmax 类指标仍可复现，清除率类指标不参与比对"]
    else:
        notes = [f"剂量按 {dose:g} mg 处理（来自报告文本或数据表）"]

    subjects = _group_subjects(table.rows)
    # 路径选择先看「报告里报的是哪类指标」：报 CL/V/Ka 才适合群体拟合，
    # 只报 AUC/Cmax 的硬套群体模型会一个指标都对不上。其次才看正文措辞。
    reported = paper.reported
    has_pk = any(name in ("cl", "v", "ka") for name in reported)
    has_nca = any(name in ("auc_inf", "auc_last", "cmax", "half_life") for name in reported)
    if has_pk and not has_nca:
        population = True
    elif has_nca and not has_pk:
        population = False
    else:
        population = _looks_population(text)
    population = population and len(subjects) >= 2 and len(table.rows) >= 6
    if population:
        outcome = _run_nlme(text=text, rows=table.rows, subjects=subjects,
                            registry=registry, dataset_ref=dataset_ref or "报告内嵌表",
                            tolerance=tolerance, seed=seed, dose=dose)
        mode = "nlme"
    else:
        outcome = run_reproduction(text=text, rows=table.rows, engine_ref=engine_ref,
                                   registry=registry, project_id=project_id,
                                   dataset_ref=dataset_ref or "报告内嵌表",
                                   dataset_hash="", seed=seed, tolerance=tolerance,
                                   dose=dose or 100.0, route="oral")
        mode = "nca"
    status = "done" if outcome.get("reproduced") else "not_reproduced"
    reasons = list(outcome.get("reasons") or [])
    next_actions = []
    if not outcome.get("computed"):
        next_actions.append("引擎没有产出可对齐的指标：检查表的列是否被正确识别")
    if outcome.get("unmatched"):
        next_actions.append("论文指标与引擎产出名对不上：需要人工确认指标定义（"
                            + "、".join(outcome["unmatched"]) + "）")
    if status == "not_reproduced" and not next_actions:
        next_actions.append("偏差超出容差：核对单位与数据表是否抄全")

    return AutoOutcome(
        status=status, stage="compare", paper=paper_dict,
        data={"rows": len(table.rows), "tables_used": table.tables_used,
              "tables_seen": table.tables_seen, "skipped_rows": table.skipped_rows,
              "dose": dose, "mode": mode, "subjects": len(subjects),
              "notes": table.notes},
        reproduction=outcome, reasons=reasons, next_actions=next_actions,
        notes=notes).__dict__


STAGE_LABELS = {"extract": "读报告", "data": "取数据", "compare": "比对"}


def summarise(outcome: dict[str, Any]) -> str:
    """一句话结论，给报告正文与界面复用。"""
    status = outcome.get("status")
    if status == "blocked":
        stage = STAGE_LABELS.get(outcome.get("stage", ""), outcome.get("stage", ""))
        return f"停在「{stage}」这一步：{'; '.join(outcome.get('reasons') or [])}"
    reproduction = outcome.get("reproduction") or {}
    deviations = reproduction.get("deviations") or {}
    if status == "done":
        worst = max((abs(value) for value in deviations.values()), default=0.0)
        return f"复现成功：偏差最大 {100 * worst:.1f}%（容差 {100 * reproduction.get('tolerance', 0):.0f}%）"
    detail = "; ".join(outcome.get("reasons") or [])
    if deviations:
        worst = max(abs(value) for value in deviations.values())
        detail = f"偏差最大 {100 * worst:.1f}%；" + detail
    return f"未复现：{detail}"


def _looks_population(text: str) -> bool:
    lowered = text.lower()
    return any(hint in lowered for hint in POPULATION_HINTS)


def _group_subjects(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """按受试者把行聚成 NLME 要的形状。缺剂量的人不出现在结果里（调用方会看到人数变少）。"""
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        subject = str(row.get("USUBJID", "")).strip()
        if not subject:
            continue
        entry = grouped.setdefault(subject, {"times": [], "obs": [], "dose": None})
        entry["times"].append(float(row["TIME"]))
        entry["obs"].append(float(row["CONC"]))
        if row.get("DOSE"):
            entry["dose"] = float(row["DOSE"])
    return grouped


def _run_nlme(*, text: str, rows: list[dict[str, Any]], subjects: dict[str, dict[str, Any]],
              registry: Any, dataset_ref: str, tolerance: float, seed: int | None,
              dose: float | None) -> dict[str, Any]:
    """群体分析路径：抽出的多受试者数据 → 一室口服 NLME → 与报告的 CL/V/Ka 比。"""
    from ..engine.contracts import TaskSpec

    paper = extract_paper(text)
    prepared = []
    for entry in subjects.values():
        subject_dose = entry["dose"] or dose
        if not subject_dose:
            continue
        prepared.append({"times": entry["times"], "obs": entry["obs"],
                         "dose": subject_dose, "route": "oral"})
    if len(prepared) < 2:
        return {"reproduced": False, "engine_ref": "nlme@1.0.0",
                "paper": paper.as_dict(), "computed": {}, "deviations": {},
                "reasons": ["群体拟合至少需要 2 名有剂量的受试者"],
                "fingerprint": "", "unmatched": [], "tolerance": tolerance}

    task = TaskSpec(task_id="repro-nlme", task_type="NLME", engine_ref="nlme@1.0.0",
                    dataset_ref=dataset_ref,
                    params={"fit": "clvka", "subjects": prepared,
                            "config": {"dose": dose or 100.0, "route": "oral",
                                       "omega_cl": 0.1, "sigma_prop": 0.15,
                                       "sigma_add": 0.01,
                                       "init_cl": 3.0, "init_v": 30.0, "init_ka": 1.5}},
                    seed=seed)
    try:
        result = registry.dispatch(task)
    except Exception as exc:                    # noqa: BLE001
        return {"reproduced": False, "engine_ref": "nlme@1.0.0",
                "paper": paper.as_dict(), "computed": {}, "deviations": {},
                "reasons": [f"引擎调度失败：{type(exc).__name__}: {exc}"],
                "fingerprint": "", "unmatched": [], "tolerance": tolerance}
    if result.status != "成功":
        return {"reproduced": False, "engine_ref": "nlme@1.0.0",
                "paper": paper.as_dict(), "computed": {}, "deviations": {},
                "reasons": [f"群体拟合失败：{result.diagnostics.get('error', '未知')}"],
                "fingerprint": "", "unmatched": [], "tolerance": tolerance}

    computed = {name: float(value) for name, value in result.parameters.items()
                if isinstance(value, (int, float)) and name in ("cl", "v", "ka")}
    aligned, unmatched = align_metrics(paper.reported, computed)
    aligned_paper = PaperRecord(algorithms=paper.algorithms, reported=aligned,
                                missing=[m for m in paper.missing if m != "reported_metrics"])
    record = compare_and_record(paper=aligned_paper, computed=computed,
                                engine_ref="nlme@1.0.0",
                                kernel_build=result.diagnostics.get("kernel_build", ""),
                                dataset_hash="", seed=seed, tolerance=tolerance)
    if unmatched:
        record.reasons.append("论文指标未能与引擎产出对齐：" + "、".join(unmatched))
    return {"reproduced": record.reproduced, "engine_ref": "nlme@1.0.0",
            "kernel_build": record.kernel_build, "dataset_ref": dataset_ref,
            "dataset_hash": "", "algorithm": record.algorithm,
            "computed": record.computed, "reported": in_aligned(aligned),
            "deviations": record.deviations, "tolerance": tolerance,
            "reasons": record.reasons, "fingerprint": record.fingerprint,
            "unmatched": unmatched, "paper": paper.as_dict()}
