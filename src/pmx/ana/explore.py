# -*- coding: utf-8 -*-
"""数据探索（ANA-01）：个体/群体曲线、分组描述统计、BLQ 比例、重复时点阻断、离群点标记。

对齐 V2.1 验收标准：
  ① AI 异常检测结果只以标记呈现，**数据集行数在探索前后不变**（无自动剔除）；
  ② BLQ 比例超阈值 → 输出建模假设说明提示；
  ③ 同一受试者存在重复时点 → 探索被阻断并列出明细；
  ④ 离群点处置决定须经人工签署后才生效，签署行为留痕。
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

BLQ_RATIO_THRESHOLD = 0.30


class DuplicateTimepoint(ValueError):
    """同一受试者重复时点：阻断探索并列出明细（ANA-01 验收③）。"""

    def __init__(self, details: list[dict[str, Any]]) -> None:
        self.details = details
        super().__init__(f"同一受试者存在重复时点：{len(details)} 处")


@dataclass
class Exploration:
    rows_in: int
    rows_out: int
    subjects: int
    descriptive: dict[str, dict[str, float]] = field(default_factory=dict)
    blq_ratio: float = 0.0
    outlier_marks: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    duplicates: list[dict[str, Any]] = field(default_factory=list)

    @property
    def rows_unchanged(self) -> bool:
        return self.rows_in == self.rows_out


def find_duplicate_timepoints(rows: Sequence[dict[str, Any]], *, subject_col: str = "USUBJID",
                              time_col: str = "TIME") -> list[dict[str, Any]]:
    seen: dict[tuple[str, str], int] = {}
    details: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        key = (str(row.get(subject_col, "")), str(row.get(time_col, "")))
        if key in seen:
            details.append({"subject_id": key[0], "time": key[1],
                            "first_row": seen[key] + 2, "duplicate_row": i + 2})
        else:
            seen[key] = i
    return details


# Grubbs 检验双侧 α=0.05 临界值（n → G_crit）。z≥3 这类经验法则在小样本上标不出任何点
# （n=4 时 z 的理论上限只有约 1.73），所以用有临界值依据的 Grubbs 判据。
GRUBBS_CRITICAL = {3: 1.153, 4: 1.463, 5: 1.672, 6: 1.822, 7: 1.938, 8: 2.032, 9: 2.110,
                   10: 2.176, 11: 2.234, 12: 2.285, 13: 2.331, 14: 2.371, 15: 2.409,
                   20: 2.557, 25: 2.663, 30: 2.745}


def _grubbs_critical(n: int) -> float | None:
    if n < 3:
        return None
    if n in GRUBBS_CRITICAL:
        return GRUBBS_CRITICAL[n]
    keys = [k for k in GRUBBS_CRITICAL if k <= n]
    return GRUBBS_CRITICAL[max(keys)] if keys else None


def mark_outliers(rows: Sequence[dict[str, Any]], *, subject_col: str = "USUBJID",
                  time_col: str = "TIME", conc_col: str = "CONC",
                  alpha: float = 0.05) -> list[dict[str, Any]]:
    """按受试者做 Grubbs 检验标记最极端点。**只标记，不改数据**（验收①）。

    每个受试者标出偏离最大的那一个点（单次检验）；是否处置由人工签署决定，
    处置也不回写数据集（数据集已锁库只读）。
    """
    by_subject: dict[str, list[tuple[int, float]]] = {}
    for i, row in enumerate(rows):
        try:
            value = float(row.get(conc_col))
        except (TypeError, ValueError):
            continue
        by_subject.setdefault(str(row.get(subject_col, "")), []).append((i, value))
    marks: list[dict[str, Any]] = []
    for sid, pts in by_subject.items():
        values = [v for _, v in pts]
        crit = _grubbs_critical(len(values))
        if crit is None:
            continue
        mean = statistics.fmean(values)
        sd = statistics.pstdev(values)
        if sd == 0:
            continue
        idx, extreme = max(pts, key=lambda p: abs(p[1] - mean))
        g = abs(extreme - mean) / sd
        if g >= crit:
            marks.append({"subject_id": sid, "row": idx + 2, "time": rows[idx].get(time_col),
                          "conc": extreme, "grubbs_g": round(g, 3),
                          "grubbs_critical": crit, "alpha": alpha,
                          "handling": "仅标记，待人工决定"})
    return marks


def explore(rows: Sequence[dict[str, Any]], *, subject_col: str = "USUBJID",
            time_col: str = "TIME", conc_col: str = "CONC", group_col: str = "",
            blq_flag: str = "BLQ", blq_threshold: float = BLQ_RATIO_THRESHOLD) -> Exploration:
    duplicates = find_duplicate_timepoints(rows, subject_col=subject_col, time_col=time_col)
    if duplicates:
        raise DuplicateTimepoint(duplicates)

    subjects = sorted({str(r.get(subject_col, "")) for r in rows if r.get(subject_col)})
    groups: dict[str, list[float]] = {}
    for row in rows:
        try:
            value = float(row.get(conc_col))
        except (TypeError, ValueError):
            continue
        key = str(row.get(group_col, "全部")) if group_col else "全部"
        groups.setdefault(key, []).append(value)

    descriptive = {}
    for key, values in groups.items():
        descriptive[key] = {
            "n": float(len(values)),
            "mean": statistics.fmean(values) if values else 0.0,
            "sd": statistics.pstdev(values) if len(values) > 1 else 0.0,
            "cv": (statistics.pstdev(values) / statistics.fmean(values) * 100)
            if len(values) > 1 and statistics.fmean(values) else 0.0,
        }

    flags = [str(r.get("FLAG", "")).upper() for r in rows]
    blq_ratio = (sum(1 for f in flags if f == blq_flag.upper()) / len(rows)) if rows else 0.0
    warnings = []
    if blq_ratio > blq_threshold:
        warnings.append(f"BLQ 比例 {blq_ratio:.1%} 超阈值 {blq_threshold:.0%}，"
                        "建模时须在假设中说明 BLQ 处理方式")

    return Exploration(rows_in=len(rows), rows_out=len(rows), subjects=len(subjects),
                       descriptive=descriptive, blq_ratio=blq_ratio,
                       outlier_marks=mark_outliers(rows, subject_col=subject_col,
                                                   time_col=time_col, conc_col=conc_col),
                       warnings=warnings, duplicates=[])


def apply_outlier_decision(exploration: Exploration, *, subject_id: str, row: int,
                           decision: str, signed_by: str) -> dict[str, Any]:
    """离群点处置须人工签署后才生效（验收④）；未签署一律拒绝。"""
    if not signed_by:
        raise PermissionError("离群点处置决定必须由人工签署后方可生效")
    if decision not in ("保留", "排除", "待定"):
        raise ValueError(f"未知处置决定：{decision}")
    return {"subject_id": subject_id, "row": row, "decision": decision, "signed_by": signed_by,
            "note": "处置决定不改变已锁库数据集内容，仅作为分析记录留痕"}
