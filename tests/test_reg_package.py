# -*- coding: utf-8 -*-
"""REG 最小闭环的验收：ADaM 结构、Define-XML 与包内容三者必须一致。

判据：
- ADPC 的必需变量齐全，值映射正确；
- Define-XML 能解析、命名空间正确，且**变量集合与数据集列一一对应**
  （元数据与数据不一致是申报里最常见也最致命的错）；
- 包内文件齐全，XPT 列顺序与 define 的 ItemRef 顺序一致，数值往返一致。
"""

from __future__ import annotations

import hashlib
import io
import zipfile
import xml.etree.ElementTree as ET

import pytest

from pmx.dat.xpt import read_xpt
from pmx.reg.adam import AdamError, build_adpc
from pmx.reg.define import DEF_NS, ODM_NS, XLINK_NS, build_define_xml
from pmx.reg.package import build_package

ODM = f"{{{ODM_NS}}}"
DEF = f"{{{DEF_NS}}}"
XLINK = f"{{{XLINK_NS}}}"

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


def test_define_xml带leaf与PARAMCD受控术语():
    dataset = build_adpc(ROWS, study_id="PMX-001")
    _, plain = _parse(dataset)
    assert plain.find(f".//{DEF}leaf") is None      # 不给 leaves 时不凭空写文件引用

    text = build_define_xml([dataset], study_id="PMX-001",
                            leaves={"ADPC": {"href": "datasets/adpc.xpt",
                                             "title": "adpc.xpt"}})
    root = ET.fromstring(text)
    leaf = root.find(f".//{DEF}leaf")
    assert leaf is not None
    assert leaf.attrib[f"{XLINK}href"] == "datasets/adpc.xpt"
    assert leaf.find(f"{DEF}title").text == "adpc.xpt"

    code_list = root.find(f".//{ODM}CodeList")
    assert code_list.attrib["OID"] == "CL.PARAMCD"
    coded = code_list.find(f"{ODM}CodeListItem")
    assert coded.attrib["CodedValue"] == "CONC"
    assert coded.find(f"{ODM}Decode/{ODM}TranslatedText").text == "Concentration"
    paramcd = next(item for item in root.findall(f".//{ODM}ItemDef")
                   if item.attrib["Name"] == "PARAMCD")
    reference = paramcd.find(f"{ODM}CodeListRef")
    assert reference is not None and reference.attrib["CodeListOID"] == "CL.PARAMCD"


def test_没有数据集时拒绝生成():
    with pytest.raises(ValueError):
        build_define_xml([], study_id="X")


# ---------------- 包 ----------------

def test_包内文件齐全且XPT列顺序与define一致():
    dataset = build_adpc(ROWS, study_id="PMX-001")
    payload = build_package([dataset], study_id="PMX-001")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = set(archive.namelist())
        assert {"README.txt", "define.xml", "checksums.sha256",
                "datasets/adpc.xpt"} <= names
        readme = archive.read("README.txt").decode("utf-8")
        assert "XPT" in readme and "互操作性" in readme   # 未验证的限制必须写在包里
        xpt_blob = archive.read("datasets/adpc.xpt")
        checksums = archive.read("checksums.sha256").decode("utf-8")
        define_text = archive.read("define.xml").decode("utf-8")

    assert f"{hashlib.sha256(xpt_blob).hexdigest()}  datasets/adpc.xpt" in checksums
    columns, rows = read_xpt(xpt_blob)
    assert [column.name for column in columns] == dataset.columns
    assert len(rows) == len(ROWS)
    assert rows[0]["USUBJID"] == "S1" and rows[0]["NFRLT"] == pytest.approx(0.0)
    assert rows[1]["NFRLT"] == pytest.approx(0.5)
    assert rows[1]["AVAL"] == pytest.approx(8.2)
    assert rows[0]["PARAMCD"] == "CONC" and rows[0]["PARAMN"] == 1

    root = ET.fromstring(define_text)
    refs = [ref.attrib["ItemOID"].rsplit(".", 1)[-1]
            for ref in root.find(f".//{ODM}ItemGroupDef").findall(f"{ODM}ItemRef")]
    assert refs == [column.name for column in columns]
    leaf = root.find(f".//{DEF}leaf")
    assert leaf is not None
    assert leaf.attrib[f"{XLINK}href"] == "datasets/adpc.xpt"


def test_XPT数值往返一致且缺失值不写成零():
    dataset = build_adpc([{"USUBJID": "S1", "TIME": 6.4, "CONC": 6.4},
                          {"USUBJID": "S1", "TIME": 1, "CONC": 1.0}], study_id="X")
    payload = build_package([dataset], study_id="X")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        _, rows = read_xpt(archive.read("datasets/adpc.xpt"))

    target = next(row for row in rows if abs(row["NFRLT"] - 6.4) < 1e-9)
    assert target["AVAL"] == pytest.approx(6.4, rel=1e-12)
    # 没有 DOSE 的行必须读回缺失（None），不能被写成 0
    assert all(row["ADOSE"] is None for row in rows)
