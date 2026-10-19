# -*- coding: utf-8 -*-
"""EXT-04 导入映射向导 与 RUN-01 任务提交与参数校验的验收测试。

用例名带验收条款编号，可用 `pytest -k 关键词` 反查（V2.1 §7.7 数据合规主链的
「映射」与「任务提交」两环）。
"""

from __future__ import annotations

import pytest

from pmx.errors import DatasetNotLocked, EngineUnverified, PlatformError, RoleConflict

SEX_RULE = {"source_column": "SEX", "target_variable": "SEX", "terms": {"SEX": "SEX"}}
USUBJID_RULE = {"source_column": "SUBJID", "target_variable": "USUBJID"}


# ---------------- EXT-04 导入映射向导 ----------------

def test_候选映射命中与未命中(mapping):
    """按变量名/标签给候选，未命中明确标出交由人工指定。"""
    candidates = mapping.suggest_candidates(["USUBJID", "SEX", "受试者标识", "自定义列"])
    got = {c["source_column"]: c["target_variable"] for c in candidates}
    assert got["USUBJID"] == "USUBJID"
    assert got["SEX"] == "SEX"
    assert got["受试者标识"] == "USUBJID"      # 标签命中
    assert got["自定义列"] == ""               # 未命中


def test_未绑定受控术语的字段提交被拒(mapping, project):
    """验收①：受控术语必需的变量未绑定术语集 → 拒绝。"""
    with pytest.raises(PlatformError) as exc:
        mapping.draft(project_id=project.id, target_standard="SDTM",
                      rules=[{"source_column": "SEX", "target_variable": "SEX"}], author="u-dm")
    assert "受控术语" in str(exc.value)


def test_一源多目标须显式说明方可保存(mapping, project):
    """验收④：同一源列映射多个目标变量，没写 justification 就保存不了。"""
    with pytest.raises(PlatformError) as exc:
        mapping.draft(project_id=project.id, target_standard="SDTM",
                      rules=[{"source_column": "VAL", "target_variable": "PCORRES"},
                             {"source_column": "VAL", "target_variable": "PCSTRESN"}],
                      author="u-dm")
    assert "justification" in str(exc.value)
    ok = mapping.draft(project_id=project.id, target_standard="SDTM",
                       rules=[{"source_column": "VAL", "target_variable": "PCORRES",
                               "justification": "同时作为原始结果"},
                              {"source_column": "VAL", "target_variable": "PCSTRESN",
                               "justification": "同时作为标准数值结果"}],
                       author="u-dm")
    assert len(mapping.rules(ok.id)) == 2


def test_规则变更须四眼复核方可生效(mapping, project, session, audit_reader):
    """验收②：起草人不得自审；未复核不得生效；复核后生效并进审计。"""
    ruleset = mapping.draft(project_id=project.id, target_standard="SDTM",
                            rules=[USUBJID_RULE, SEX_RULE], author="u-dm")
    with pytest.raises(PlatformError):
        mapping.publish(ruleset_id=ruleset.id, actor="u-dm")        # 未复核不能生效
    with pytest.raises(RoleConflict):
        mapping.review(ruleset_id=ruleset.id, reviewer="u-dm")      # 自己复核自己
    mapping.review(ruleset_id=ruleset.id, reviewer="u-qa")
    mapping.publish(ruleset_id=ruleset.id, actor="u-qa")
    assert mapping.effective(project_id=project.id, target_standard="SDTM").id == ruleset.id
    session.commit()
    assert any(e.action == "approve" for e in audit_reader(object_type="mapping_ruleset"))


def test_规则升级不影响已锁库数据集既有版本(mapping, dat, ext, project, session, tmp_path):
    """验收③：规则另起版本，已登记/锁库数据集的内容与映射版本不变。"""
    src = tmp_path / "map.csv"
    src.write_text("SUBJID,SEX\nS1,M\n", encoding="utf-8")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    dat.register(dataset_code="DS-MAP", project_id=project.id, layer="L0", actor="u-dm",
                 source_object_key=rec.object_key)
    l1 = dat.register(dataset_code="DS-MAP-STD", project_id=project.id, layer="L1", actor="u-dm",
                      derived_from="DS-MAP@1", mapping_version="SDTM@1")
    before = (l1.source_sha256, l1.mapping_version)

    v1 = mapping.draft(project_id=project.id, target_standard="SDTM",
                       rules=[USUBJID_RULE, SEX_RULE], author="u-dm")
    mapping.review(ruleset_id=v1.id, reviewer="u-qa")
    mapping.publish(ruleset_id=v1.id, actor="u-qa")
    v2 = mapping.draft(project_id=project.id, target_standard="SDTM",
                       rules=[{**USUBJID_RULE, "source_column": "SUBJID2"}], author="u-dm")
    assert v2.version == 2
    after = dat.get("DS-MAP-STD", 1)
    assert (after.source_sha256, after.mapping_version) == before   # 既有版本不受影响


def test_预览可检出术语违规(mapping, project):
    """预览阶段就能看到取值不在受控术语内的行。"""
    ruleset = mapping.draft(project_id=project.id, target_standard="SDTM",
                            rules=[USUBJID_RULE, SEX_RULE], author="u-dm")
    result = mapping.preview(ruleset_id=ruleset.id,
                             rows=[{"SUBJID": "S1", "SEX": "M"}, {"SUBJID": "S2", "SEX": "X"}])
    assert result["preview"][0]["USUBJID"] == "S1"
    assert result["term_violations"] and result["term_violations"][0]["term_set"] == "SEX"


# ---------------- RUN-01 任务提交与参数校验 ----------------

@pytest.fixture()
def verified_engine(run):
    run.register_engine(engine_code="NCA", version="1.0.0",
                        capability={"analyses": ["Cmax", "AUC", "lambda_z"]},
                        io_contract={"input": "dataset:L1", "output": "params+plots"},
                        resource_profile={"cpu": 2, "mem_gb": 4}, actor="core")
    run.verify_engine(engine_code="NCA", version="1.0.0", report_ref="QVR-NCA-001", actor="qa")
    return "NCA", "1.0.0"


def test_未过QG2的数据集提交被拦截并留审计(run, verified_engine, project, dat, ext, session,
                                       audit_reader, tmp_path):
    """验收①：物理拦截 + 审计拒绝事件。"""
    src = tmp_path / "open.csv"
    src.write_text("USUBJID,TIME,CONC\nS1,0,1.0\n", encoding="utf-8")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    dat.register(dataset_code="DS-OPEN", project_id=project.id, layer="L0", actor="u-dm",
                 source_object_key=rec.object_key)        # 已登记但未锁库（未过 QG2）
    with pytest.raises(DatasetNotLocked):
        run.submit_task(project_id=project.id, task_type="NCA", dataset_code="DS-OPEN",
                        dataset_version=1, params={"auc_method": "linear"}, actor="u-dm",
                        engine_code="NCA", engine_version="1.0.0")
    session.commit()
    assert any(e.action == "deny" and e.object_type == "run_task"
               for e in audit_reader(object_type="run_task"))


def test_引擎未验证时拒绝并给出验证状态(run, project, locked_dataset, session, audit_reader):
    """验收②：未通过验证的引擎版本禁接正式任务，并列出验证状态。"""
    run.register_engine(engine_code="NCA", version="0.9.0", capability={"a": 1},
                        io_contract={"b": 2}, resource_profile={"c": 3}, actor="core")
    with pytest.raises(EngineUnverified) as exc:
        run.submit_task(project_id=project.id, task_type="NCA", dataset_code=locked_dataset,
                        dataset_version=1, params={}, actor="u-dm", engine_version="0.9.0")
    assert "验证" in str(exc.value)
    session.commit()
    assert any(e.action == "deny" for e in audit_reader(object_type="run_task"))


def test_引擎注册三要素缺一即无效(run):
    """4.1：能力声明/输入输出契约/资源画像缺一不可。"""
    with pytest.raises(PlatformError) as exc:
        run.register_engine(engine_code="NLME", version="1.0.0", capability={"a": 1},
                            io_contract={}, resource_profile={"c": 3}, actor="core")
    assert "注册无效" in str(exc.value)


def test_参数组合冲突被拒且不生成任务(run, verified_engine, project, locked_dataset, session):
    """验收③：冲突返回具体提示，不落任务。"""
    from sqlalchemy import select

    from pmx.run.models import RunTask

    with pytest.raises(PlatformError) as exc:
        run.submit_task(project_id=project.id, task_type="NLME", dataset_code=locked_dataset,
                        dataset_version=1, params={"method": "SAEM", "convergence": "gradient"},
                        actor="u-dm", engine_code="NCA", engine_version="1.0.0")
    assert "SAEM" in str(exc.value)
    assert session.execute(select(RunTask)).scalars().all() == []


def test_重复提交同一指纹返回既有任务(run, verified_engine, project, locked_dataset):
    """验收④：幂等——返回既有任务标识，不新建。"""
    kwargs = dict(project_id=project.id, task_type="NCA", dataset_code=locked_dataset,
                  dataset_version=1, params={"auc_method": "linear"}, actor="u-dm",
                  engine_code="NCA", engine_version="1.0.0")
    first, dup1 = run.submit_task(**kwargs)
    second, dup2 = run.submit_task(**kwargs)
    assert not dup1 and dup2 and first.id == second.id


def test_正常提交生成排队任务并登记复现要素(run, verified_engine, project, locked_dataset):
    """提交成功后任务为「排队中」，并带上引擎版本与数据哈希（复现三要素的前两项）。"""
    task, dup = run.submit_task(project_id=project.id, task_type="NCA",
                                dataset_code=locked_dataset, dataset_version=1,
                                params={"auc_method": "lin_up_log_down"}, actor="u-dm",
                                engine_code="NCA", engine_version="1.0.0", priority="验证")
    assert not dup and task.status == "排队中"
    assert task.engine_ref == "NCA@1.0.0" and task.engine_ref and task.data_hash
    assert run.queue_positions(project.id)[0]["task"] == task.id
