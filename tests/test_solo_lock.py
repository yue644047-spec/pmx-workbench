# -*- coding: utf-8 -*-
"""单人模式的端到端测试：一个人能锁库，但记录里必须看得见"四眼未满足"。"""

from __future__ import annotations

import pytest

from pmx.gov import solo


def test_单人模式下一个人就能锁库(project, session, monkeypatch):
    """开启单人模式后，单签即可锁库；门记录证据与签署记录要留痕。"""
    from pmx.dat.service import DatasetService
    from pmx.gov.quality import GateRecord
    from pmx.storage import default_store

    monkeypatch.setenv(solo.SOLO_ENV, "1")
    DatasetService  # 确保导入
    service = DatasetService(session, default_store())
    # 造一个已通过质检的数据集
    from pmx.dat.models import DatasetVersion
    row = DatasetVersion(dataset_code="DS-SOLO", version=1, project_id=project.id, layer="L0",
                         domain="RAW", source_object_key="l0/s.csv", source_sha256="0" * 64,
                         qc_report_id="", locked=False, created_by="u-dm")
    session.add(row)
    session.flush()

    from pmx.ext.service import ImportService, QcSpec
    importer = ImportService(session, default_store())
    rows = [{"USUBJID": "S1", "TIME": str(t), "CONC": str(c)}
            for t, c in [(0, 0), (1, 8.0), (4, 5.0), (8, 2.5)]]
    report = importer.run_qc(project_id=project.id, dataset_code="DS-SOLO", rows=rows,
                             actor="u-dm", spec=QcSpec(required=("USUBJID", "TIME", "CONC")))
    row.qc_report_id = report.id
    session.flush()

    locked = service.lock(dataset_code="DS-SOLO", version=1, actor="u-dm",
                          signatures={"数据管理员": "u-dm"})
    assert locked.locked is True
    assert locked.signatures.get("_solo") == "true"
    gate = session.query(GateRecord).filter_by(object_id=locked.ref, gate="QG2").first()
    assert gate is not None
    assert "单人模式" in (gate.evidence or {})
    assert gate.approver == "u-dm" and not gate.reviewer
