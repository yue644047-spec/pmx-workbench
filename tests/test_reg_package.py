# -*- coding: utf-8 -*-
"""REG 最小闭环的验收：ADaM 结构、Define-XML 与包内容三者必须一致。

判据：
- ADPC 的必需变量齐全，值映射正确；
- Define-XML 能解析、命名空间正确，且**变量集合与数据集列一一对应**
  （元数据与数据不一致是申报里最常见也最致命的错）；
- 包内文件齐全，CSV 列顺序与 define 的 ItemRef 顺序一致。
"""

from __future__ import annotations

import io
import zipfile
import xml.etree.ElementTree as ET

import pytest

from pmx.reg.adam import AdamError, build_adpc
from pmx.reg.define import DEF_NS, ODM_NS, build_define_xml
from pmx.reg.package import build_package

ODM = f"{{{ODM_NS}}}"
DEF = f"{{{DEF_NS}}}"

ROWS = [
    {"USUBJID": "S1", "TIME": 0.5, "CONC": 8.2, "DOSE": 100},
    {"USUBJID": "S1", "TIME": 0, "CONC": 0.0, "DOSE": 100},
    {"USUBJID": "S2", "TIME": 4, "CONC": 5.1, "DOSE": 100},
]


def test_ADPC必需变量齐全且按受试者时间排序():
    dataset = build_adpc(ROWS, study_id="PMX-001")
    assert dataset.name == "ADPC"
    assert dataset.columns[:6] == ["STUDYID", "USUBJID", "PARAMCD", "PARAM", "AVAL", "AVALU"]
    assert dataset.rows[0]["USUBJID"] == "S1" and dataset.rows[0]["NFRLT"] == 0.0
    assert dataset.rows[1]["NFRLT"] == 0.5
    assert dataset.rows[0]["ATPT"] == "0h"
    assert dataset.rows[1]["ATPT"] == "0.5h"
    assert dataset.rows[2]["USUBJID"] == "S2"


def test_缺受试者编号时报错():
    with pytest.raises(AdamError, match="USUBJID"):
        build_adpc([{"TIME": 1, "CONC": 1.0}], study_id="X")


def test_非数值浓度时报错():
    with pytest.raises(AdamError, match="数值"):
        build_adpc([{"USUBJID": "S1", "TIME": 1, "CONC": "abc"}], study_id="X")


def test_空数据报错():
    with pytest.raises(AdamError):
        build_adpc([], study_id="X")


# ---------------- Define-XML ----------------

def _parse(dataset, study_id="PMX-001"):
    text = build_define_xml([dataset], study_id=study_id)
    return text, ET.fromstring(text)


def test_define_xml命名空间与版本正确():
    dataset = build_adpc(ROWS, study_id="PMX-001")
    text, root = _parse(dataset)
    assert root.tag == f"{ODM}ODM"
    assert root.attrib["ODMVersion"] == "1.3.2"
    assert root.attrib[f"{DEF}DefineVersion"] == "2.1.0"
    assert "xmlns:def" in text
    standard = root.find(f".//{DEF}Standard")
    assert standard.attrib["Name"] == "ADaM-IG"


def test_define_xml的变量与数据集列一一对应():
    dataset = build_adpc(ROWS, study_id="PMX-001")
    _, root = _parse(dataset)
    group = root.find(f".//{ODM}ItemGroupDef")
    refs = [ref.attrib["ItemOID"].rsplit(".", 1)[-1] for ref in group.findall(f"{ODM}ItemRef")]
    assert refs == dataset.columns

    defined = {item.attrib["Name"] for item in root.findall(f".//{ODM}ItemDef")}
    assert defined == set(dataset.columns)
    # 每个变量都要有来源（Assigned/Derived），否则评审无法追溯
    for item in root.findall(f".//{ODM}ItemDef"):
        origin = item.find(f"{DEF}Origin")
        assert origin is not None and origin.attrib["Type"] in {"Assigned", "Derived"}


def test_没有数据集时拒绝生成():
    with pytest.raises(ValueError):
        build_define_xml([], study_id="X")


# ---------------- 包 ----------------

def test_包内文件齐全且CSV列顺序与define一致():
    dataset = build_adpc(ROWS, study_id="PMX-001")
    payload = build_package([dataset], study_id="PMX-001")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = set(archive.namelist())
        assert {"README.txt", "define.xml", "datasets/adpc.csv"} <= names
        assert "XPT" in archive.read("README.txt").decode("utf-8")   # 限制必须写在包里
        csv_text = archive.read("datasets/adpc.csv").decode("utf-8")
        define_text = archive.read("define.xml").decode("utf-8")

    header = csv_text.splitlines()[0].split(",")
    assert header == dataset.columns
    root = ET.fromstring(define_text)
    refs = [ref.attrib["ItemOID"].rsplit(".", 1)[-1]
            for ref in root.find(f".//{ODM}ItemGroupDef").findall(f"{ODM}ItemRef")]
    assert refs == header
    assert len(csv_text.strip().splitlines()) == len(ROWS) + 1


def test_包不写浮点尾巴():
    dataset = build_adpc([{"USUBJID": "S1", "TIME": 6.4, "CONC": 6.4}], study_id="X")
    payload = build_package([dataset], study_id="X")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        text = archive.read("datasets/adpc.csv").decode("utf-8")
    assert "6.4000000000000004" not in text
    assert "6.4" in text
