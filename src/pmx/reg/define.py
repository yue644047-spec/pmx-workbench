# -*- coding: utf-8 -*-
"""Define-XML 2.1 生成（REG-02 的最小闭环）。

生成范围：数据集、变量、来源、**数据文件 Leaf 引用**与 **PARAMCD 受控术语**。
仍不生成 WhereClauseDef / ValueListDef / MethodDef / AnnotatedCRF。

Leaf 只写 `xlink:href` 与标题（规范里 leaf 没有校验和字段）；
文件完整性放在包内的 `checksums.sha256` 清单里，不往标准元素上硬塞自定义属性。

命名空间按 CDISC 规范固定：
- ODM 1.3.2（Define-XML 2.1 的宿主）
- def 2.1（Define 扩展）
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Sequence

from .adam import AdamDataset

ODM_NS = "http://www.cdisc.org/ns/odm/v1.3"
DEF_NS = "http://www.cdisc.org/ns/def/v2.1"
XLINK_NS = "http://www.w3.org/1999/xlink"

ET.register_namespace("", ODM_NS)
ET.register_namespace("def", DEF_NS)
ET.register_namespace("xlink", XLINK_NS)

_DEF = f"{{{DEF_NS}}}"
_DATA_TYPE = {"text": "text", "float": "float", "integer": "integer"}


def build_define_xml(datasets: Sequence[AdamDataset], *, study_id: str,
                     study_name: str = "", standard: str = "ADaM-IG",
                     standard_version: str = "1.1",
                     leaves: dict[str, dict[str, str]] | None = None) -> str:
    """生成 Define-XML 2.1 文本。

    `leaves`：数据集名 → {"href": "datasets/adpc.xpt", "title": "adpc.xpt"}。
    """
    if not datasets:
        raise ValueError("至少需要一个数据集才能生成 Define-XML")

    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    root = ET.Element(f"{{{ODM_NS}}}ODM", {
        "ODMVersion": "1.3.2",
        "FileOID": f"DEF.{study_id}.{now[:10].replace('-', '')}",
        "CreationDateTime": now,
        "FileType": "Snapshot",
        f"{_DEF}DefineVersion": "2.1.0",
        f"{_DEF}Context": "Other",
    })
    study = ET.SubElement(root, f"{{{ODM_NS}}}Study", {"OID": f"STD.{study_id}"})
    globals_ = ET.SubElement(study, f"{{{ODM_NS}}}GlobalVariables")
    _text(globals_, "StudyName", study_name or study_id)
    _text(globals_, "StudyDescription", study_name or study_id)
    _text(globals_, "ProtocolName", study_id)

    meta = ET.SubElement(study, f"{{{ODM_NS}}}MetaDataVersion",
                         {"OID": "MDV.1", "Name": f"{study_name or study_id} 数据集元数据"})

    standards = ET.SubElement(meta, f"{_DEF}Standards")
    ET.SubElement(standards, f"{_DEF}Standard",
                  {"OID": f"STD.{standard}", "Name": standard, "Version": standard_version})

    for dataset in datasets:
        group = ET.SubElement(meta, f"{{{ODM_NS}}}ItemGroupDef", {
            "OID": f"IG.{dataset.name}",
            "Name": dataset.name,
            "SASDatasetName": dataset.name,
            "Purpose": "Analysis",
            "IsReferenceData": "No",
            f"{_DEF}Structure": dataset.structure,
            f"{_DEF}Class": dataset.domain,
        })
        description = ET.SubElement(group, f"{{{ODM_NS}}}Description")
        _translated(description, dataset.label)
        leaf = (leaves or {}).get(dataset.name)
        if leaf:
            leaf_element = ET.SubElement(group, f"{_DEF}leaf",
                                         {f"{{{XLINK_NS}}}href": leaf["href"]})
            ET.SubElement(leaf_element, f"{_DEF}title").text = leaf.get(
                "title", leaf["href"].rsplit("/", 1)[-1])
        for variable in dataset.variables:
            ET.SubElement(group, f"{{{ODM_NS}}}ItemRef",
                          {"ItemOID": f"IT.{dataset.name}.{variable.name}", "Mandatory": "Yes"})

    code_map = _param_codelist(datasets)
    for dataset in datasets:
        for variable in dataset.variables:
            item = ET.SubElement(meta, f"{{{ODM_NS}}}ItemDef", {
                "OID": f"IT.{dataset.name}.{variable.name}",
                "Name": variable.name,
                "DataType": _DATA_TYPE.get(variable.data_type, "text"),
                **({"Length": variable.length} if variable.length else {}),
            })
            description = ET.SubElement(item, f"{{{ODM_NS}}}Description")
            _translated(description, variable.label)
            if variable.name == "PARAMCD" and code_map:
                ET.SubElement(item, f"{{{ODM_NS}}}CodeListRef",
                              {"CodeListOID": "CL.PARAMCD"})
            ET.SubElement(item, f"{_DEF}Origin", {"Type": variable.origin})

    if code_map:
        code_list = ET.SubElement(meta, f"{{{ODM_NS}}}CodeList", {
            "OID": "CL.PARAMCD", "Name": "PARAMCD", "DataType": "text"})
        for code, label in code_map.items():
            item = ET.SubElement(code_list, f"{{{ODM_NS}}}CodeListItem",
                                 {"CodedValue": code})
            _translated(ET.SubElement(item, f"{{{ODM_NS}}}Decode"), label)

    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def _param_codelist(datasets: Sequence[AdamDataset]) -> dict[str, str]:
    """从数据里收集 PARAMCD → PARAM 的受控术语。

    不硬编码 CT：同一代码在不同研究里可能对应不同全称，
    以数据实际配对为准；同一代码出现多个全称时保留第一次（后续冲突交给数据校验）。
    """
    mapping: dict[str, str] = {}
    for dataset in datasets:
        if "PARAMCD" not in dataset.columns:
            continue
        for row in dataset.rows:
            code = row.get("PARAMCD")
            if code in (None, ""):
                continue
            mapping.setdefault(str(code), str(row.get("PARAM") or code))
    return mapping


def _text(parent: ET.Element, tag: str, value: str) -> ET.Element:
    element = ET.SubElement(parent, f"{{{ODM_NS}}}{tag}")
    element.text = value
    return element


def _translated(parent: ET.Element, value: str) -> None:
    ET.SubElement(parent, f"{{{ODM_NS}}}TranslatedText",
                  {"{http://www.w3.org/XML/1998/namespace}lang": "zh-CN"}).text = value
