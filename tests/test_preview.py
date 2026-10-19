# -*- coding: utf-8 -*-
"""DAT-04 数据集查询与预览的验收测试。

① 大表强制采样并标注行数 ② 缺省取最新冻结版 ③ 无权限字段完全不返回 ④ 导出型查询计入台账。
"""

from __future__ import annotations

import pytest

from pmx.dat.preview import SAMPLE_THRESHOLD, PreviewService
from pmx.errors import AuthDenied, BusinessRule, MatrixNotCovered

HEADER = "USUBJID,TIME,CONC,SUBJ_AGE\n"


def make_rows(n: int) -> str:
    lines = [HEADER.rstrip("\n")]
    for i in range(n):
        lines.append(f"S{i % 7 + 1},{i},{1.0 + i / 100},{30 + i % 20}")
    return "\n".join(lines) + "\n"


@pytest.fixture()
def pre(session, store) -> PreviewService:
    return PreviewService(session, store)


@pytest.fixture()
def reader(gov, project, session):
    from pmx.bootstrap import seed

    seed(session)
    gov.create_user(user_id="u-read", actor="admin")
    gov.grant_role(user_id="u-read", role="建模科学家", actor="admin", scope="project",
                   project_id=project.id)
    session.flush()
    return "u-read"


def dataset_with(ext, dat, project, session, tmp_path, *, name="DS-PRE", rows=10,
                 locked=True) -> str:
    src = tmp_path / f"{name}.csv"
    src.write_text(make_rows(rows), encoding="utf-8")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    dat.register(dataset_code=name, project_id=project.id, layer="L0", actor="u-dm",
                 source_object_key=rec.object_key)
    if locked:
        ext.run_qc(project_id=project.id, dataset_code=name,
                   rows=[{"USUBJID": "S1", "TIME": "0", "CONC": "1.0"}], actor="u-dm",
                   spec=__import__("pmx.ext.service", fromlist=["QcSpec"]).QcSpec(
                       required=("USUBJID",)))
        dat.lock(dataset_code=name, version=1, actor="u-dm",
                 signatures={"数据管理员": "u-dm", "项目负责人": "u-owner"})
    session.flush()
    return name


# ---------------- ② 版本选择 ----------------

def test_缺省取最新冻结版(pre, ext, dat, project, reader, session, tmp_path):
    """验收②。"""
    code = dataset_with(ext, dat, project, session, tmp_path, name="DS-V", rows=5)
    dat.register(dataset_code=code, project_id=project.id, layer="L0", actor="u-dm",
                 source_object_key=dat.get(code, 1).source_object_key)      # v2 未冻结
    session.flush()
    result = pre.preview(project_id=project.id, dataset_code=code, actor=reader)
    assert result["dataset"] == f"{code}@1" and result["frozen"] is True


def test_显式查看未冻结版本须声明(pre, ext, dat, project, reader, session, tmp_path):
    code = dataset_with(ext, dat, project, session, tmp_path, name="DS-U", rows=5,
                        locked=False)
    with pytest.raises(BusinessRule) as exc:
        pre.preview(project_id=project.id, dataset_code=code, actor=reader, version=1)
    assert "allow_unlocked" in str(exc.value)
    ok = pre.preview(project_id=project.id, dataset_code=code, actor=reader, version=1,
                     allow_unlocked=True)
    assert ok["frozen"] is False


def test_没有冻结版本时拒绝预览(pre, ext, dat, project, reader, session, tmp_path):
    code = dataset_with(ext, dat, project, session, tmp_path, name="DS-N", rows=5,
                        locked=False)
    with pytest.raises(BusinessRule) as exc:
        pre.preview(project_id=project.id, dataset_code=code, actor=reader)
    assert "已冻结版本" in str(exc.value)


# ---------------- ① 采样 ----------------

def test_大表强制采样并标注行数(pre, ext, dat, project, reader, session, tmp_path):
    """验收①。"""
    code = dataset_with(ext, dat, project, session, tmp_path, name="DS-BIG",
                        rows=SAMPLE_THRESHOLD + 120)
    result = pre.preview(project_id=project.id, dataset_code=code, actor=reader, limit=25)
    sampling = result["sampling"]
    assert sampling["sampled"] is True and sampling["method"] == "equidistant"
    assert sampling["rows_returned"] == 25
    assert sampling["total_rows"] == SAMPLE_THRESHOLD + 120        # 明确标注总量
    assert "强制采样" in sampling["note"] and len(result["rows"]) == 25


def test_小表全量返回且不标采样(pre, ext, dat, project, reader, session, tmp_path):
    code = dataset_with(ext, dat, project, session, tmp_path, name="DS-SMALL", rows=8)
    result = pre.preview(project_id=project.id, dataset_code=code, actor=reader)
    assert result["sampling"]["sampled"] is False
    assert result["sampling"]["rows_returned"] == 8


def test_采样是确定性的(pre, ext, dat, project, reader, session, tmp_path):
    """等距抽样而非随机：同一数据两次预览结果必须一致，否则预览不可复现。"""
    code = dataset_with(ext, dat, project, session, tmp_path, name="DS-DET",
                        rows=SAMPLE_THRESHOLD + 50)
    first = pre.preview(project_id=project.id, dataset_code=code, actor=reader, limit=10)
    second = pre.preview(project_id=project.id, dataset_code=code, actor=reader, limit=10)
    assert first["rows"] == second["rows"]


# ---------------- ③ 字段级权限 ----------------

def test_无权限字段完全不返回(pre, ext, dat, project, reader, session, tmp_path, audit_reader):
    """验收③：键不存在，而不是返回 None/空值。"""
    code = dataset_with(ext, dat, project, session, tmp_path, name="DS-ACL", rows=6)
    pre.set_field_permission(dataset_code=code, field="SUBJ_AGE",
                             allowed_roles=["数据管理员"], actor="admin")
    session.commit()
    result = pre.preview(project_id=project.id, dataset_code=code, actor=reader)
    assert "SUBJ_AGE" not in result["columns"]
    assert all("SUBJ_AGE" not in row for row in result["rows"])
    assert result["hidden_field_count"] == 1
    # 隐藏字段名只进审计（谁看得到、谁看不到要有据可查），不进响应
    session.commit()
    events = [e for e in audit_reader(object_type="dataset_preview")]
    assert any("SUBJ_AGE" in (e.after_json or "") for e in events)


def test_权限内的字段正常返回(pre, ext, dat, project, session, tmp_path, gov):
    code = dataset_with(ext, dat, project, session, tmp_path, name="DS-ACL2", rows=6)
    pre.set_field_permission(dataset_code=code, field="SUBJ_AGE",
                             allowed_roles=["建模科学家"], actor="admin")
    gov.create_user(user_id="u-ok", actor="admin")
    from pmx.bootstrap import seed

    seed(session)
    gov.grant_role(user_id="u-ok", role="建模科学家", actor="admin", scope="project",
                   project_id=project.id)
    session.flush()
    result = pre.preview(project_id=project.id, dataset_code=code, actor="u-ok")
    assert "SUBJ_AGE" in result["columns"]
    assert all("SUBJ_AGE" in row for row in result["rows"])


def test_变量画像同样按字段权限裁剪(pre, ext, dat, project, reader, session, tmp_path):
    code = dataset_with(ext, dat, project, session, tmp_path, name="DS-DESC", rows=6)
    pre.set_field_permission(dataset_code=code, field="CONC", allowed_roles=["数据管理员"],
                             actor="admin")
    described = pre.describe(project_id=project.id, dataset_code=code, actor=reader)
    names = [v["name"] for v in described["variables"]]
    assert "CONC" not in names and described["hidden_field_count"] == 1


# ---------------- ④ 导出型查询 ----------------

def test_导出型查询计入导出台账(pre, ext, dat, project, reader, session, tmp_path, gov):
    """验收④：完整数据走导出，因此必然留台账与审计。"""
    from pmx.dat.export import ExportService

    code = dataset_with(ext, dat, project, session, tmp_path, name="DS-EQ", rows=6)
    gov.create_user(user_id="u-exp2", actor="admin")
    from pmx.bootstrap import seed

    seed(session)
    gov.grant_role(user_id="u-exp2", role="数据管理员", actor="admin", scope="project",
                   project_id=project.id)
    session.flush()
    record = pre.export_query(project_id=project.id, dataset_code=code, actor="u-exp2",
                              purpose="完整取数做独立复核")
    assert record.row_count == 6
    ledger = ExportService(session, pre.store).ledger(project_id=project.id)
    assert ledger and ledger[0]["purpose"] == "完整取数做独立复核"


def test_越权预览别项目数据集被拒(pre, ext, dat, project, reader, session, tmp_path):
    code = dataset_with(ext, dat, project, session, tmp_path, name="DS-X", rows=5)
    with pytest.raises((AuthDenied, MatrixNotCovered)):
        pre.preview(project_id="prj-other", dataset_code=code, actor=reader)
