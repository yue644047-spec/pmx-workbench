# -*- coding: utf-8 -*-
"""治理域验收测试：GOV-07 质量门状态机、GOV-04 四眼工作流、GOV-05 电子签名。

用例名带验收条款编号，可 `pytest -k 关键词` 反查。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pmx.errors import PlatformError, RoleConflict
from pmx.gov.quality import (STATE_RELEASED, STATE_VOID, QualityGateService, content_hash,
                            gate_catalog)


@pytest.fixture()
def qg(session) -> QualityGateService:
    return QualityGateService(session)


def open_gate(qg, *, gate="QG2", object_id="DS-1@1", evidence=None, author="u-dm"):
    full = {"质量校验报告": "QC-1", "双签记录": "SIG-2"} if evidence is None else evidence
    return qg.open_gate(gate=gate, object_type="dataset", object_id=object_id, author=author,
                        evidence=full, object_version="1")


# ---------------- GOV-07 质量门状态机 ----------------

def test_八道门齐备且每道都有判据(qg):
    catalog = gate_catalog()
    assert [g["gate"] for g in catalog] == [f"QG{i}" for i in range(8)]
    assert all(g["criteria"] for g in catalog)


def test_判据缺项时拒绝放行并列出缺项(qg):
    """验收③前半：缺项即拒，且明确列出缺哪一项。"""
    record = open_gate(qg, evidence={"质量校验报告": "QC-1"})        # 缺「双签记录」
    with pytest.raises(PlatformError) as exc:
        qg.submit(record.id, actor="u-dm")
    assert "双签记录" in str(exc.value)
    assert qg.get(record.id).missing == ["双签记录"]
    assert qg.get(record.id).state == "编制中"


def test_未放行的门下游不可引用(qg):
    """验收①②的机制：未放行一律拦下。"""
    open_gate(qg)
    with pytest.raises(PlatformError) as exc:
        qg.require_released(gate="QG2", object_type="dataset", object_id="DS-1@1")
    assert "未通过 QG2" in str(exc.value)


def test_三级签署后放行且下游可引用(qg, audit_reader, session):
    record = open_gate(qg)
    qg.submit(record.id, actor="u-dm")
    qg.review(record.id, reviewer="u-qa", comment="校验结论齐备")
    qg.approve(record.id, approver="u-head", comment="同意放行")
    assert qg.get(record.id).state == STATE_RELEASED
    qg.require_released(gate="QG2", object_type="dataset", object_id="DS-1@1")   # 不抛错
    session.commit()
    assert any(e.action == "approve" and e.object_type == "gate_record"
               for e in audit_reader(object_type="gate_record"))


def test_放行后证据被撤回则门状态回退并冻结下游(qg):
    """验收③后半。"""
    record = open_gate(qg)
    qg.submit(record.id, actor="u-dm")
    qg.review(record.id, reviewer="u-qa")
    qg.approve(record.id, approver="u-head")
    qg.withdraw_evidence(record.id, actor="u-qa", reason="校验报告被判定无效")
    assert qg.get(record.id).state == STATE_VOID
    with pytest.raises(PlatformError):
        qg.require_released(gate="QG2", object_type="dataset", object_id="DS-1@1")


def test_未过QG6的报告不可被递交(qg):
    """验收②：报告域同理，门是通用的。"""
    open_gate(qg, gate="QG6", object_id="RPT-9@2",
              evidence={"电子签名四要素": "SIG-1", "报告版本绑定": "RPT-9@2"})
    with pytest.raises(PlatformError) as exc:
        qg.require_released(gate="QG6", object_type="report", object_id="RPT-9@2")
    assert "QG6" in str(exc.value)


# ---------------- GOV-04 四眼工作流 ----------------

def test_编制人不得复核自己编制的实体(qg, audit_reader, session):
    """验收①：命中互斥即拒绝并说明角色冲突。"""
    record = open_gate(qg, author="u-dm")
    qg.submit(record.id, actor="u-dm")
    with pytest.raises(RoleConflict) as exc:
        qg.review(record.id, reviewer="u-dm")
    assert "编制人" in str(exc.value)
    session.commit()
    assert any(e.action == "deny" and e.object_type == "gate_record"
               for e in audit_reader(object_type="gate_record"))


def test_复核人不得同时批准(qg):
    record = open_gate(qg, author="u-dm")
    qg.submit(record.id, actor="u-dm")
    qg.review(record.id, reviewer="u-qa")
    with pytest.raises(RoleConflict) as exc:
        qg.approve(record.id, approver="u-qa")
    assert "复核人" in str(exc.value)


def test_审批期间实体被修改则在途审批作废须重启(qg):
    """验收②：作废 + 原意见归档，重启要走一遍。"""
    record = open_gate(qg, author="u-dm")
    qg.submit(record.id, actor="u-dm")
    qg.review(record.id, reviewer="u-qa")
    voided = qg.touch_entity(object_type="dataset", object_id="DS-1@1",
                             evidence={"质量校验报告": "QC-2", "双签记录": "SIG-2"},
                             actor="u-dm")
    assert voided == [record.id]
    current = qg.get(record.id)
    assert current.state == STATE_VOID and "被" in current.voided_reason
    assert any("作废" in o["text"] for o in current.opinions)     # 原意见归档保留
    with pytest.raises(PlatformError):
        qg.approve(record.id, approver="u-head")                   # 作废后不能直接批


def test_超时未处理只提醒不自动放行(qg):
    """验收③：SLA 超期只产出提醒条目，状态不前进。"""
    record = open_gate(qg, author="u-dm")
    qg.submit(record.id, actor="u-dm")
    record.updated_at = datetime.now(timezone.utc) - timedelta(days=10)
    qg.session.flush()
    reminders = qg.overdue()
    assert reminders and reminders[0]["record"] == record.id
    assert reminders[0]["action"] == "提醒，不自动放行"
    assert qg.get(record.id).state == "待复核"                     # 状态没动


# ---------------- GOV-05 电子签名 ----------------

CONTENT = {"report": "RPT-9", "body": "结论：AUC 与 SAP 一致"}


def test_签名含四要素且与版本绑定(qg):
    """验收①：身份 + 时间戳 + 内容哈希 + 意图，四要素齐全。"""
    sig = qg.sign(object_type="report", object_id="RPT-9", object_version="2",
                  content=CONTENT, meaning="批准", signer_id="u-head", signer_name="张三")
    assert sig.signer_name == "张三" and sig.meaning == "批准"
    assert sig.signed_at is not None and sig.content_hash == content_hash(CONTENT)
    assert sig.signature_hash and sig.object_version == "2"
    ok, reason = qg.verify(sig.id, content=CONTENT)
    assert ok, reason


def test_内容改动后原签名失效须重签(qg):
    """验收①：改版/改内容后签名失效，篡改可检出（§11.70）。"""
    sig = qg.sign(object_type="report", object_id="RPT-9", object_version="2",
                  content=CONTENT, meaning="批准", signer_id="u-head")
    ok, reason = qg.verify(sig.id, content={**CONTENT, "body": "结论被悄悄改了"})
    assert not ok and "内容已变更" in reason


def test_内容哈希与记录版本不一致时拒绝签名并留痕(qg, session, audit_reader):
    """验收②：先登记实体哈希，再用不一致的内容签名 → 拒绝。"""
    qg.open_gate(gate="QG6", object_type="report", object_id="RPT-9", author="u-dm",
                 evidence={"电子签名四要素": "待签", "报告版本绑定": "2"}, object_version="2")
    with pytest.raises(PlatformError) as exc:
        qg.sign(object_type="report", object_id="RPT-9", object_version="2",
                content={"tampered": True}, meaning="批准", signer_id="u-head",
                expected_hash=content_hash(CONTENT))   # 域层登记的哈希与内容不符
    assert "不一致" in str(exc.value)
    session.commit()
    assert any(e.action == "deny" and e.object_type == "signature"
               for e in audit_reader(object_type="signature"))


def test_撤销签名以附加记录表达且原签名保留(qg, session, audit_reader):
    """验收③：撤销不动原记录，另有附加记录指向它。"""
    sig = qg.sign(object_type="report", object_id="RPT-9", object_version="2",
                  content=CONTENT, meaning="批准", signer_id="u-head")
    revocation = qg.revoke(sig.id, actor="u-head", reason="结论需更正")
    assert revocation.supersedes == sig.id and revocation.revoked
    assert qg.session.get(type(sig), sig.id) is not None          # 原签名仍在
    ok, reason = qg.verify(sig.id, content=CONTENT)
    assert not ok and "撤销" in reason
    assert len(qg.signatures_of(object_type="report", object_id="RPT-9")) == 2
    session.commit()
    assert any(e.action == "update" and e.object_type == "signature"
               for e in audit_reader(object_type="signature"))


def test_签名必须声明意图(qg):
    with pytest.raises(PlatformError):
        qg.sign(object_type="report", object_id="RPT-9", object_version="2",
                content=CONTENT, meaning="", signer_id="u-head")


# ---------------- 双签放行通道（QG2 口径） ----------------

def test_双签放行要求两名不同签署人(qg):
    with pytest.raises(RoleConflict):
        qg.release_dual(gate="QG2", object_type="dataset", object_id="DS-9@1",
                        object_version="1",
                        evidence={"质量校验报告": "QC-9", "双签记录": "x"},
                        author="u-dm",
                        signatures={"数据管理员": "u-dm", "项目负责人": "u-dm"})


def test_双签放行的编制人不得兼任批准人(qg):
    with pytest.raises(RoleConflict):
        qg.release_dual(gate="QG2", object_type="dataset", object_id="DS-9@1",
                        object_version="1",
                        evidence={"质量校验报告": "QC-9", "双签记录": "x"},
                        author="u-owner",
                        signatures={"数据管理员": "u-dm", "项目负责人": "u-owner"})


def test_双签齐备即放行且下游可引用(qg):
    record = qg.release_dual(gate="QG2", object_type="dataset", object_id="DS-9@1",
                             object_version="1",
                             evidence={"质量校验报告": "QC-9", "双签记录": "SIG"},
                             author="u-dm",
                             signatures={"数据管理员": "u-dm", "项目负责人": "u-owner"})
    assert record.state == STATE_RELEASED
    qg.require_released(gate="QG2", object_type="dataset", object_id="DS-9@1")
