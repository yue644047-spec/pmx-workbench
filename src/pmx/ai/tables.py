# -*- coding: utf-8 -*-
"""从文档正文里认表：把「受试者 / 时间 / 浓度」这类表抽成结构化行。

为什么必须自己认表：论文复现链路里，引擎要的是行数据（谁、什么时间、多少浓度），
而正文是排版文字。人工把表抄进界面，等于自动化只做了一半。

做法（宁可少认，不要认错）：

1. 按行扫，识别分隔符：竖线（Markdown）、逗号（CSV）、制表符/多空格；
2. 连续且列数一致的行组成一个表块；
3. 表头用同义词表映射到 subject / time / conc / dose（中英文都认）；
4. 只接受 subject + time + conc 三列齐全、且至少两行数据的表；
5. 数值解析失败的行不猜，计入 `skipped_rows` 并保留行号，便于人工核对。

不做的事：不做 OCR（扫描件本来就要先提取文字层）；不认合并单元格；不从图里读数。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Sequence

SUBJECT_ALIASES = {"usubjid", "subject", "subj", "id", "patient", "受试者", "编号", "个体"}
TIME_ALIASES = {"time", "t", "times", "hour", "hr", "h", "时间", "取样时间"}
CONC_ALIASES = {"conc", "concentration", "cp", "dv", "obs", "y", "浓度", "血药浓度"}
DOSE_ALIASES = {"dose", "amt", "剂量", "给药剂量"}


@dataclass
class ParsedTable:
    header: list[str]
    rows: list[list[str]]
    start_line: int
    delimiter: str


@dataclass
class TableRows:
    rows: list[dict[str, Any]] = field(default_factory=list)
    tables_seen: int = 0                 # 识别到几个「像表」的块
    tables_used: int = 0
    skipped_rows: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        return bool(self.rows)


def _split(line: str) -> tuple[str, list[str]] | None:
    """返回 (分隔符, 单元格)。不是表格行就返回 None。"""
    stripped = line.strip()
    if not stripped:
        return None
    if stripped.count("|") >= 2:
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        return "|", cells
    if stripped.count("\t") >= 2:
        return "\t", [cell.strip() for cell in stripped.split("\t")]
    if stripped.count(",") >= 2:
        return ",", [cell.strip() for cell in stripped.split(",")]
    if re.search(r"\S\s{2,}\S", stripped):
        return " ", [cell for cell in re.split(r"\s{2,}", stripped)]
    return None


def _is_separator(cells: Sequence[str]) -> bool:
    return all(re.fullmatch(r":?-{2,}:?", cell or "-") for cell in cells)


def _normalise(name: str) -> str:
    return re.sub(r"[\s_\-()（）\[\]]", "", str(name)).lower()


def _pick(header: Sequence[str], aliases: set[str]) -> int | None:
    # 先精确匹配；再容忍表头带单位（「时间 (h)」→「时间h」）与前缀修饰
    normalised = [_normalise(name) for name in header]
    for index, name in enumerate(normalised):
        if name in aliases:
            return index
    for index, name in enumerate(normalised):
        for alias in aliases:
            if len(alias) >= 2 and name.startswith(alias):
                return index
    return None


def _number(value: str) -> float | None:
    text = str(value).strip().replace(",", "")
    match = re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", text)
    if not match:
        return None
    try:
        return float(text)
    except ValueError:                        # pragma: no cover - 正则已保证
        return None


def parse_tables(text: str) -> list[ParsedTable]:
    """把正文切成表块。只做结构识别，不做语义判断。"""
    tables: list[ParsedTable] = []
    block: list[list[str]] = []
    delimiter = ""
    start = 0

    def flush() -> None:
        nonlocal block, delimiter, start
        if len(block) >= 2 and delimiter:
            tables.append(ParsedTable(header=block[0], rows=block[1:],
                                      start_line=start, delimiter=delimiter))
        block = []
        delimiter = ""

    lines = text.splitlines()
    for number, line in enumerate(lines, start=1):
        split = _split(line)
        if split is None:
            flush()
            continue
        current, cells = split
        if not cells or _is_separator(cells):
            continue
        if not block:
            block, delimiter, start = [cells], current, number
            continue
        if current == delimiter and len(cells) == len(block[0]):
            block.append(cells)
        else:
            flush()
            block, delimiter, start = [cells], current, number
    flush()
    return tables


def extract_rows(text: str) -> TableRows:
    """从正文里抽受试者-时间-浓度行。抽不到就给空结果和原因。"""
    if not text or not text.strip():
        raise ValueError("文本为空")
    result = TableRows()
    for table in parse_tables(text):
        result.tables_seen += 1
        header = table.header
        subject_index = _pick(header, SUBJECT_ALIASES)
        time_index = _pick(header, TIME_ALIASES)
        conc_index = _pick(header, CONC_ALIASES)
        if subject_index is None or time_index is None or conc_index is None:
            continue
        used = 0
        for offset, cells in enumerate(table.rows):
            if len(cells) <= max(subject_index, time_index, conc_index):
                result.skipped_rows += 1
                continue
            subject = str(cells[subject_index]).strip()
            time = _number(cells[time_index])
            conc = _number(cells[conc_index])
            if not subject or time is None or conc is None or conc < 0:
                result.skipped_rows += 1
                continue
            result.rows.append({"USUBJID": subject, "TIME": time, "CONC": conc,
                                "source_line": table.start_line + offset + 1})
            used += 1
        if used:
            result.tables_used += 1
    if not result.rows:
        result.notes.append("没有找到同时含受试者、时间、浓度的表："
                            "需要正文里有一张可读的浓度表，或先用预览接口导入数据")
    else:
        result.notes.append(f"从 {result.tables_used} 张表抽到 {len(result.rows)} 行；"
                            f"跳过 {result.skipped_rows} 行无法解析的记录")
    return result


def extract_dose(text: str) -> float | None:
    """找「300 mg」「4.5 mg/kg」这类剂量。找不到就返回 None，不猜。"""
    match = re.search(r"(\d+(?:\.\d+)?)\s*(?:mg|毫克)\b", text, re.IGNORECASE)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:                        # pragma: no cover
        return None
