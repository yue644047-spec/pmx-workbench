# -*- coding: utf-8 -*-
"""申报包打包（REG-03 的最小闭环）：define.xml + 数据集 XPT + 说明。

传输格式用 **SAS Transport v5（XPT）**：CDISC 递交要求的就是它。
写出器是本平台自研（`src/pmx/dat/xpt.py`），已做「写入 → 读回」自洽验证，
但**尚未在 SAS/NONMEM 真机上验证互操作性**——这条限制写在包内 README 第一屏，
不能因为换成了 XPT 就当成「已可递交」。

仍未覆盖：只有 ADPC 一个域（无 ADSL/ADTTE/ADLB/SEND）；
Define-XML 未含 codelist、ValueListDef、MethodDef 与 Leaf 引用。
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from typing import Sequence

from ..dat.xpt import XptColumn, write_xpt
from .adam import AdamDataset
from .define import build_define_xml

README = """PMX Workbench 数据包（内部评审用，不是监管递交包）

包含内容
- define.xml        数据集的元数据（Define-XML 2.1，含 def:leaf 与 PARAMCD 受控术语）
- datasets/*.xpt    数据集内容（SAS Transport v5）
- checksums.sha256  数据集文件的 SHA-256 清单

已知限制（必须读）
1. XPT 为本平台自研写出；写入→读回的自洽性已验证，
   **尚未在 SAS / NONMEM 真机上验证互操作性**，因此不能声称「可直接递交」。
2. 只有分析域（ADPC）的核心变量，没有 ADSL/ADTTE，也没有 SEND。
3. Define-XML 未含 ValueListDef、MethodDef 与 WhereClauseDef；PARAMCD 的 codelist
   由数据实际取值生成，不是官方 CT 全集的子集声明。
4. 包内不附 CSV；需要直接查看内容时，用平台的预览/导出功能。

在补齐以上限制之前，本包只能用于内部评审与流程演练。
"""


def build_package(datasets: Sequence[AdamDataset], *, study_id: str,
                  study_name: str = "") -> bytes:
    """返回 zip 字节流。"""
    if not datasets:
        raise ValueError("至少需要一个数据集才能打包")
    files = {f"datasets/{dataset.name.lower()}.xpt": _to_xpt(dataset)
             for dataset in datasets}
    leaves = {dataset.name: {"href": f"datasets/{dataset.name.lower()}.xpt",
                             "title": f"{dataset.name.lower()}.xpt"}
              for dataset in datasets}
    define_xml = build_define_xml(datasets, study_id=study_id, study_name=study_name,
                                  leaves=leaves)
    checksums = "".join(f"{hashlib.sha256(blob).hexdigest()}  {name}\n"
                        for name, blob in sorted(files.items()))

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", README)
        archive.writestr("define.xml", define_xml)
        archive.writestr("checksums.sha256", checksums)
        for name, blob in files.items():
            archive.writestr(name, blob)
    return buffer.getvalue()


def _to_xpt(dataset: AdamDataset) -> bytes:
    """按 ADaM 变量声明映射 XPT 列：文本用声明长度，数值统一 8 字节。"""
    columns: list[XptColumn] = []
    for variable in dataset.variables:
        if variable.data_type == "text":
            length = int(variable.length) if (variable.length or "").isdigit() else 40
            columns.append(XptColumn(name=variable.name, type="char", length=length,
                                     label=variable.label))
        else:
            columns.append(XptColumn(name=variable.name, type="num", length=8,
                                     label=variable.label))
    return write_xpt(dataset_name=dataset.name.upper(), columns=columns, rows=dataset.rows)
