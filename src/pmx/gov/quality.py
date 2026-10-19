# -*- coding: utf-8 -*-
"""治理域：质量门状态机（GOV-07）、四眼原则工作流（GOV-04）、电子签名（GOV-05）。

三者是一套东西：门是状态机，流转靠四眼，放行靠签名。所以放在一个模块里，避免三处各写一半。

对齐 V2.1 验收标准：
  GOV-07 ① 未过 QG2 的锁库数据集被运行服务引用时拒绝（物理拦截）
         ② 未过 QG6 的报告被注册服务递交时拒绝
         ③ 判据缺项时拒绝放行并列出缺项；放行后证据被撤回时门状态回退并冻结下游
  GOV-04 ① 编制人对自己编制的实体发起复核被拒并说明角色冲突
         ② 审批期间实体被他人修改 → 在途审批作废须重启，原意见失效归档
         ③ 超时未处理流程仅提醒不自动放行
  GOV-05 ① 签名含签名人姓名、日期时间与签名含义（21 CFR Part 11 §11.50）；
           签名与记录版本绑定，改版后原签名失效、篡改可检出（§11.70）
         ② 内容哈希不一致时拒绝签名并留痕
         ③ 撤销签名以附加记录表达，原签名证据保留不可删除
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..errors import GateNotReleased, PlatformError, RoleConflict
from .models import utcnow

# ---------------- 门定义（判据取自 V2.1 §2.3 场景链与 §5.4） ----------------

GATES: dict[str, dict[str, Any]] = {
    "QG0": {"name": "立项目标与合规边界", "criteria": ("立项材料", "合规责任人确认")},
    "QG1": {"name": "方案与设计评审", "criteria": ("设计文档", "评审意见")},
    "QG2": {"name": "数据锁库放行", "criteria": ("质量校验报告", "双签记录")},
    "QG3": {"name": "模型定义评审", "criteria": ("模型定义", "复现三要素", "独立复核")},
    "QG4": {"name": "引擎基准验证", "criteria": ("基准验证报告", "复现三要素")},
    "QG5": {"name": "分析结果评审", "criteria": ("对照 SAP 的结论", "偏离清单", "复核签署")},
    "QG6": {"name": "报告审批", "criteria": ("电子签名四要素", "报告版本绑定")},
    "QG7": {"name": "归档与发布", "criteria": ("内容哈希", "归档锁定记录")},
}

STATE_DRAFT, STATE_REVIEW, STATE_APPROVE = "编制中", "待复核", "待批准"
STATE_RELEASED, STATE_REJECTED, STATE_VOID = "已放行", "已驳回", "已作废"

REVIEW_SLA = timedelta(days=3)


def new_ref(object_type: str, object_id: str) -> str:
    return f"{object_type}:{object_id}"


def content_hash(payload: Any) -> str:
    import json

    if isinstance(payload, (bytes, bytearray)):
        blob = bytes(payload)
    else:
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


class GateRecord(Base):
    """一道门的实例：受控实体 + 门 + 判据证据 + 三级签署。"""

    __tablename__ = "gov_gate_record"

    id: Mapped[str] = mapped_column(primary_key=True)
    object_type: Mapped[str] = mapped_column(index=True)
    object_id: Mapped[str] = mapped_column(index=True)
    object_version: Mapped[str] = mapped_column(default="")
    gate: Mapped[str] = mapped_column(index=True)
    state: Mapped[str] = mapped_column(default=STATE_DRAFT, index=True)
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    missing: Mapped[list] = mapped_column(JSON, default=list)
    author: Mapped[str] = mapped_column(default="")
    reviewer: Mapped[str] = mapped_column(default="")
    approver: Mapped[str] = mapped_column(default="")
    opinions: Mapped[list] = mapped_column(JSON, default=list)   # 各级意见与时间戳
    entity_hash: Mapped[str] = mapped_column(default="")          # 在途改动检测用
    voided_reason: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    released_at: Mapped[datetime | None] = mapped_column(default=None)

    @property
    def ref(self) -> str:
        return f"{self.gate}/{self.object_type}:{self.object_id}"


class Signature(Base):
    """电子签名：身份 + 时间戳 + 内容哈希 + 意图（21 CFR Part 11 §11.50）。"""

    __tablename__ = "gov_signature"

    id: Mapped[str] = mapped_column(primary_key=True)
    object_type: Mapped[str] = mapped_column(index=True)
    object_id: Mapped[str] = mapped_column(index=True)
    object_version: Mapped[str] = mapped_column(default="")
    signer_id: Mapped[str] = mapped_column(index=True)
    signer_name: Mapped[str] = mapped_column(default="")
    meaning: Mapped[str] = mapped_column(default="")          # 签名含义，如「批准」「复核」
    signed_at: Mapped[datetime] = mapped_column(default=utcnow)
    content_hash: Mapped[str] = mapped_column(default="")     # 被签内容哈希
    signature_hash: Mapped[str] = mapped_column(default="")   # 四要素合成
    revoked: Mapped[bool] = mapped_column(default=False)
    supersedes: Mapped[str] = mapped_column(default="")       # 撤销记录指向原签名
    reason: Mapped[str] = mapped_column(default="")


class QualityGateService:
    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditTrail(session)

    # ---------------- GOV-07 门状态机 ----------------

    def open_gate(self, *, gate: str, object_type: str, object_id: str, author: str,
                  evidence: dict[str, Any] | None = None, object_version: str = "",
                  trace_id: str = "") -> GateRecord:
        if gate not in GATES:
            raise PlatformError(f"未知质量门：{gate}")
        record = GateRecord(id=f"gate-{hashlib.sha256(f'{gate}{object_type}{object_id}{utcnow()}'.encode()).hexdigest()[:12]}",
                            object_type=object_type, object_id=object_id, gate=gate,
                            object_version=object_version, author=author,
                            evidence=dict(evidence or {}), state=STATE_DRAFT,
                            entity_hash=self._entity_hash(object_type, object_id, evidence))
        self.session.add(record)
        self.session.flush()
        self.audit.record(actor_id=author, action="create", object_type="gate_record",
                          object_id=record.ref, trace_id=trace_id,
                          after={"gate": gate, "object": new_ref(object_type, object_id)})
        self.session.flush()
        return record

    def submit(self, record_id: str, *, actor: str, trace_id: str = "") -> GateRecord:
        """提交放行申请：判据缺项即拒绝并列出缺项（验收③）。"""
        record = self.get(record_id)
        required = GATES[record.gate]["criteria"]
        missing = [c for c in required if not record.evidence.get(c)]
        if missing:
            record.missing = missing
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="gate_record", object_id=record.ref,
                                         outcome="deny",
                                         reason=f"{record.gate} 判据缺项：{'、'.join(missing)}",
                                         trace_id=trace_id)
            self.session.flush()
            raise PlatformError(f"{record.gate} 放行判据缺项：{'、'.join(missing)}")
        record.state = STATE_REVIEW
        record.missing = []
        record.updated_at = utcnow()
        self._opinion(record, actor, "提交放行申请")
        self.session.flush()
        return record

    def review(self, record_id: str, *, reviewer: str, comment: str = "",
               trace_id: str = "") -> GateRecord:
        record = self.get(record_id)
        if record.state != STATE_REVIEW:
            raise PlatformError(f"当前状态不可复核：{record.state}")
        self._assert_four_eyes(record, reviewer, stage="复核", trace_id=trace_id)
        record.reviewer = reviewer
        record.state = STATE_APPROVE
        record.updated_at = utcnow()
        self._opinion(record, reviewer, f"复核通过 {comment}".strip())
        self.session.flush()
        return record

    def approve(self, record_id: str, *, approver: str, comment: str = "",
                trace_id: str = "") -> GateRecord:
        record = self.get(record_id)
        if record.state != STATE_APPROVE:
            raise PlatformError(f"当前状态不可批准：{record.state}")
        self._assert_four_eyes(record, approver, stage="批准", trace_id=trace_id)
        record.approver = approver
        record.state = STATE_RELEASED
        record.released_at = utcnow()
        record.updated_at = utcnow()
        self._opinion(record, approver, f"批准放行 {comment}".strip())
        self.audit.record(actor_id=approver, action="approve", object_type="gate_record",
                          object_id=record.ref, trace_id=trace_id,
                          after={"gate": record.gate, "state": STATE_RELEASED,
                                 "evidence": record.evidence})
        self.session.flush()
        return record

    def reject(self, record_id: str, *, actor: str, reason: str,
               trace_id: str = "") -> GateRecord:
        record = self.get(record_id)
        record.state = STATE_REJECTED
        record.updated_at = utcnow()
        self._opinion(record, actor, f"驳回：{reason}")
        self.audit.record(actor_id=actor, action="deny", object_type="gate_record",
                          object_id=record.ref, outcome="deny", reason=reason,
                          trace_id=trace_id)
        self.session.flush()
        return record

    def withdraw_evidence(self, record_id: str, *, actor: str, reason: str,
                          trace_id: str = "") -> GateRecord:
        """放行后证据被撤回 → 门状态回退并冻结下游（验收③）。"""
        record = self.get(record_id)
        if record.state != STATE_RELEASED:
            raise PlatformError("仅已放行的门才有「证据撤回」一说")
        record.state = STATE_VOID
        record.voided_reason = reason
        record.updated_at = utcnow()
        self._opinion(record, actor, f"证据撤回，门状态回退：{reason}")
        self.audit.record_standalone(actor_id=actor, action="update", object_type="gate_record",
                                     object_id=record.ref, reason=f"证据撤回：{reason}",
                                     trace_id=trace_id)
        self.session.flush()
        return record

    def touch_entity(self, *, object_type: str, object_id: str, evidence: dict[str, Any],
                     actor: str, trace_id: str = "") -> list[str]:
        """实体内容变化：在途审批作废须重启，原意见归档（GOV-04 验收②）。"""
        voided = []
        for record in self._records_of(object_type, object_id):
            if record.state in (STATE_REVIEW, STATE_APPROVE):
                record.state = STATE_VOID
                record.voided_reason = f"审批期间实体被 {actor} 修改"
                record.opinions = [*record.opinions,
                                   {"actor": actor, "at": utcnow().isoformat(),
                                    "text": "实体已修改，本次审批作废，原意见归档"}]
                voided.append(record.id)
            record.entity_hash = self._entity_hash(object_type, object_id, evidence)
        self.session.flush()
        if voided:
            self.audit.record_standalone(actor_id=actor, action="update",
                                         object_type="gate_record",
                                         object_id=new_ref(object_type, object_id),
                                         reason="审批期间实体被修改，在途审批作废",
                                         trace_id=trace_id)
        return voided

    def is_released(self, *, gate: str, object_type: str, object_id: str,
                    version: str = "") -> bool:
        for record in self._records_of(object_type, object_id):
            if record.gate != gate:
                continue
            if version and record.object_version not in ("", version):
                continue
            if record.state == STATE_RELEASED:
                return True
        return False

    def require_released(self, *, gate: str, object_type: str, object_id: str,
                         version: str = "", hint: str = "") -> None:
        """下游物理拦截：未放行一律拒绝（GOV-07 验收①②）。"""
        if not self.is_released(gate=gate, object_type=object_type, object_id=object_id,
                                version=version):
            raise GateNotReleased(f"{object_id} 未通过 {gate}，下游不可引用。{hint}".strip())

    def release_dual(self, *, gate: str, object_type: str, object_id: str,
                     object_version: str, evidence: dict[str, Any], author: str,
                     signatures: dict[str, str], trace_id: str = "") -> GateRecord:
        """双签放行通道：适用于文档规定为「双签」的门（如 QG2 数据锁库）。

        与三级流转的区别：不设「复核」级——文档对 QG2 的要求是数据管理员与项目负责人
        **双签**，硬套三级会让同一人既编制又复核。但四眼仍然成立：两个签署人必须是
        不同的人，且批准角色不得与编制人重合。
        """
        if gate not in GATES:
            raise PlatformError(f"未知质量门：{gate}")
        roles = [r for r in signatures]
        if len(set(signatures.values())) != len(signatures):
            raise RoleConflict("双签必须是两名不同人员")
        approver = signatures.get("项目负责人", "")
        if not approver:
            raise RoleConflict("双签缺少「项目负责人」批准角色")
        if author and approver == author:
            self.audit.record_standalone(actor_id=approver, action="deny",
                                         object_type="gate_record",
                                         object_id=f"{gate}/{object_type}:{object_id}",
                                         outcome="deny",
                                         reason="编制人与批准人为同一人，四眼不成立",
                                         trace_id=trace_id)
            raise RoleConflict("编制人与批准人不得为同一人（四眼原则）")
        required = GATES[gate]["criteria"]
        missing = [c for c in required if not evidence.get(c)]
        if missing:
            raise PlatformError(f"{gate} 放行判据缺项：{'、'.join(missing)}")

        # reviewer/approver 也要落库：否则「四眼与签署」屏一边显示两条有效签名，
        # 一边写着「尚有角色未签」——自相矛盾，审计时无法回答谁复核、谁批准。
        reviewer = signatures.get("数据管理员", "") or next(
            (signer for role, signer in signatures.items() if role != "项目负责人"), "")
        record = GateRecord(
            id=f"gate-{hashlib.sha256(f'{gate}{object_type}{object_id}{utcnow()}'.encode()).hexdigest()[:12]}",
            object_type=object_type, object_id=object_id, gate=gate,
            object_version=object_version, author=author, evidence=dict(evidence),
            reviewer=reviewer, approver=approver,
            state=STATE_RELEASED, released_at=utcnow(),
            entity_hash=self._entity_hash(object_type, object_id, evidence),
            opinions=[{"actor": actor_, "at": utcnow().isoformat(),
                       "text": f"{role} 双签"} for role, actor_ in signatures.items()])
        self.session.add(record)
        self.session.flush()

        # **签署必须落进 Signature 表**（单一真相）。早先只写进 opinions，
        # 导致「四眼与签署」屏读不到双签、显示「未签」——把合规状态显示错了。
        # 这里复用 sign()：身份、时间戳、内容哈希、意图四要素齐全，且与门记录内容绑定。
        for role, signer in signatures.items():
            self.sign(object_type=object_type, object_id=object_id,
                      object_version=object_version,
                      content={"gate": gate, "entity_hash": record.entity_hash,
                               "evidence": evidence},
                      meaning=f"{role}·{gate} 双签放行",
                      signer_id=signer, signer_name=role, trace_id=trace_id)

        self.audit.record(actor_id=approver, action="approve", object_type="gate_record",
                          object_id=record.ref, trace_id=trace_id,
                          reason="双签放行",
                          after={"gate": gate, "roles": sorted(roles),
                                 "evidence": evidence})
        self.session.flush()
        return record

    def release_solo(self, *, gate: str, object_type: str, object_id: str,
                     object_version: str, evidence: dict[str, Any], author: str,
                     trace_id: str = "") -> GateRecord:
        """单人放行：只适用于个人使用，**证据里必须写明四眼未满足**。

        与 release_dual 的区别只有一点：不要求两个不同的人；其余（门代码、判据、留痕）
        完全一致，避免出现"单人走一条更宽松的路"这种暗门。
        """
        from .solo import SOLO_WARNING

        if gate not in GATES:
            raise PlatformError(f"未知质量门：{gate}")
        required = GATES[gate]["criteria"]
        missing = [c for c in required if not evidence.get(c)]
        if missing:
            raise PlatformError(f"{gate} 放行判据缺项：{'、'.join(missing)}")
        evidence = dict(evidence)
        evidence["单人模式"] = SOLO_WARNING
        record = GateRecord(
            id=f"gate-{hashlib.sha256(f'{gate}{object_type}{object_id}{utcnow()}'.encode()).hexdigest()[:12]}",
            object_type=object_type, object_id=object_id, gate=gate,
            object_version=object_version, author=author, evidence=evidence,
            reviewer="", approver=author, state=STATE_RELEASED, released_at=utcnow(),
            entity_hash=self._entity_hash(object_type, object_id, evidence),
            opinions=[{"actor": author, "at": utcnow().isoformat(),
                       "text": "单人模式放行（四眼未满足）"}])
        self.session.add(record)
        self.session.flush()
        self.audit.record(actor_id=author, action="approve", object_type="gate_record",
                          object_id=record.ref, trace_id=trace_id,
                          reason="单人模式放行：四眼未满足，仅限个人使用",
                          after={"gate": gate, "solo": True, "evidence": evidence})
        self.session.flush()
        return record

    def get(self, record_id: str) -> GateRecord:
        record = self.session.get(GateRecord, record_id)
        if record is None:
            raise PlatformError(f"质量门记录不存在：{record_id}")
        return record

    def overdue(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """超时未处理：只提醒，绝不自动放行（GOV-04 验收③）。"""
        now = now or datetime.now(timezone.utc)
        out = []
        for record in self.session.execute(select(GateRecord).where(
                GateRecord.state.in_([STATE_REVIEW, STATE_APPROVE]))).scalars():
            stamp = record.updated_at if record.updated_at.tzinfo else record.updated_at.replace(
                tzinfo=timezone.utc)
            if now - stamp > REVIEW_SLA:
                out.append({"record": record.id, "gate": record.gate,
                            "object": new_ref(record.object_type, record.object_id),
                            "state": record.state,
                            "days": (now - stamp).days,
                            "action": "提醒，不自动放行"})
        return out

    # ---------------- GOV-05 电子签名 ----------------

    def sign(self, *, object_type: str, object_id: str, object_version: str, content: Any,
             meaning: str, signer_id: str, signer_name: str = "",
             expected_hash: str | None = None, trace_id: str = "") -> Signature:
        """expected_hash 由业务域传入（例如报告自己算的内容哈希）：传了就强校验，
        不一致即拒绝——这样「签名绑定的是哪一版内容」由域层说了算，不靠猜。"""
        if not meaning:
            raise PlatformError("签名必须声明意图（签名含义）")
        digest = content_hash(content)
        # ② 内容哈希与登记值不一致 → 拒绝签名并留痕
        if expected_hash and expected_hash != digest:
            self.audit.record_standalone(actor_id=signer_id, action="deny",
                                         object_type="signature",
                                         object_id=new_ref(object_type, object_id),
                                         outcome="deny",
                                         reason="内容哈希与登记值不一致，拒绝签名",
                                         trace_id=trace_id)
            raise PlatformError("内容哈希与登记值不一致，拒绝签名")
        stamp = utcnow()
        signature = Signature(
            id=f"sig-{hashlib.sha256(f'{signer_id}{stamp}{digest}'.encode()).hexdigest()[:12]}",
            object_type=object_type, object_id=object_id, object_version=object_version,
            signer_id=signer_id, signer_name=signer_name or signer_id, meaning=meaning,
            signed_at=stamp, content_hash=digest,
            signature_hash=content_hash({"identity": signer_name or signer_id,
                                         "timestamp": stamp.isoformat(),
                                         "content_hash": digest, "meaning": meaning}))
        self.session.add(signature)
        self.audit.record(actor_id=signer_id, action="sign", object_type="signature",
                          object_id=signature.id, trace_id=trace_id,
                          after={"meaning": meaning, "version": object_version,
                                 "content_hash": digest, "signed_at": stamp.isoformat()})
        self.session.flush()
        return signature

    def verify(self, signature_id: str, *, content: Any) -> tuple[bool, str]:
        """校验签名是否仍有效：内容改了就失效（§11.70）。"""
        signature = self.session.get(Signature, signature_id)
        if signature is None:
            raise PlatformError(f"签名不存在：{signature_id}")
        if signature.revoked:
            return False, "签名已被撤销（撤销以附加记录表达，原签名保留）"
        if content_hash(content) != signature.content_hash:
            return False, "内容已变更，原签名失效，须重新签署"
        return True, "签名有效"

    def revoke(self, signature_id: str, *, actor: str, reason: str,
               trace_id: str = "") -> Signature:
        """③ 撤销以附加记录形式表达，原签名证据保留不可删除。"""
        original = self.session.get(Signature, signature_id)
        if original is None:
            raise PlatformError(f"签名不存在：{signature_id}")
        if original.revoked:
            raise PlatformError("该签名已被撤销")
        revocation = Signature(
            id=f"sig-{hashlib.sha256(f'revoke{signature_id}{utcnow()}'.encode()).hexdigest()[:12]}",
            object_type=original.object_type, object_id=original.object_id,
            object_version=original.object_version, signer_id=actor, signer_name=actor,
            meaning="撤销签名", content_hash=original.content_hash, revoked=True,
            supersedes=signature_id, reason=reason)
        self.session.add(revocation)
        original.revoked = True
        self.audit.record(actor_id=actor, action="update", object_type="signature",
                          object_id=original.id, trace_id=trace_id,
                          reason=f"撤销签名：{reason}", before={"revoked": False},
                          after={"revoked": True, "revocation_record": revocation.id})
        self.session.flush()
        return revocation

    def signatures_of(self, *, object_type: str, object_id: str) -> list[Signature]:
        return list(self.session.execute(
            select(Signature).where(Signature.object_type == object_type,
                                    Signature.object_id == object_id)).scalars())

    # ---------------- 内部 ----------------

    def _records_of(self, object_type: str, object_id: str) -> list[GateRecord]:
        return list(self.session.execute(
            select(GateRecord).where(GateRecord.object_type == object_type,
                                     GateRecord.object_id == object_id)).scalars())

    def _assert_four_eyes(self, record: GateRecord, actor: str, *, stage: str,
                          trace_id: str) -> None:
        conflicts = []
        if actor == record.author:
            conflicts.append(f"{actor} 是本门申请的编制人，不得{stage}自己编制的实体")
        if stage == "批准" and actor == record.reviewer:
            conflicts.append(f"{actor} 已担任复核人，不得同时批准")
        if conflicts:
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="gate_record", object_id=record.ref,
                                         outcome="deny", reason="；".join(conflicts),
                                         trace_id=trace_id)
            self.session.flush()
            raise RoleConflict("；".join(conflicts))

    @staticmethod
    def _opinion(record: GateRecord, actor: str, text: str) -> None:
        record.opinions = [*record.opinions,
                           {"actor": actor, "at": utcnow().isoformat(), "text": text}]

    @staticmethod
    def _entity_hash(object_type: str, object_id: str, evidence: dict[str, Any] | None) -> str:
        return content_hash({"object": new_ref(object_type, object_id),
                             "evidence": evidence or {}})


def gate_catalog() -> list[dict[str, Any]]:
    return [{"gate": gate, "name": meta["name"], "criteria": list(meta["criteria"])}
            for gate, meta in GATES.items()]
