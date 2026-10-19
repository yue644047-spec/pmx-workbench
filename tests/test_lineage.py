# -*- coding: utf-8 -*-
"""DAT-02 数据血缘的验收测试。

① 缺链标「外部输入」② 锁库后血缘冻结不可改写 ③ 正查/倒查能追出版本 ④ 越权查询被拒。
"""

from __future__ import annotations

import pytest

from pmx.dat.lineage import LineageService, lineage_graph
from pmx.errors import AuthDenied, BusinessRule, MatrixNotCovered


@pytest.fixture()
def lin(session) -> LineageService:
    return LineageService(session)


@pytest.fixture()
def reader(gov, project, session):
    """有血缘读取能力的账号：先装基线矩阵（白名单），再授角色。"""
    from pmx.bootstrap import seed

    seed(session)
    gov.create_user(user_id="u-analyst", actor="admin")
    gov.grant_role(user_id="u-analyst", role="建模科学家", actor="admin", scope="project",
                   project_id=project.id)
    session.flush()
    return "u-analyst"


def test_缺链时标注为外部输入而不是留空(lin, project, reader):
    """验收①：手工上传的中间文件不能装成有出身。"""
    edge = lin.record(project_id=project.id, source_ref="", target_ref="DS-MANUAL@1",
                      actor="u-dm", note="历史数据手工上传")
    assert edge.external_input is True
    assert edge.source_ref.startswith("外部输入")
    assert "不伪造出身" in edge.note
    assert lin.missing_links(project_id=project.id)[0]["target"] == "DS-MANUAL@1"


def test_锁库后血缘冻结不可改写(lin, project, session, audit_reader):
    """验收②。"""
    lin.record(project_id=project.id, source_ref="DS-A@1", target_ref="DS-B@1", actor="u-dm",
               mapping_version="SDTM@1")
    assert lin.freeze(dataset_ref="DS-B@1", actor="u-dm") == 1
    session.commit()
    with pytest.raises(BusinessRule) as exc:
        lin.record(project_id=project.id, source_ref="DS-A@1", target_ref="DS-B@1",
                   actor="u-dm", mapping_version="SDTM@2")
    assert "已冻结" in str(exc.value)
    assert any(e.action == "deny" and e.object_type == "lineage"
               for e in audit_reader(object_type="lineage"))


def test_正查可追出数据集映射与引擎版本(lin, project, reader):
    """验收③：正查（向上游）。"""
    lin.record(project_id=project.id, source_ref="L0-RUN@1", target_ref="DS-B@1",
               actor="u-dm", mapping_version="SDTM@1")
    lin.record(project_id=project.id, source_ref="DS-B@1", target_ref="ana-run-1",
               actor="u-dm", engine_ref="NCA@1.0.0", relation="run_by")
    traced = lin.trace_up(project_id=project.id, ref="ana-run-1", actor=reader)
    assert {n["ref"] for n in traced["nodes"]} == {"DS-B@1", "L0-RUN@1"}
    versions = {e["engine_ref"] for e in traced["edges"] if e["engine_ref"]}
    assert versions == {"NCA@1.0.0"}
    assert {e["mapping_version"] for e in traced["edges"] if e["mapping_version"]} == {"SDTM@1"}


def test_倒查可列出全部下游并汇总版本(lin, project, reader):
    """验收③：倒查（影响分析）。"""
    lin.record(project_id=project.id, source_ref="DS-A@1", target_ref="DS-B@1", actor="u-dm",
               mapping_version="SDTM@1")
    lin.record(project_id=project.id, source_ref="DS-B@1", target_ref="ana-run-1",
               actor="u-dm", engine_ref="NCA@1.0.0", relation="run_by")
    lin.record(project_id=project.id, source_ref="ana-run-1", target_ref="RPT-1@1",
               actor="u-dm", relation="reported_by")
    down = lin.trace_down(project_id=project.id, ref="DS-A@1", actor=reader)
    assert [n["ref"] for n in down["nodes"]] == ["DS-B@1", "ana-run-1", "RPT-1@1"]
    assert down["versions"]["engine_refs"] == ["NCA@1.0.0"]
    assert down["versions"]["mapping_versions"] == ["SDTM@1"]


def test_正查遇到外部输入即停不再往上追(lin, project, reader):
    lin.record(project_id=project.id, source_ref="", target_ref="DS-M@1", actor="u-dm")
    lin.record(project_id=project.id, source_ref="DS-M@1", target_ref="DS-N@1", actor="u-dm")
    traced = lin.trace_up(project_id=project.id, ref="DS-N@1", actor=reader)
    assert traced["external_inputs"] and traced["external_inputs"][0].startswith("外部输入")
    assert len(traced["nodes"]) == 2


def test_越权查询别的项目血缘被拒(lin, project, reader, session, audit_reader):
    """验收④：别的项目的边不返回，直接拒绝并留审计。"""
    lin.record(project_id="prj-other", source_ref="DS-X@1", target_ref="DS-Y@1", actor="u-dm")
    lin.record(project_id=project.id, source_ref="DS-Y@1", target_ref="ana-9", actor="u-dm")
    session.commit()
    with pytest.raises(AuthDenied):
        lin.trace_up(project_id=project.id, ref="ana-9", actor=reader)
    session.commit()          # 释放写事务，拒绝事件才能从待写队列落库
    assert any(e.action == "deny" and e.object_type == "lineage"
               for e in audit_reader(object_type="lineage"))


def test_能力矩阵未覆盖的账号查血缘被拒(lin, project, session):
    from pmx.bootstrap import seed

    seed(session)
    session.flush()
    with pytest.raises(MatrixNotCovered):
        lin.trace_up(project_id=project.id, ref="DS-A@1", actor="compliance.officer")


def test_血缘图总览可查(lin, project):
    lin.record(project_id=project.id, source_ref="", target_ref="DS-M@1", actor="u-dm")
    lin.record(project_id=project.id, source_ref="DS-M@1", target_ref="DS-N@1", actor="u-dm",
               engine_ref="NLME@2.0.0")
    graph = lineage_graph(lin.session, project.id)
    assert graph["edges"] == 2 and graph["external_inputs"] == 1
    assert any("DS-M@1" in pair for pair in graph["pairs"])


def test_未知关系类型被拒(lin, project):
    with pytest.raises(BusinessRule):
        lin.record(project_id=project.id, source_ref="A", target_ref="B", actor="u-dm",
                   relation="magically_created")
