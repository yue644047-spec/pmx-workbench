# -*- coding: utf-8 -*-
"""MOD-01/02/03 的验收测试：模型定义、复现三要素、QG3 评审。

MOD-01 四条、MOD-02 四条、MOD-03 四条，逐条对应 V2.1 的验收标准。
"""

from __future__ import annotations

import pytest

from pmx.errors import BusinessRule, GateNotReleased, PlatformError, RoleConflict
from pmx.mod.service import ModelService
from pmx.run.service import RunService

STRUCTURE = {"compartments": "一室", "absorption": "静脉推注"}
PARAMS = {"CL": 1.5, "V": 10.0}


@pytest.fixture()
def mod(session, store) -> ModelService:
    return ModelService(session, store)


def make_model(mod, project, *, code="M-1", variables=None, dataset=None, assumptions=None):
    return mod.create(project_id=project.id, code=code, structure=STRUCTURE, params=PARAMS,
                      actor="u-dm", name="一室静脉推注",
                      variables=variables if variables is not None else ["USUBJID", "TIME", "CONC"],
                      dataset_code=dataset[0] if dataset else locked_code(),
                      dataset_version=dataset[1] if dataset else 1,
                      assumptions=assumptions or [{"text": "一室模型", "basis": "文献 A"}])


_LOCKED = {"code": None}


def locked_code() -> str:
    return _LOCKED["code"]


@pytest.fixture(autouse=True)
def _remember_dataset(locked_dataset):
    _LOCKED["code"] = locked_dataset
    yield
    _LOCKED["code"] = None


def complete_triple(mod, model, *, engine_ref="NLME@2.0.0", image="registry/nlme:2.0.0",
                    data_hash="d" * 64):
    return mod.mark_reproducible(model_id=model.id, engine_ref=engine_ref, data_hash=data_hash,
                                 env_snapshot="python3.13/gcc13.2/openblas0.3.26",
                                 engine_image=image, actor="core")


# ---------------- MOD-01 定义 ----------------

def test_引用不存在的变量被拒并留审计(mod, project, audit_reader, session):
    """验收①。"""
    with pytest.raises(BusinessRule) as exc:
        make_model(mod, project, variables=["USUBJID", "TIME", "不存在的列"])
    assert "不存在的列" in str(exc.value)
    session.commit()
    assert any(e.action == "deny" and e.object_type == "model_definition"
               for e in audit_reader(object_type="model_definition"))


def test_引用不存在的数据集版本被拒(mod, project):
    with pytest.raises(BusinessRule):
        mod.create(project_id=project.id, code="M-BAD", structure=STRUCTURE, params=PARAMS,
                   actor="u-dm", dataset_code="DS-NOT-EXIST", dataset_version=9)


def test_参数越界给出具体约束提示(mod, project):
    """验收③：负清除率初值要被拒，并说明约束。"""
    with pytest.raises(BusinessRule) as exc:
        mod.create(project_id=project.id, code="M-NEG", structure=STRUCTURE,
                   params={"CL": -1.0, "V": 10.0}, actor="u-dm")
    assert "清除率必须为正" in str(exc.value)
    with pytest.raises(BusinessRule) as exc2:
        mod.create(project_id=project.id, code="M-F", structure=STRUCTURE,
                   params={"CL": 1.0, "V": 10.0, "F": 1.5}, actor="u-dm")
    assert "生物利用度" in str(exc2.value)


def test_已发布版本不得就地修改须另存新版本(mod, project):
    """验收②。"""
    model = make_model(mod, project)
    complete_triple(mod, model)
    mod.submit_review(model_id=model.id, actor="u-dm")
    mod.release(model_id=model.id, reviewer="u-qa", approver="u-head", actor="u-dm")
    with pytest.raises(BusinessRule) as exc:
        mod.update(model.id, actor="u-dm", params={"CL": 2.0, "V": 10.0})
    assert "另存新版本" in str(exc.value)
    newer = mod.new_version(model_id=model.id, actor="u-dm",
                            changes={"params": {"CL": 2.0, "V": 10.0}})
    assert newer.version == model.version + 1 and newer.derived_from == model.ref


def test_定义可解析为可执行对象且参数一致(mod, project):
    """验收④：保存前后同一输入得到同一输出。"""
    model = make_model(mod, project)
    before = mod.to_executable(model.id).predict([0, 1, 2], dose=100.0)
    reloaded = mod.get(model.id)
    after = mod.to_executable(reloaded.id).predict([0, 1, 2], dose=100.0)
    assert before == after
    assert abs(before[0] - 10.0) < 1e-9            # C0 = Dose/V = 100/10


# ---------------- MOD-02 复现三要素 ----------------

def test_三要素缺项时拒绝标记为可复现(mod, project):
    """验收①：列出缺项。"""
    model = make_model(mod, project)
    with pytest.raises(BusinessRule) as exc:
        mod.mark_reproducible(model_id=model.id, engine_ref="NLME@2.0.0", data_hash="",
                              env_snapshot="", actor="core")
    assert "数据版本哈希" in str(exc.value) and "运行环境快照" in str(exc.value)
    assert mod.reproducibility_of(model.id).marked is False


def test_登记完整后可标记为可复现(mod, project):
    model = make_model(mod, project)
    row = complete_triple(mod, model)
    assert row.marked is True and row.engine_image == "registry/nlme:2.0.0"


def test_数据哈希不符时复算终止并提示数据已变更(mod, project, audit_reader, session):
    """验收②。"""
    model = make_model(mod, project)
    complete_triple(mod, model)
    with pytest.raises(BusinessRule) as exc:
        mod.recompute(model_id=model.id, current_data_hash="e" * 64,
                      current_engine_ref="NLME@2.0.0", actor="u-dm")
    assert "数据已变更" in str(exc.value)
    session.commit()
    assert any(e.action == "deny" and e.object_type == "model_recompute"
               for e in audit_reader(object_type="model_recompute"))


def test_引擎主版本变更后复算使用归档镜像(mod, project):
    """验收③。"""
    model = make_model(mod, project)
    complete_triple(mod, model, engine_ref="NLME@2.0.0", image="registry/nlme:2.0.0")
    out = mod.recompute(model_id=model.id, current_data_hash="d" * 64,
                        current_engine_ref="NLME@3.1.0", actor="u-dm")
    assert out["used_archived_image"] is True
    assert out["engine_image"] == "registry/nlme:2.0.0"     # 用归档镜像，不是 3.1.0
    same = mod.recompute(model_id=model.id, current_data_hash="d" * 64,
                         current_engine_ref="NLME@2.1.0", actor="u-dm")
    assert same["used_archived_image"] is False             # 同主版本用当前版本


def test_一键复算结果与原次一致(mod, project):
    """验收④。"""
    model = make_model(mod, project)
    complete_triple(mod, model)
    original = {"CL": 1.5, "V": 10.0}
    out = mod.recompute(model_id=model.id, current_data_hash="d" * 64,
                        current_engine_ref="NLME@2.0.0", actor="u-dm",
                        results=dict(original), reference=original)
    assert out["consistent"] is True and out["differences"] == []


# ---------------- MOD-03 QG3 评审 ----------------

def test_三要素缺失或假设无依据时拒绝放行(mod, project, audit_reader, session):
    """验收①：缺项清单随拒绝事件入审计。"""
    model = make_model(mod, project, assumptions=[{"text": "一室模型", "basis": ""}])
    complete_triple(mod, model)
    with pytest.raises(BusinessRule) as exc:
        mod.submit_review(model_id=model.id, actor="u-dm")
    assert "缺少依据" in str(exc.value)
    session.commit()
    assert any(e.action == "deny" and "QG3" in (e.reason or "")
               for e in audit_reader(object_type="model_definition"))


def test_编制人不得自评(mod, project):
    """验收②。"""
    model = make_model(mod, project)
    complete_triple(mod, model)
    mod.submit_review(model_id=model.id, actor="u-dm")
    with pytest.raises(RoleConflict):
        mod.release(model_id=model.id, reviewer="u-dm", approver="u-head", actor="u-dm")


def test_评审期间定义变更则评审重置(mod, project):
    """验收③。"""
    model = make_model(mod, project)
    complete_triple(mod, model)
    mod.submit_review(model_id=model.id, actor="u-dm")
    assert mod.get(model.id).state == "评审中"
    mod.touch_definition(model_id=model.id, actor="u-dm",
                         changes={"covariates": ["WT"]})
    assert mod.get(model.id).state == "草稿"
    assert any("重置" in o["text"] for o in mod.get(model.id).opinions)


def test_放行后可提交正式计算任务_未放行则被拒(mod, project, run, session, locked_dataset):
    """验收④：运行服务侧的物理拦截。"""
    run.register_engine(engine_code="NLME", version="2.0.0", capability={"a": 1},
                        io_contract={"b": 2}, resource_profile={"c": 3}, actor="core")
    run.verify_engine(engine_code="NLME", version="2.0.0", report_ref="QVR", actor="qa")
    model = make_model(mod, project, code="M-RUN")

    with pytest.raises(GateNotReleased) as exc:
        run.submit_task(project_id=project.id, task_type="NLME", dataset_code=locked_dataset,
                        dataset_version=1, params={"method": "SAEM"}, actor="u-dm",
                        engine_code="NLME", engine_version="2.0.0", model_ref=model.ref)
    assert "QG3" in str(exc.value)

    complete_triple(mod, model, engine_ref="NLME@2.0.0")
    mod.submit_review(model_id=model.id, actor="u-dm")
    mod.release(model_id=model.id, reviewer="u-qa", approver="u-head", actor="u-dm")
    task, _ = run.submit_task(project_id=project.id, task_type="NLME",
                              dataset_code=locked_dataset, dataset_version=1,
                              params={"method": "SAEM"}, actor="u-dm",
                              engine_code="NLME", engine_version="2.0.0", model_ref=model.ref)
    assert task.status == "排队中"
