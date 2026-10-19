# -*- coding: utf-8 -*-
"""申报包打包（REG-03 的最小闭环）：define.xml + 数据集 CSV + 说明。

格式选择与代价（写清楚，免得被当成完整递交包）：

- 数据集用 **CSV**，不是 XPT。CDISC 递交要求 XPT（SAS Transport v5），
  本项目只有 XPT 读取与格式校验、没有写出；这里用 CSV 是为了让内部评审
  能直接打开看内容，**不能当成监管可接受的传输格式**。
- 包内 README.txt 会把这条限制写在最前面，避免包流出后没人记得。
"""

from __future__ import annotations

import csv
import io
import zipfile
from typing import Sequence

from .adam import AdamDataset
from .define import build_define_xml

README = """PMX Workbench 数据包（内部评审用，不是监管递交包）

包含内容
- define.xml        数据集的元数据（Define-XML 2.1，仅核心项）
- datasets/*.csv    数据集内容（UTF-8，逗号分隔）

已知限制（必须读）
1. 数据集是 CSV，不是 XPT。CDISC 递交要求 SAS Transport v5（XPT），
   本项目只有 XPT 的读取与格式校验，尚无写出能力。
2. 只有分析域（ADPC）的核心变量，没有 ADSL/ADTTE，也没有 SEND。
3. Define-XML 未含 codelist（受控术语）、ValueListDef、MethodDef 与 Leaf 引用。

在补齐以上三项之前，本包只能用于内部评审与流程演练。
"""


def build_package(datasets: Sequence[AdamDataset], *, study_id: str,
                  study_name: str = "") -> bytes:
    """返回 zip 字节流。"""
    if not datasets:
        raise ValueError("至少需要一个数据集才能打包")
    define_xml = build_define_xml(datasets, study_id=study_id, study_name=study_name)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", README)
        archive.writestr("define.xml", define_xml)
        for dataset in datasets:
            archive.writestr(f"datasets/{dataset.name.lower()}.csv",
                             _to_csv(dataset))
    return buffer.getvalue()


def _to_csv(dataset: AdamDataset) -> str:
    """按变量顺序写 CSV；缺失值写空串，不写 None。"""
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=dataset.columns, extrasaction="ignore",
                            lineterminator="\n")
    writer.writeheader()
    for row in dataset.rows:
        writer.writerow({key: _cell(row.get(key)) for key in dataset.columns})
    return stream.getvalue()


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        # 避免 6.4 变成 6.4000000000000004 之类的浮点尾巴
        return f"{value:g}"
    return str(value)
