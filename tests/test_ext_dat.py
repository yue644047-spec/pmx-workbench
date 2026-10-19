# -*- coding: utf-8 -*-
"""S1 端到端链首段验收测试：EXT-01/02/03/05 与 DAT-01/03。

用例名带验收条款，评审时可用 `pytest -k 关键词` 反查（V2.1 §2.3 场景链 S1 的
「原始数据导入 → 标准化与质检 → 锁库放行」三段）。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from openpyxl import Workbook

from pmx.errors import (AuthDenied, DatasetNotLocked, PlatformError, VersionFrozen)
from pmx.ext.models import STATUS_DUPLICATE, STATUS_FAILED
from pmx.ext.service import (XPT_HEADER_MAGIC, ChecksumMismatch, HeaderConfirmRequired,
                             IgnoreNotAllowed, ImportService, QcSpec, SheetRequired)
from pmx.dat.service import DatasetService
from pmx.storage import FileSystemObjectStore


@pytest.fixture()
def store(tmp_path) -> FileSystemObjectStore:
    return FileSystemObjectStore(tmp_path / "objects")


@pytest.fixture()
def ext(session, store) -> ImportService:
    return ImportService(session, store)


@pytest.fixture()
def dat(session, store) -> DatasetService:
    return DatasetService(session, store)


@pytest.fixture()
def project(prj, gov, session):
    """建档并通过 QG0 的项目 + 锁库所需的两名签署人。"""
    p = prj.create_project({"code": "P-S1", "name": "S1 场景项目", "indication": "实体瘤",
                            "region": "NMPA", "data_class": "受控",
                            "owner_id": "u-owner", "compliance_owner_id": "u-qa"}, actor="u-pm")
    prj.approve_qg0(project_id=p.id, approver="u-approver", comment="材料齐备")
    for uid, role in (("u-dm", "数据管理员"), ("u-owner", "项目负责人")):
        if session.get(__import__("pmx.gov.models", fromlist=["User"]).User, uid) is None:
            gov.create_user(user_id=uid, actor="admin")
        gov.grant_role(user_id=uid, role=role, actor="admin", scope="project", project_id=p.id)
    session.commit()
    return p


def write_csv(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def write_xlsx(tmp_path: Path, name: str, sheets: dict[str, list[list]], merge: str | None = None) -> Path:
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
        if merge:
            ws.merge_cells(merge)
    path = tmp_path / name
    wb.save(path)
    return path


def write_xpt(tmp_path: Path, name: str) -> Path:
    blob = XPT_HEADER_MAGIC + b" " * (80 - len(XPT_HEADER_MAGIC)) + b"\x00" * 80
    path = tmp_path / name
    path.write_bytes(blob)
    return path


# ---------------- EXT-01 XPT 导入 ----------------

def test_导入XPT_校验和一致且源文件未被修改(ext, project, session, tmp_path, audit_reader):
    src = write_xpt(tmp_path, "dm.xpt")
    before_bytes, before_sha = src.read_bytes(), hashlib.sha256(src.read_bytes()).hexdigest()
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm", kind="xpt")
    assert rec.status == "imported" and rec.sha256 == before_sha
    assert src.read_bytes() == before_bytes          # 验收①：一个字节都不改
    assert rec.object_key.startswith(f"l0/{project.id}/xpt/")
    session.commit()                                 # 让新会话能读到本条审计
    events = [e for e in audit_reader(object_type="l0_object") if e.object_id == rec.object_key]
    assert events and before_sha in (events[0].after_json or "")   # 验收④：文件名与校验和进审计


def test_期望校验和不符时判失败并留现场(ext, project, tmp_path, audit_reader):
    src = write_csv(tmp_path, "pc.csv", "USUBJID,TIME,CONC\nS1,0,1.0\n")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm",
                          expected_sha256="0" * 64)
    assert rec.status == STATUS_FAILED and "校验和" in rec.failure_reason
    assert rec.evidence_path                              # 验收②：保留现场
    assert any(e.action == "deny" for e in audit_reader(object_type="import"))


def test_重复导入同一文件不产生新对象(ext, project, tmp_path, store):
    src = write_csv(tmp_path, "pc2.csv", "USUBJID,TIME,CONC\nS1,0,1.0\n")
    first = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    second = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    assert second.status == STATUS_DUPLICATE              # 验收③：提示已存在
    assert len(store.versions(first.object_key)) == 1     # 不产生重复对象


# ---------------- EXT-02 CSV / Excel ----------------

def test_多工作表未指定则拒绝并留失败记录(ext, project, tmp_path):
    src = write_xlsx(tmp_path, "two.xlsx", {"a": [["X"], [1]], "b": [["Y"], [2]]})
    with pytest.raises(SheetRequired):
        ext.import_file(project_id=project.id, path=src, actor="u-dm")
    failed = [r for r in _records(ext) if r.status == STATUS_FAILED]
    assert failed and "工作表" in failed[-1].failure_reason


def test_合并单元格须人工确认(ext, project, tmp_path):
    src = write_xlsx(tmp_path, "merged.xlsx", {"s": [["USUBJID", "TIME"], ["S1", 0]]},
                     merge="A2:B2")
    with pytest.raises(HeaderConfirmRequired):
        ext.import_file(project_id=project.id, path=src, actor="u-dm")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm", confirm_headers=True)
    assert rec.status == "imported"                       # 验收②：确认后放行


def test_CSV导入成功并登记校验和(ext, project, tmp_path):
    src = write_csv(tmp_path, "ok.csv", "USUBJID,TIME,CONC,FLAG\nS1,0,1.0,\nS1,1,2.0,BLQ\n")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    assert rec.status == "imported" and rec.size == src.stat().st_size


# ---------------- EXT-03 分片上传 ----------------

def test_分片上传可续传且已收分片不重复(ext, project, store):
    blob = b"USUBJID,TIME,CONC\nS1,0,1.0\nS1,1,2.0\n"
    digest = hashlib.sha256(blob).hexdigest()
    s = ext.open_session(project_id=project.id, filename="big.csv", total_parts=2,
                         actor="u-dm", expected_sha256=digest, kind="csv")
    ext.put_part(session_id=s.id, part_no=2, data=blob[20:])
    ext.put_part(session_id=s.id, part_no=1, data=blob[:20])
    again = ext.put_part(session_id=s.id, part_no=1, data=blob[:20])   # 重传同一分片
    assert again.received == [1, 2]
    assert len(store.versions(f"tmp/{s.id}/part-00001")) == 1          # 验收①：不重复落盘
    ref = ext.complete_session(session_id=s.id, actor="u-dm")
    assert ref["sha256"] == digest


def test_合并校验和不符则整包失败(ext, project):
    s = ext.open_session(project_id=project.id, filename="bad.csv", total_parts=1,
                         actor="u-dm", expected_sha256="f" * 64, kind="csv")
    ext.put_part(session_id=s.id, part_no=1, data=b"a,b\n1,2\n")
    with pytest.raises(ChecksumMismatch):
        ext.complete_session(session_id=s.id, actor="u-dm")


def test_会话超时清理暂存分片(ext, project, store):
    from datetime import datetime, timedelta, timezone
    s = ext.open_session(project_id=project.id, filename="slow.csv", total_parts=1,
                         actor="u-dm", kind="csv")
    ext.put_part(session_id=s.id, part_no=1, data=b"x")
    s.updated_at = datetime.now(timezone.utc) - timedelta(hours=48)
    ext.session.flush()
    assert ext.expire_sessions() == [s.id]
    assert not (store.root / "tmp" / s.id).exists()        # 验收③：暂存被清理


# ---------------- EXT-05 质量校验 ----------------

ROWS_OK = [{"USUBJID": "S1", "TIME": "0", "CONC": "1.0", "FLAG": ""},
           {"USUBJID": "S1", "TIME": "1", "CONC": "2.0", "FLAG": ""}]


def test_缺必填列判不通过(ext, project):
    report = ext.run_qc(project_id=project.id, dataset_code="DS-1", rows=ROWS_OK, actor="u-dm",
                        spec=QcSpec(required=("USUBJID", "TIME", "AMT")))
    assert not report.passed and report.error_count == 1
    assert report.findings[0]["rule"] == "R01"


def test_时间逻辑倒挂与缺失率警告(ext, project):
    rows = [{"USUBJID": "S1", "TIME": "2", "END": "1", "CONC": "1"},
            {"USUBJID": "S1", "TIME": "3", "END": "4", "CONC": ""}]
    report = ext.run_qc(project_id=project.id, dataset_code="DS-2", rows=rows, actor="u-dm",
                        spec=QcSpec(required=("USUBJID", "TIME"),
                                    time_pairs=(("TIME", "END"),)))
    rules = {f["rule"]: f["severity"] for f in report.findings}
    assert rules.get("R04") == "error" and not report.passed
    assert rules.get("R06") == "warning"                   # 警告项不影响通过判定


def test_手工忽略请求被拒(ext, project):
    report = ext.run_qc(project_id=project.id, dataset_code="DS-3", rows=ROWS_OK, actor="u-dm",
                        spec=QcSpec(required=("AMT",)))
    with pytest.raises(IgnoreNotAllowed):
        ext.request_ignore(report_id=report.id, rule="R01", actor="u-dm")


def test_规则升级后重跑以最后一次为准(ext, project):
    first = ext.run_qc(project_id=project.id, dataset_code="DS-4", rows=ROWS_OK, actor="u-dm",
                       spec=QcSpec(required=("AMT",)), ruleset_version="builtin-1")
    second = ext.run_qc(project_id=project.id, dataset_code="DS-4", rows=ROWS_OK, actor="u-dm",
                        spec=QcSpec(required=("USUBJID",)), ruleset_version="builtin-2")
    assert ext.latest_report("DS-4").id == second.id and second.passed and not first.passed


# ---------------- DAT-01 登记与分层 ----------------

def test_同一数据集再登记生成新版本且旧版本不变(dat, ext, project, tmp_path):
    src = write_csv(tmp_path, "v.csv", "USUBJID,TIME\nS1,0\n")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    v1 = dat.register(dataset_code="DS-A", project_id=project.id, layer="L0", actor="u-dm",
                      source_object_key=rec.object_key)
    v2 = dat.register(dataset_code="DS-A", project_id=project.id, layer="L0", actor="u-dm",
                      source_object_key=rec.object_key)
    assert (v1.version, v2.version) == (1, 2)
    assert dat.get("DS-A", 1).source_object_key == v1.source_object_key   # 验收①：旧版本不变


def test_跨项目引用被拒(dat, ext, project, tmp_path):
    src = write_csv(tmp_path, "x.csv", "a\n1\n")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    with pytest.raises(PlatformError) as exc:
        dat.register(dataset_code="DS-B", project_id="prj-other", layer="L0", actor="u-dm",
                     source_object_key=rec.object_key)
    assert "跨项目" in str(exc.value)                      # 验收②


def test_层级归属不合法被拒(dat, project):
    with pytest.raises(PlatformError):
        dat.register(dataset_code="DS-C", project_id=project.id, layer="L3", actor="u-dm")
    with pytest.raises(PlatformError):
        dat.register(dataset_code="DS-D", project_id=project.id, layer="L0", actor="u-dm",
                     source_object_key="l0/p/x.csv", derived_from="DS-C@1")   # 验收③


def test_L0对象锁状态可查(dat, ext, project, tmp_path):
    src = write_csv(tmp_path, "lock.csv", "a\n1\n")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    dat.register(dataset_code="DS-E", project_id=project.id, layer="L0", actor="u-dm",
                 source_object_key=rec.object_key)
    status = dat.l0_lock_status("DS-E")
    assert status["lock_checked"] and status["all_locked"]     # 验收④


# ---------------- DAT-03 锁库与 QG2 ----------------

def _prepare_dataset(dat, ext, project, tmp_path, *, passing=True) -> str:
    src = write_csv(tmp_path, "qc.csv", "USUBJID,TIME,CONC\nS1,0,1.0\n")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    dat.register(dataset_code="DS-LOCK", project_id=project.id, layer="L0", actor="u-dm",
                 source_object_key=rec.object_key)
    rows = [{"USUBJID": "S1", "TIME": "0", "CONC": "1.0"}]
    spec = QcSpec(required=("USUBJID", "TIME", "CONC") if passing else ("AMT",))
    ext.run_qc(project_id=project.id, dataset_code="DS-LOCK", rows=rows, actor="u-dm", spec=spec)
    return rec.object_key


def test_未过QG2的数据集不能被运行服务引用(dat, ext, project, tmp_path):
    _prepare_dataset(dat, ext, project, tmp_path)
    with pytest.raises(DatasetNotLocked):
        dat.assert_usable_for_run(dataset_code="DS-LOCK", version=1)   # 验收①


def test_校验未通过则锁库被拒(dat, ext, project, tmp_path):
    _prepare_dataset(dat, ext, project, tmp_path, passing=False)
    with pytest.raises(PlatformError) as exc:
        dat.lock(dataset_code="DS-LOCK", version=1, actor="u-dm",
                 signatures={"数据管理员": "u-dm", "项目负责人": "u-owner"})
    assert "未通过校验" in str(exc.value)                   # 验收②


def test_双签角色不符则锁库被拒(dat, ext, project, tmp_path, gov):
    _prepare_dataset(dat, ext, project, tmp_path)
    with pytest.raises(PlatformError):
        dat.lock(dataset_code="DS-LOCK", version=1, actor="u-dm",
                 signatures={"数据管理员": "u-dm", "项目负责人": "u-dm"})   # 同一人双签


def test_锁库后只读且可被执行引用(dat, ext, project, tmp_path, session):
    _prepare_dataset(dat, ext, project, tmp_path)
    row = dat.lock(dataset_code="DS-LOCK", version=1, actor="u-dm",
                   signatures={"数据管理员": "u-dm", "项目负责人": "u-owner"})
    assert row.locked and row.locked_at is not None
    assert dat.assert_usable_for_run(dataset_code="DS-LOCK", version=1).locked
    with pytest.raises(VersionFrozen):
        dat.write_guard(dataset_code="DS-LOCK", version=1)             # 验收③


def test_锁库同时登记QG2门记录(dat, ext, project, tmp_path, session):
    """锁库动作与质量门状态机是同一件事：锁库成功即 QG2 已放行（GOV-07 验收①②）。"""
    from pmx.gov.quality import QualityGateService

    _prepare_dataset(dat, ext, project, tmp_path)
    row = dat.lock(dataset_code="DS-LOCK", version=1, actor="u-dm",
                   signatures={"数据管理员": "u-dm", "项目负责人": "u-owner"})
    qg = QualityGateService(session)
    assert qg.is_released(gate="QG2", object_type="dataset", object_id=row.ref,
                          version="1")
    qg.require_released(gate="QG2", object_type="dataset", object_id=row.ref, version="1")


def test_解锁须走变更控制(dat, ext, project, tmp_path):
    _prepare_dataset(dat, ext, project, tmp_path)
    dat.lock(dataset_code="DS-LOCK", version=1, actor="u-dm",
             signatures={"数据管理员": "u-dm", "项目负责人": "u-owner"})
    with pytest.raises(AuthDenied):
        dat.request_unlock(dataset_code="DS-LOCK", version=1, requester="u-dm",
                           approver="u-owner", change_request_id="")
    row = dat.request_unlock(dataset_code="DS-LOCK", version=1, requester="u-dm",
                             approver="u-qa", change_request_id="CR-001")
    assert not row.locked                                          # 验收④：变更控制下可解锁


def _records(ext):
    from sqlalchemy import select

    from pmx.ext.models import ImportRecord
    return list(ext.session.execute(select(ImportRecord)).scalars())
