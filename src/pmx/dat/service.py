# -*- coding: utf-8 -*-
"""数据集域服务：DAT-01 登记与五层分层、DAT-03 锁库与 QG2 放行。

对齐 V2.1 验收标准：
  DAT-01 ① 同一数据集标识再次登记生成新版本，既有版本不变；② 跨项目引用被拒；
         ③ 层级归属不合法被拒；④ 登记与版本递增进审计，L0 对象锁状态可查。
  DAT-03 ① 未过 QG2 的数据集在任务提交时被拦截；② 有未通过校验项则锁库被拒；
         ③ 锁库后写入返回只读错误、版本冻结；④ 解锁仅走变更控制，双签/结论/时间进审计。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from ..audit import AuditTrail
from ..errors import (AuthDenied, BusinessRule, DatasetNotLocked, PlatformError,
                      VersionFrozen)
from ..ext.models import QcReport
from ..gov.service import GovernanceService
from ..storage import ObjectStore
from .models import DOMAINS, LAYER_MEANING, LAYERS, DatasetVersion

LAYER_REQUIREMENT = {
    "L0": "L0 原始层必须指向已入库且未被加工的原始对象（不得填 derived_from）",
    "L1": "L1 标准层必须声明上游与映射版本",
    "L2": "L2 治理层由治理动作产生，须声明来源",
    "L3": "L3 分析层必须声明派生来源与运行记录",
    "L4": "L4 服务层必须声明派生来源（批准产物）",
}


class DatasetService:
    def __init__(self, session, store: ObjectStore | None = None) -> None:
        self.session = session
        self.store = store
        self.audit = AuditTrail(session)
        self.gov = GovernanceService(session)

    # ---------------- DAT-01 ----------------

    def register(self, *, dataset_code: str, project_id: str, layer: str, actor: str,
                 domain: str = "RAW", source_object_key: str = "", derived_from: str = "",
                 mapping_version: str = "", controlled_terms_version: str = "",
                 owner_id: str = "", trace_id: str = "") -> DatasetVersion:
        if layer not in LAYERS:
            raise BusinessRule(f"未知数据层：{layer}（限 {LAYERS}）")
        if domain and domain not in DOMAINS:
            raise BusinessRule(f"未知数据集域：{domain}")

        # ③ 层级归属校验
        source_sha256 = ""
        if layer == "L0":
            if not source_object_key or derived_from:
                self._deny(actor, "dataset", dataset_code, LAYER_REQUIREMENT["L0"], trace_id)
                raise BusinessRule(LAYER_REQUIREMENT["L0"])
            self._assert_object_in_project(source_object_key, project_id, actor, dataset_code)
            source_sha256 = self._object_sha256(source_object_key, actor, dataset_code)
        else:
            if not derived_from:
                self._deny(actor, "dataset", dataset_code, LAYER_REQUIREMENT[layer], trace_id)
                raise BusinessRule(LAYER_REQUIREMENT[layer])
            self._assert_derivation_same_project(derived_from, project_id, actor, dataset_code)
        if layer == "L1" and not mapping_version:
            raise BusinessRule("L1 标准层必须登记映射版本（EXT-04 产出）")

        version = self._next_version(dataset_code)
        row = DatasetVersion(dataset_code=dataset_code, version=version, project_id=project_id,
                             layer=layer, domain=domain, source_object_key=source_object_key,
                             source_sha256=source_sha256,
                             derived_from=derived_from, mapping_version=mapping_version,
                             controlled_terms_version=controlled_terms_version, owner_id=owner_id,
                             created_by=actor)
        self.session.add(row)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="dataset",
                          object_id=row.ref, trace_id=trace_id,
                          after={"layer": layer, "domain": domain, "project": project_id,
                                 "source_object_key": source_object_key,
                                 "derived_from": derived_from, "version": version})
        self.session.flush()
        return row

    def get(self, dataset_code: str, version: int | None = None) -> DatasetVersion:
        stmt = select(DatasetVersion).where(DatasetVersion.dataset_code == dataset_code)
        if version is not None:
            stmt = stmt.where(DatasetVersion.version == version)
        else:
            stmt = stmt.order_by(DatasetVersion.version.desc()).limit(1)
        row = self.session.execute(stmt).scalars().first()
        if row is None:
            raise BusinessRule(f"数据集不存在：{dataset_code}"
                                + (f"@{version}" if version else ""))
        return row

    def versions(self, dataset_code: str) -> list[DatasetVersion]:
        return list(self.session.execute(
            select(DatasetVersion).where(DatasetVersion.dataset_code == dataset_code)
            .order_by(DatasetVersion.version)).scalars())

    # ---------------- 逐人签署（11.200：签名人必须各自认证） ----------------

    def sign_lock(self, *, dataset_code: str, version: int, role: str, actor: str,
                  comment: str = "", reauthenticated: bool = False,
                  trace_id: str = "") -> dict[str, Any]:
        """一位签署人签一次。身份只认当前登录的 actor，请求里不能指定别人。

        两名签署人都到位（单人模式下只需数据管理员）时，当场完成锁库。
        """
        from .models import LOCK_ROLES, LockSignature
        from ..gov.solo import solo_mode_enabled

        row = self.get(dataset_code, version)
        if row.locked:
            raise BusinessRule(f"数据集已锁库：{row.ref}")
        if role not in LOCK_ROLES:
            raise BusinessRule(f"锁库签署角色须为 {list(LOCK_ROLES)}，当前为「{role or '未填'}」")
        roles = self.gov.effective_roles(actor, row.project_id)
        if role not in roles:
            self._deny(actor, "dataset", row.ref, f"{actor} 不具备角色 {role}", trace_id)
            raise BusinessRule(f"当前账号不具备角色「{role}」，不能以该角色签署")

        existing = list(self.session.execute(
            select(LockSignature).where(LockSignature.dataset_code == dataset_code,
                                        LockSignature.version == row.version)
            .order_by(LockSignature.created_at)).scalars())
        already = next((item for item in existing if item.role == role), None)
        if already is not None:
            if already.signer_id != actor:
                raise BusinessRule(f"角色「{role}」已由 {already.signer_id} 签署，不能替他人改签")
            return self.lock_status(dataset_code=dataset_code, version=version)
        if any(item.signer_id == actor for item in existing):
            raise BusinessRule("两名签署人须为不同人员（四眼原则）：当前账号已经签过另一个角色")

        signature = LockSignature(dataset_code=dataset_code, version=row.version, role=role,
                                  signer_id=actor, comment=comment,
                                  reauthenticated=1 if reauthenticated else 0)
        self.session.add(signature)
        self.session.flush()
        existing.append(signature)
        self.audit.record(actor_id=actor, action="sign", object_type="dataset_lock_signature",
                          object_id=f"{row.ref}/{role}", trace_id=trace_id,
                          reason=comment or "锁库签署",
                          after={"role": role, "signer": actor,
                                 "reauthenticated": bool(reauthenticated)})
        self.session.flush()

        solo = solo_mode_enabled() and len(existing) == 1 and role == "数据管理员"
        if len(existing) >= 2 or solo:
            signatures = {item.role: item.signer_id for item in existing}
            self.lock(dataset_code=dataset_code, version=row.version, actor=actor,
                      signatures=signatures, trace_id=trace_id)
            return self.lock_status(dataset_code=dataset_code, version=version)
        return self.lock_status(dataset_code=dataset_code, version=version)

    def lock_status(self, *, dataset_code: str, version: int) -> dict[str, Any]:
        """还差谁的签名、已经谁签了——界面照这个显示，不自己猜。"""
        from .models import LOCK_ROLES, LockSignature

        row = self.get(dataset_code, version)
        rows = list(self.session.execute(
            select(LockSignature).where(LockSignature.dataset_code == dataset_code,
                                        LockSignature.version == row.version)
            .order_by(LockSignature.created_at)).scalars())
        signed_roles = {item.role for item in rows}
        return {"dataset": row.ref, "locked": row.locked,
                "locked_at": row.locked_at.isoformat() if row.locked_at else "",
                "signed": [{"role": item.role, "signer": item.signer_id,
                            "comment": item.comment,
                            "reauthenticated": bool(item.reauthenticated),
                            "at": item.created_at.isoformat() if item.created_at else ""}
                           for item in rows],
                "missing": [item for item in LOCK_ROLES if item not in signed_roles],
                "required": list(LOCK_ROLES)}


    def l0_lock_status(self, dataset_code: str, version: int | None = None) -> dict[str, Any]:
        """L0 对象锁保护状态可查（DAT-01 验收④）。"""
        row = self.get(dataset_code, version)
        if row.layer != "L0" or not row.source_object_key or self.store is None:
            return {"dataset": row.ref, "lock_checked": False,
                    "reason": "非 L0 数据集或未接对象存储"}
        refs = self.store.versions(row.source_object_key)
        return {"dataset": row.ref, "lock_checked": True,
                "object_key": row.source_object_key,
                "versions": [r.as_dict() for r in refs],
                "all_locked": all(r.locked for r in refs)}

    # ---------------- DAT-03 ----------------

    def lock(self, *, dataset_code: str, version: int, actor: str,
             signatures: dict[str, str], trace_id: str = "") -> DatasetVersion:
        row = self.get(dataset_code, version)
        if row.locked:
            raise BusinessRule(f"数据集已锁库：{row.ref}")

        # ② 校验规则未全过则拒绝锁库
        report = self.session.get(QcReport, row.qc_report_id) if row.qc_report_id else None
        if report is None:
            report = self.session.execute(
                select(QcReport).where(QcReport.dataset_code == dataset_code)
                .order_by(QcReport.created_at.desc()).limit(1)).scalar_one_or_none()
        if report is None:
            self._deny(actor, "dataset", row.ref, "无质量校验报告，QG2 不予放行", trace_id)
            raise BusinessRule("无质量校验报告，不得锁库（QG2 判据缺失）")
        if not report.passed:
            self._deny(actor, "dataset", row.ref,
                       f"存在 {report.error_count} 项未通过校验（报告 {report.id}）", trace_id)
            raise BusinessRule(f"存在 {report.error_count} 项未通过校验，锁库申请被拒")

        # ④ 双签：数据管理员 + 项目负责人，且两人不同
        # 单人模式（个人使用）：允许一次签署，但四眼未满足这件事必须写进证据与审计
        from ..gov.solo import solo_mode_enabled

        solo = solo_mode_enabled() and len(signatures) == 1
        if solo:
            signer = next(iter(signatures.values()))
            roles = self.gov.effective_roles(signer, row.project_id)
            if "数据管理员" not in roles:
                self._deny(actor, "dataset", row.ref,
                           f"{signer} 不具备角色 数据管理员", trace_id)
                raise BusinessRule(f"签署人 {signer} 不具备角色 数据管理员")
        else:
            self._assert_dual_signature(row, signatures, actor, trace_id)

        row.locked = True
        from ..gov.models import utcnow
        row.locked_at = utcnow()
        row.qc_report_id = report.id
        row.signatures = dict(signatures)

        # 血缘随版本冻结：锁库后血缘不可改写（DAT-02 验收②）
        from .lineage import LineageService

        LineageService(self.session).freeze(dataset_ref=row.ref, actor=actor, trace_id=trace_id)

        # 同步登记 QG2 门记录，让「质量门状态机」成为放行的唯一口径（GOV-07 验收①②）
        from ..gov.quality import QualityGateService

        gates = QualityGateService(self.session)
        if solo:
            # 单人模式：一次签署，但证据里写明四眼未满足（不假装合规）
            gates.release_solo(
                gate="QG2", object_type="dataset", object_id=row.ref,
                object_version=str(row.version),
                # 判据要求「双签记录」这一项：单人模式下如实写"单人模式"，不伪造第二个人
                evidence={"质量校验报告": report.id,
                          "双签记录": f"单人模式：{actor}（无独立复核人）"},
                author=actor, trace_id=trace_id)
            row.signatures = {**dict(signatures), "_solo": "true"}
        else:
            gates.release_dual(
                gate="QG2", object_type="dataset", object_id=row.ref,
                object_version=str(row.version),
                evidence={"质量校验报告": report.id, "双签记录": signatures},
                # 编制人 = 数据管理员签名人。逐人签署时最后点下去的是项目负责人，
                # 若仍拿 actor 当编制人，会因为「批准人=编制人」被四眼规则拦下——
                # 那不是四眼不成立，是这里认错了编制人。
                author=signatures.get("数据管理员", actor), signatures=signatures,
                trace_id=trace_id)


        self.audit.record(actor_id=actor, action="approve", object_type="dataset",
                          object_id=row.ref, trace_id=trace_id,
                          after={"locked": True, "qc_report": report.id,
                                 "signatures": signatures,
                                 "locked_at": row.locked_at.isoformat()})
        self.session.flush()
        return row

    def assert_usable_for_run(self, *, dataset_code: str, version: int | None = None) -> DatasetVersion:
        """① 运行服务引用前的物理拦截：未过 QG2 的锁库数据集不可被引用。"""
        row = self.get(dataset_code, version)
        if not row.locked:
            raise DatasetNotLocked(f"数据集未经 QG2 锁库，不得被运行服务引用：{row.ref}")
        return row

    def write_guard(self, *, dataset_code: str, version: int | None = None) -> DatasetVersion:
        """③ 锁库后任何写入返回只读错误（版本冻结）。"""
        row = self.get(dataset_code, version)
        if row.locked:
            raise VersionFrozen(f"数据集已锁库只读，版本冻结：{row.ref}")
        return row

    def request_unlock(self, *, dataset_code: str, version: int, requester: str,
                       approver: str, change_request_id: str, trace_id: str = "") -> DatasetVersion:
        """④ 解锁仅能走变更控制：需变更单号 + 非同一人的批准人。"""
        if not change_request_id:
            self._deny(requester, "dataset", f"{dataset_code}@{version}",
                       "解锁请求缺少变更单号", trace_id)
            raise AuthDenied("解锁须走变更控制（缺少变更单号）")
        if approver == requester:
            self._deny(requester, "dataset", f"{dataset_code}@{version}",
                       "变更批准人与申请人为同一人", trace_id)
            raise BusinessRule("变更批准人不得与申请人为同一人")
        row = self.get(dataset_code, version)
        row.locked = False
        self.audit.record(actor_id=approver, action="update", object_type="dataset",
                          object_id=row.ref, trace_id=trace_id,
                          reason="变更控制下解锁",
                          before={"locked": True},
                          after={"locked": False, "change_request": change_request_id,
                                 "requester": requester})
        self.session.flush()
        return row

    # ---------------- 内部 ----------------

    def _next_version(self, dataset_code: str) -> int:
        rows = self.versions(dataset_code)
        return (max(r.version for r in rows) + 1) if rows else 1

    def _assert_object_in_project(self, object_key: str, project_id: str, actor: str,
                                  code: str) -> None:
        if not object_key.startswith(f"l0/{project_id}/"):
            self._deny(actor, "dataset", code, f"L0 对象不属于本项目：{object_key}", "")
            raise BusinessRule("L0 对象不属于本项目，跨项目引用被拒")

    def _object_sha256(self, object_key: str, actor: str, code: str) -> str:
        """L0 必须指向**已入库**的原始对象，并把它的校验和记进数据集（供 QG2 与复现用）。"""
        if self.store is None:
            return ""
        refs = self.store.versions(object_key)
        if not refs:
            self._deny(actor, "dataset", code, f"L0 对象不存在：{object_key}", "")
            raise BusinessRule(f"L0 对象不存在或未入库：{object_key}")
        latest = refs[-1]
        if not latest.locked:
            self._deny(actor, "dataset", code, f"L0 对象未开启对象锁：{object_key}", "")
            raise BusinessRule("L0 对象未处于对象锁保护下，不得登记为原始层")
        return latest.sha256

    def _assert_derivation_same_project(self, derived_from: str, project_id: str, actor: str,
                                        code: str) -> None:
        upstream_code = derived_from.split("@")[0]
        upstream = self.session.execute(
            select(DatasetVersion).where(DatasetVersion.dataset_code == upstream_code)
            .order_by(DatasetVersion.version.desc()).limit(1)).scalars().first()
        if upstream is None:
            raise BusinessRule(f"上游数据集不存在：{derived_from}")
        if upstream.project_id != project_id:
            self._deny(actor, "dataset", code,
                       f"跨项目派生：{derived_from} 属于项目 {upstream.project_id}", "")
            raise BusinessRule("跨项目引用被拒：上游数据集不属于本项目")

    def _assert_dual_signature(self, row: DatasetVersion, signatures: dict[str, str],
                               actor: str, trace_id: str) -> None:
        if len(signatures) != 2 or len(set(signatures.values())) != 2:
            raise BusinessRule("锁库须双签，且签署人须为两名不同人员")
        required = {"数据管理员", "项目负责人"}
        signed = set(signatures)
        if signed != required:
            raise BusinessRule(f"锁库双签角色不符，须为 {sorted(required)}，当前 {sorted(signed)}")
        for role, signer in signatures.items():
            roles = self.gov.effective_roles(signer, row.project_id)
            if role not in roles:
                self._deny(actor, "dataset", row.ref, f"{signer} 不具备角色 {role}", trace_id)
                raise BusinessRule(f"签署人 {signer} 不具备角色 {role}")
        if actor in signatures.values() and actor not in ("system",):
            pass  # 允许发起人同时是签署人之一，但两名签署人必须不同

    def _deny(self, actor: str, object_type: str, object_id: str, reason: str,
              trace_id: str) -> None:
        self.audit.record_standalone(actor_id=actor, action="deny", object_type=object_type,
                                     object_id=object_id, outcome="deny", reason=reason,
                                     trace_id=trace_id)


def layer_catalog() -> list[dict[str, str]]:
    return [{"layer": l, "meaning": LAYER_MEANING[l]} for l in LAYERS]
