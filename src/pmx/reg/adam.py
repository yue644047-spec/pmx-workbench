# -*- coding: utf-8 -*-
"""ADaM 数据集构建（REG-01 的最小闭环）。

范围先说清楚，免得被当成完整申报：

- 只做 **ADPC**（分析用浓度数据）一个域，变量取 ADaM IG 1.1 里该域的核心项；
- 不做 ADSL/ADTTE/ADLB，也不做 SEND（非临床）；
- 导出格式是 CSV，不是 XPT。**真实的 CDISC 递交需要 XPT（SAS Transport v5）**，
  我们目前只有 XPT 的读取与格式校验，没有写出（见清单 P1-BE-09），
  所以这个包在监管递交意义上还不完备，只能用于内部评审与占位。

变量口径（每条都能对到 ADaM IG）：

| 变量 | 含义 | 来源 |
| --- | --- | --- |
| STUDYID | 研究编号 | 调用方传入 |
| USUBJID | 受试者唯一编号 | 原始行 `USUBJID` |
| PARAMCD / PARAM | 参数代码 / 全称 | 固定 CONC |
| AVAL / AVALU | 分析值 / 单位 | 原始行 `CONC` / 调用方传入 |
| NFRLT | 名义相对时间 | 原始行 `TIME` |
| ATPT | 分析时点描述 | 由 NFRLT 生成 |
| ADOSE | 实际剂量 | 原始行 `DOSE`（有则填） |
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence


class AdamError(ValueError):
    """输入无法构成合法的 ADaM 数据集。"""


@dataclass(frozen=True)
class Variable:
    name: str
    label: str
    data_type: str                 # text | float | integer
    length: str = ""
    origin: str = "Derived"
    role: str = ""


@dataclass
class AdamDataset:
    name: str                      # 数据集名，如 ADPC
    label: str
    domain: str                    # 域，如 ADPC
    structure: str                 # 一行代表什么
    variables: list[Variable]
    rows: list[dict[str, Any]] = field(default_factory=list)

    @property
    def columns(self) -> list[str]:
        return [variable.name for variable in self.variables]

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "label": self.label, "domain": self.domain,
                "structure": self.structure,
                "variables": [{"name": v.name, "label": v.label, "data_type": v.data_type,
                               "length": v.length, "origin": v.origin, "role": v.role}
                              for v in self.variables],
                "row_count": len(self.rows), "columns": self.columns}


ADPC_VARIABLES = [
    Variable("STUDYID", "研究编号", "text", "20", "Assigned"),
    Variable("USUBJID", "受试者唯一编号", "text", "40", "Derived"),
    Variable("PARAMCD", "参数代码", "text", "8", "Assigned"),
    Variable("PARAM", "参数名称", "text", "40", "Assigned"),
    Variable("AVAL", "分析值", "float", "", "Derived", "Result"),
    Variable("AVALU", "分析值单位", "text", "20", "Assigned"),
    Variable("NFRLT", "名义相对时间（小时）", "float", "", "Derived", "Timing"),
    Variable("ATPT", "分析时点描述", "text", "20", "Derived", "Timing"),
    Variable("ADOSE", "剂量", "float", "", "Derived", "Grouping"),
    Variable("PARAMN", "参数序号", "integer", "", "Assigned"),
]


def build_adpc(rows: Sequence[dict[str, Any]], *, study_id: str, param_code: str = "CONC",
               param_label: str = "Concentration", unit: str = "ng/mL") -> AdamDataset:
    """把长表（USUBJID/TIME/CONC）转成 ADPC。"""
    if not rows:
        raise AdamError("没有可转换的浓度数据")
    if not study_id.strip():
        raise AdamError("STUDYID 不能为空")

    records: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        subject = str(row.get("USUBJID", "")).strip()
        if not subject:
            raise AdamError(f"第 {index} 行缺少 USUBJID")
        try:
            time = float(row["TIME"])
            value = float(row["CONC"])
        except (KeyError, TypeError, ValueError) as exc:
            raise AdamError(f"第 {index} 行 TIME/CONC 不是数值：{exc}") from exc
        record = {"STUDYID": study_id, "USUBJID": subject, "PARAMCD": param_code,
                  "PARAM": param_label, "AVAL": value, "AVALU": unit,
                  "NFRLT": time, "ATPT": _timepoint_label(time), "PARAMN": 1}
        dose = row.get("DOSE")
        if dose not in (None, ""):
            try:
                record["ADOSE"] = float(dose)
            except (TypeError, ValueError) as exc:
                raise AdamError(f"第 {index} 行 DOSE 不是数值：{exc}") from exc
        records.append(record)

    records.sort(key=lambda item: (item["USUBJID"], item["NFRLT"]))
    return AdamDataset(name="ADPC", label="分析用浓度数据", domain="ADPC",
                       structure="每受试者每时点一条记录",
                       variables=list(ADPC_VARIABLES), rows=records)


def _timepoint_label(time: float) -> str:
    """时点标签：0 写「0h」，其余保留必要的精度。"""
    if time == int(time):
        return f"{int(time)}h"
    return f"{time:g}h"
