# -*- coding: utf-8 -*-
"""RUN-04 长时任务断点续跑的验收测试。

四条验收：① 续跑结果与一次跑完一致 ② 检查点损坏自动回退并留痕
③ 引擎版本/数据哈希不一致则拒绝续跑 ④ 种子随检查点保存、续跑可复现。
"""

from __future__ import annotations

import pytest

from pmx.errors import BusinessRule
from pmx.run.checkpoint import (CheckpointService, dump_rng, iterate, load_rng,
                                new_rng)

SEED = 20261017
STEPS = 60


@pytest.fixture()
def ckpt(session, store) -> CheckpointService:
    return CheckpointService(session, store)


@pytest.fixture()
def long_task(run, locked_dataset, project):
    """一个已提交的长时任务（引擎已注册并验证）。"""
    run.register_engine(engine_code="NLME", version="2.0.0", capability={"a": 1},
                        io_contract={"b": 2}, resource_profile={"c": 3}, actor="core")
    run.verify_engine(engine_code="NLME", version="2.0.0", report_ref="QVR-NLME", actor="qa")
    task, _ = run.submit_task(project_id=project.id, task_type="NLME",
                              dataset_code=locked_dataset, dataset_version=1,
                              params={"method": "SAEM"}, actor="u-dm",
                              engine_code="NLME", engine_version="2.0.0")
    return task


def test_写检查点并可从最近一份续跑(ckpt, long_task):
    ckpt.write(task_id=long_task.id, iteration=10, state={"value": 1.5}, seed=SEED)
    second = ckpt.write(task_id=long_task.id, iteration=20, state={"value": 2.5}, seed=SEED)
    resumed = ckpt.resume(task_id=long_task.id, engine_ref=long_task.engine_ref,
                          data_hash=long_task.data_hash)
    assert resumed["checkpoint_id"] == second.id
    assert resumed["iteration"] == 20 and resumed["seed"] == SEED
    assert resumed["state"] == {"value": 2.5}


def test_续跑结果与一次跑完一致(ckpt, long_task):
    """验收①：集成层验证项——检查点机制本身不引入数值差异。

    必须连**随机数发生器状态**一起存/取；只存种子会导致续跑时随机序列从头重放。
    """
    rng = new_rng(SEED)
    half = iterate(rng, STEPS // 2)
    ckpt.write(task_id=long_task.id, iteration=STEPS // 2, state={"value": half},
               seed=SEED, rng_state=dump_rng(rng))

    full = iterate(new_rng(SEED), STEPS)                     # 一次跑完的基准

    resumed = ckpt.resume(task_id=long_task.id, engine_ref=long_task.engine_ref,
                          data_hash=long_task.data_hash)
    continued = iterate(load_rng(resumed["rng_state"], resumed["seed"]),
                        STEPS - resumed["iteration"], start=resumed["state"]["value"])
    verdict = ckpt.compare({"value": full}, {"value": continued})
    assert verdict["consistent"], verdict


def test_只存种子会与一次跑完不一致_所以必须存发生器状态(ckpt, long_task):
    """把上面那条验收的反面钉住：只有种子时，续跑结果对不上。

    这不是测试凑数，是实测出来的坑：`random.Random(seed)` 重开会把随机序列从头再放一遍。
    """
    rng = new_rng(SEED)
    half = iterate(rng, STEPS // 2)
    ckpt.write(task_id=long_task.id, iteration=STEPS // 2, state={"value": half},
               seed=SEED)                                     # 故意不带 rng_state
    full = iterate(new_rng(SEED), STEPS)
    resumed = ckpt.resume(task_id=long_task.id, engine_ref=long_task.engine_ref,
                          data_hash=long_task.data_hash)
    seed_only = iterate(load_rng("", resumed["seed"]),
                        STEPS - resumed["iteration"], start=resumed["state"]["value"])
    assert not ckpt.compare({"value": full}, {"value": seed_only})["consistent"]


def test_检查点损坏时自动回退上一份并留痕(ckpt, long_task, store, session, audit_reader):
    """验收②：损坏的那份被标注，用的是上一份。"""
    first = ckpt.write(task_id=long_task.id, iteration=5, state={"value": 1.0}, seed=SEED)
    second = ckpt.write(task_id=long_task.id, iteration=10, state={"value": 2.0}, seed=SEED)
    # 直接改存储里的文件，模拟损坏（绕过对象锁：只读属性在测试里先解除）
    import os
    import stat

    blob_path = store._key_dir(second.object_key) / f"v{second.object_version}"
    os.chmod(blob_path, stat.S_IWRITE)
    blob_path.write_bytes(b'{"broken": ')
    session.flush()

    resumed = ckpt.resume(task_id=long_task.id, engine_ref=long_task.engine_ref,
                          data_hash=long_task.data_hash)
    assert resumed["checkpoint_id"] == first.id
    assert resumed["fallbacks"] and "损坏" in resumed["fallbacks"][0]["reason"]
    session.commit()
    assert any("回退" in e.reason for e in audit_reader(object_type="checkpoint"))


def test_全部检查点损坏时拒绝续跑(ckpt, long_task, store, session):
    import os
    import stat

    row = ckpt.write(task_id=long_task.id, iteration=1, state={"value": 1.0}, seed=SEED)
    blob_path = store._key_dir(row.object_key) / f"v{row.object_version}"
    os.chmod(blob_path, stat.S_IWRITE)
    blob_path.write_bytes(b"not-json")
    session.flush()
    with pytest.raises(BusinessRule) as exc:
        ckpt.resume(task_id=long_task.id, engine_ref=long_task.engine_ref,
                    data_hash=long_task.data_hash)
    assert "从头重跑" in str(exc.value)


def test_引擎版本不一致则拒绝续跑(ckpt, long_task, audit_reader, session):
    """验收③前半。"""
    ckpt.write(task_id=long_task.id, iteration=3, state={"value": 1.0}, seed=SEED)
    with pytest.raises(BusinessRule) as exc:
        ckpt.resume(task_id=long_task.id, engine_ref="NLME@3.0.0",
                    data_hash=long_task.data_hash)
    assert "引擎版本不一致" in str(exc.value)
    session.commit()
    assert any(e.action == "deny" and e.object_type == "checkpoint"
               for e in audit_reader(object_type="checkpoint"))


def test_数据哈希不一致则拒绝续跑(ckpt, long_task):
    """验收③后半：输入数据在中断后被改过，旧检查点作废。"""
    ckpt.write(task_id=long_task.id, iteration=3, state={"value": 1.0}, seed=SEED)
    with pytest.raises(BusinessRule) as exc:
        ckpt.resume(task_id=long_task.id, engine_ref=long_task.engine_ref,
                    data_hash="f" * 64)
    assert "数据哈希不一致" in str(exc.value)


def test_缺少种子则拒绝写检查点(ckpt, long_task):
    """验收④：种子随检查点保存，没种子就没有可复现性。"""
    with pytest.raises(BusinessRule) as exc:
        ckpt.write(task_id=long_task.id, iteration=1, state={"value": 1.0}, seed=None)
    assert "种子" in str(exc.value)


def test_没有检查点时拒绝续跑(ckpt, long_task):
    with pytest.raises(BusinessRule) as exc:
        ckpt.resume(task_id=long_task.id, engine_ref=long_task.engine_ref,
                    data_hash=long_task.data_hash)
    assert "没有可用检查点" in str(exc.value)


def test_检查点落对象存储且只读版本化(ckpt, long_task, store):
    row = ckpt.write(task_id=long_task.id, iteration=7, state={"value": 3.0}, seed=SEED)
    assert row.object_key.startswith(f"checkpoints/{long_task.id}/")
    refs = store.versions(row.object_key)
    assert refs and refs[-1].locked                     # 对象锁保护


def test_保留份数策略会清理旧检查点(ckpt, long_task):
    for i in range(1, 6):
        ckpt.write(task_id=long_task.id, iteration=i, state={"value": i}, seed=SEED, keep=2)
    assert [r.iteration for r in ckpt.history(long_task.id)] == [4, 5]


def test_续跑会在任务上留下续跑痕迹(ckpt, long_task, session):
    ckpt.write(task_id=long_task.id, iteration=9, state={"value": 1.0}, seed=SEED)
    ckpt.resume(task_id=long_task.id, engine_ref=long_task.engine_ref,
                data_hash=long_task.data_hash)
    task = session.get(type(long_task), long_task.id)
    assert "resume-from:" in task.environment_snapshot and f"seed={SEED}" in task.environment_snapshot
