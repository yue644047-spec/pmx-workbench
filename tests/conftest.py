# -*- coding: utf-8 -*-
"""测试夹具：每个测试一个独立的 SQLite 库（DEV 适配），不共享状态。"""

from __future__ import annotations

import pytest

from pmx import db as db_module
from pmx.audit import flush_pending
from pmx.db import create_all, make_engine, session_scope


@pytest.fixture(autouse=True)
def _clean_audit_queue():
    import pmx.audit as audit_module
    audit_module._PENDING.clear()
    yield
    audit_module._PENDING.clear()


@pytest.fixture()
def engine(tmp_path):
    eng = make_engine(f"sqlite+pysqlite:///{tmp_path / 'pmx-test.db'}")
    create_all(eng)
    db_module.use_engine(eng)
    # 对象存储同样按测试隔离：否则内容哈希去重会命中上一个测试留下的对象，
    # 拿到属于别的项目的 key（这在真实环境里是对的，在测试里是污染）
    from pmx.storage import FileSystemObjectStore, use_store
    use_store(FileSystemObjectStore(tmp_path / "objects"))
    yield eng
    eng.dispose()


@pytest.fixture()
def session(engine):
    with session_scope(engine) as s:
        yield s


@pytest.fixture()
def gov(session):
    from pmx.gov.service import GovernanceService
    return GovernanceService(session)


@pytest.fixture()
def prj(session):
    from pmx.prj.service import ProjectService
    return ProjectService(session)


@pytest.fixture()
def seeded(session):
    """装好基线（管理员 + 合规负责人 + 已生效矩阵 v1）。

    必须显式 commit：接口测试里应用用的是另一个 Session，
    未提交的种子数据在那个会话里看不见（表现为 401）。
    """
    from pmx.bootstrap import seed
    seed(session)
    session.commit()
    return session


@pytest.fixture()
def audit_reader(engine):
    """用**新会话**读审计。

    拒绝类事件走独立事务落库（见 AuditTrail.record_standalone），
    测试里那条会话若持有旧的读事务快照就看不见，必须换个会话读。
    """
    from pmx.audit import flush_pending, read_events
    from pmx.db import session_scope

    def _read(**filters):
        flush_pending()          # DEV 下拒绝事件可能还在待写队列里
        with session_scope(engine) as s:
            return read_events(s, **filters)

    return _read


@pytest.fixture()
def store(tmp_path):
    from pmx.storage import default_store
    return default_store()


@pytest.fixture()
def ext(session, store):
    from pmx.ext.service import ImportService
    return ImportService(session, store)


@pytest.fixture()
def dat(session, store):
    from pmx.dat.service import DatasetService
    return DatasetService(session, store)


@pytest.fixture()
def mapping(session):
    from pmx.ext.mapping import MappingService
    return MappingService(session)


@pytest.fixture()
def run(session, store):
    from pmx.run.service import RunService
    return RunService(session, store)


@pytest.fixture()
def project(prj, gov, session):
    """建档并通过 QG0 的项目 + 锁库所需的两名签署人。"""
    from pmx.gov.models import User

    p = prj.create_project({"code": "P-S1", "name": "S1 场景项目", "indication": "实体瘤",
                            "region": "NMPA", "data_class": "受控",
                            "owner_id": "u-owner", "compliance_owner_id": "u-qa"}, actor="u-pm")
    prj.approve_qg0(project_id=p.id, approver="u-approver", comment="材料齐备")
    for uid, role in (("u-dm", "数据管理员"), ("u-owner", "项目负责人")):
        if session.get(User, uid) is None:
            gov.create_user(user_id=uid, actor="admin")
        gov.grant_role(user_id=uid, role=role, actor="admin", scope="project", project_id=p.id)
    session.commit()
    return p


@pytest.fixture()
def locked_dataset(ext, dat, project, session, tmp_path):
    """一个过了 QG2 的锁库数据集（供 RUN-01 等下游用）。"""
    from pmx.ext.service import QcSpec

    src = tmp_path / "run.csv"
    src.write_text("USUBJID,TIME,CONC\nS1,0,1.0\nS1,1,2.0\n", encoding="utf-8")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    dat.register(dataset_code="DS-RUN", project_id=project.id, layer="L0", actor="u-dm",
                 source_object_key=rec.object_key)
    ext.run_qc(project_id=project.id, dataset_code="DS-RUN",
               rows=[{"USUBJID": "S1", "TIME": "0", "CONC": "1.0"}], actor="u-dm",
               spec=QcSpec(required=("USUBJID", "TIME", "CONC")))
    dat.lock(dataset_code="DS-RUN", version=1, actor="u-dm",
             signatures={"数据管理员": "u-dm", "项目负责人": "u-owner"})
    session.commit()
    return "DS-RUN"


@pytest.fixture()
def client(engine, seeded):
    from fastapi.testclient import TestClient

    from pmx.api.app import create_app
    with TestClient(create_app()) as c:
        yield c

@pytest.fixture()
def seeded_engines(seeded):
    """在基线库里注册内置引擎（需要跑队列/模拟的用例显式请求它）。"""
    from pmx.bootstrap import _register_engines

    _register_engines(seeded, {})
    seeded.commit()
    return seeded
