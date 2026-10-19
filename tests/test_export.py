# -*- coding: utf-8 -*-
"""DAT-05 数据集导出的验收测试（含 XPT v5 自研编解码的自洽性验证）。

① 类型映射与缺失值编码 + 伴随文件 ② 映射失败整体失败 ③ 包落 L4 且冻结 ④ 越权被拒 + 导出台账。
"""

from __future__ import annotations

import hashlib

import pytest

from pmx.dat.export import FORMATS, ExportRecord, ExportService
from pmx.dat.xpt import XptColumn, read_xpt, write_xpt
from pmx.errors import AuthDenied, BusinessRule, MatrixNotCovered

CSV = "USUBJID,TIME,CONC,DOSE\nS1,0,1.0,100\nS1,1,2.5,\nS2,0,0.9,50\n"


@pytest.fixture()
def xp(session, store) -> ExportService:
    return ExportService(session, store)


@pytest.fixture()
def dataset(ext, dat, project, session, tmp_path) -> str:
    src = tmp_path / "export-src.csv"
    src.write_text(CSV, encoding="utf-8")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    dat.register(dataset_code="DS-EXP", project_id=project.id, layer="L0", actor="u-dm",
                 source_object_key=rec.object_key)
    session.commit()
    return "DS-EXP"


@pytest.fixture()
def exporter(gov, project, session):
    from pmx.bootstrap import seed

    seed(session)
    gov.create_user(user_id="u-exp", actor="admin")
    gov.grant_role(user_id="u-exp", role="数据管理员", actor="admin", scope="project",
                   project_id=project.id)
    session.flush()
    return "u-exp"


# ---------------- XPT 编解码自洽性 ----------------

def test_XPT写入后读回一致且记录长度为80的倍数():
    columns = [XptColumn(name="USUBJID", type="char", length=8, label="受试者"),
               XptColumn(name="TIME", type="num", length=8, label="时间"),
               XptColumn(name="CONC", type="num", length=8)]
    rows = [{"USUBJID": "S1", "TIME": 0, "CONC": 1.0},
            {"USUBJID": "S1", "TIME": 1, "CONC": 2.5},
            {"USUBJID": "S2", "TIME": 0, "CONC": 0.9}]
    blob = write_xpt(dataset_name="PC", columns=columns, rows=rows)
    assert len(blob) % 80 == 0
    assert blob.startswith(b"HEADER RECORD*******LIBRARY HEADER RECORD")
    got_columns, got_rows = read_xpt(blob)
    assert [c.name for c in got_columns] == ["USUBJID", "TIME", "CONC"]
    assert [c.type for c in got_columns] == ["char", "num", "num"]
    assert [r["USUBJID"] for r in got_rows] == ["S1", "S1", "S2"]
    assert got_rows[1]["CONC"] == pytest.approx(2.5, rel=1e-6)
    assert got_rows[2]["TIME"] == pytest.approx(0.0, abs=1e-9)


def test_XPT缺失值与负值编码():
    columns = [XptColumn(name="CONC", type="num", length=8)]
    blob = write_xpt(dataset_name="PC", columns=columns,
                     rows=[{"CONC": None}, {"CONC": -12.5}])
    _, rows = read_xpt(blob)
    assert rows[0]["CONC"] is None
    assert rows[1]["CONC"] == pytest.approx(-12.5, rel=1e-6)


def test_截断文件被识别为损坏():
    columns = [XptColumn(name="A", type="num", length=8)]
    blob = write_xpt(dataset_name="X", columns=columns, rows=[{"A": 1}])
    with pytest.raises(ValueError):
        read_xpt(blob[:-3])


# ---------------- 导出流程 ----------------

def test_导出XPT并生成伴随文件(xp, project, dataset, exporter, store, session):
    """验收①。"""
    record = xp.export(project_id=project.id, dataset_code=dataset, version=1,
                       purpose="申报递交预演", actor=exporter)
    assert record.export_format == "xpt" and record.row_count == 3
    assert record.object_key.startswith(f"l4/{project.id}/exports/")
    payload = store.get(record.object_key)
    columns, rows = read_xpt(payload)
    assert [c.name for c in columns] == ["USUBJID", "TIME", "CONC", "DOSE"]
    assert len(rows) == 3
    assert rows[1]["DOSE"] is None                    # 缺失值编码
    assert len(record.companions) == 3                # 变量定义 + 映射说明 + 清单


def test_类型映射失败整体失败不产半成品(xp, project, ext, dat, exporter, session, store, tmp_path):
    """验收②：数值列里混进文本 → 整体失败，存储里不留任何导出物。"""
    src = tmp_path / "bad.csv"
    src.write_text("USUBJID,CONC\nS1,1.0\nS1,2.0\nS1,not-a-number\n", encoding="utf-8")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    dat.register(dataset_code="DS-BAD", project_id=project.id, layer="L0", actor="u-dm",
                 source_object_key=rec.object_key)
    session.flush()
    before = len(list(store.root.rglob("*")))
    with pytest.raises(BusinessRule) as exc:
        xp.export(project_id=project.id, dataset_code="DS-BAD", version=1,
                  purpose="试试", actor=exporter, dtypes={"CONC": "num"})
    assert "未产出任何导出物" in str(exc.value)
    assert len(list(store.root.rglob("*"))) == before          # 没有半成品
    assert xp.ledger(project_id=project.id) == []              # 台账也不留记录


def test_导出包冻结且校验哈希(xp, project, dataset, exporter, store):
    """验收③：包在对象锁下；内容可校验。"""
    record = xp.export(project_id=project.id, dataset_code=dataset, version=1,
                       purpose="外部复核", actor=exporter)
    refs = store.versions(record.object_key)
    assert refs and refs[-1].locked
    ok, why = xp.verify_package(record.id)
    assert ok, why


def test_重新导出形成新版本且原包不动(xp, project, dataset, exporter, store):
    """验收③：要改只能重新导出。"""
    first = xp.export(project_id=project.id, dataset_code=dataset, version=1,
                      purpose="首版", actor=exporter)
    second = xp.re_export(previous_id=first.id, actor=exporter, purpose="更正版")
    assert second.id != first.id and second.supersedes == first.ref
    assert store.versions(first.object_key)[-1].locked          # 原包仍冻结
    assert len(xp.ledger(project_id=project.id)) == 2


def test_越权导出别项目数据集被拒(xp, project, dataset, exporter, session, audit_reader):
    """验收④。"""
    with pytest.raises(AuthDenied):
        xp.export(project_id="prj-other", dataset_code=dataset, version=1,
                  purpose="不该允许", actor=exporter)
    session.commit()
    # 越权在能力矩阵那一层就被拦下（该项目下没有角色），拒绝事件记在 capability 上
    assert any(e.action == "deny"
               for e in audit_reader(object_type="capability")
               + audit_reader(object_type="dataset_export"))


def test_矩阵未覆盖的账号导出被拒(xp, project, dataset, session):
    from pmx.bootstrap import seed

    seed(session)
    session.flush()
    with pytest.raises(MatrixNotCovered):
        xp.export(project_id=project.id, dataset_code=dataset, version=1, purpose="x",
                  actor="compliance.officer")


def test_导出台账含范围用途操作人与时间(xp, project, dataset, exporter, session, audit_reader):
    """验收④：台账与审计都要能回答「谁、何时、导了什么、为什么」。"""
    xp.export(project_id=project.id, dataset_code=dataset, version=1,
              purpose="独立统计复核", actor=exporter, limit=2)
    session.commit()
    entry = xp.ledger(project_id=project.id)[0]
    assert entry["purpose"] == "独立统计复核" and entry["actor"] == exporter
    assert entry["rows"] == 2 and entry["at"] and entry["content_hash"]
    assert any(e.action == "export" and "独立统计复核" in (e.after_json or "")
               for e in audit_reader(object_type="dataset_export"))


def test_未登记用途则拒绝导出(xp, project, dataset, exporter):
    with pytest.raises(BusinessRule) as exc:
        xp.export(project_id=project.id, dataset_code=dataset, version=1, purpose="",
                  actor=exporter)
    assert "用途" in str(exc.value)


def test_CSV导出同样可用(xp, project, dataset, exporter, store):
    record = xp.export(project_id=project.id, dataset_code=dataset, version=1,
                       purpose="快速核对", actor=exporter, export_format="csv")
    blob = store.get(record.object_key).decode("utf-8-sig")
    assert blob.splitlines()[0].startswith("USUBJID")
    assert len(blob.splitlines()) == 4
    assert "xpt" in FORMATS and record.export_format == "csv"


def test_导出列不存在则拒绝(xp, project, dataset, exporter):
    with pytest.raises(BusinessRule):
        xp.export(project_id=project.id, dataset_code=dataset, version=1, purpose="x",
                  actor=exporter, columns=["不存在的列"])
