# -*- coding: utf-8 -*-
"""模型域服务：MOD-01 定义与校验、MOD-02 复现三要素、MOD-03 QG3 评审。

对齐 V2.1 验收标准：
  MOD-01 ① 引用不存在的变量/数据集版本 → 拒绝并留拒绝审计 ② 已发布版本不得就地修改（另存新版本）
         ③ 参数越界给出具体约束提示 ④ 保存的定义可解析为可执行模型对象，复算参数一致
  MOD-02 ① 三要素缺一 → 「标记为可复现」被拒并列出缺失项 ② 数据哈希不符 → 复算终止并提示数据已变更
         ③ 引擎主版本变更后复算自动使用**归档镜像** ④ 登记完整的模型可一键复算且结果一致
  MOD-03 ① 假设无依据或三要素缺失 → 拒绝放行并列出缺项 ② 编制人不得自评
         ③ 评审中定义被变更 → 评审实例重置为待评审 ④ 未放行模型提交正式计算的请求被运行服务拒绝
"""

from __future__ import annotations

import csv
import io
import json
import math
from typing import Any

from sqlalchemy import select

from ..audit import AuditTrail
from ..dat.service import DatasetService
from ..errors import BusinessRule, GateNotReleased, PlatformError, RoleConflict
from ..gov.models import utcnow
from ..gov.quality import QualityGateService, content_hash
from ..storage import ObjectStore
from .models import (ABSORPTIONS, PARAM_CONSTRAINTS, STATE_DRAFT, STATE_RELEASED, STATE_REVIEW,
                     STRUCTURES, ModelDefinition, RecomputeRecord, Reproducibility)

TRIPLE_FIELDS = (("engine_ref", "引擎版本"), ("data_hash", "数据版本哈希"),
                 ("env_snapshot", "运行环境快照"))


class ModelService:
    def __init__(self, session, store: ObjectStore | None = None) -> None:
        self.session = session
        self.store = store
        self.audit = AuditTrail(session)
        self.gates = QualityGateService(session)

    # ---------------- MOD-01 定义 ----------------

    def create(self, *, project_id: str, code: str, structure: dict, params: dict,
               actor: str, name: str = "", random_effects: dict | None = None,
               covariates: list | None = None, variables: list | None = None,
               assumptions: list | None = None, dataset_code: str = "",
               dataset_version: int = 1, trace_id: str = "") -> ModelDefinition:
        self._validate_structure(structure)
        self._validate_params(params)                                  # ③ 参数越界
        if dataset_code:
            self._assert_dataset_and_variables(dataset_code, dataset_version,
                                               variables or [], actor, code, trace_id)
        version = 1 + max([m.version for m in self._by_code(code)] or [0])
        model = ModelDefinition(
            project_id=project_id, code=code, version=version, name=name or code,
            structure=dict(structure), params=dict(params),
            random_effects=dict(random_effects or {}), covariates=list(covariates or []),
            variables=list(variables or []), assumptions=list(assumptions or []),
            dataset_code=dataset_code, dataset_version=dataset_version, author=actor)
        model.definition_hash = content_hash(self._executable_payload(model))
        self.session.add(model)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="model_definition",
                          object_id=model.ref, trace_id=trace_id,
                          after={"structure": structure, "params": params,
                                 "dataset": f"{dataset_code}@{dataset_version}",
                                 "hash": model.definition_hash})
        self.session.flush()
        return model

    def new_version(self, *, model_id: str, actor: str, changes: dict[str, Any] | None = None,
                    trace_id: str = "") -> ModelDefinition:
        """② 已发布版本不得就地修改：另存新版本，版本号递增。"""
        base = self.get(model_id)
        merged = {"structure": base.structure, "params": base.params,
                  "random_effects": base.random_effects, "covariates": base.covariates,
                  "variables": base.variables, "assumptions": base.assumptions,
                  "dataset_code": base.dataset_code, "dataset_version": base.dataset_version}
        merged.update(changes or {})
        new = ModelDefinition(
            project_id=base.project_id, code=base.code,
            version=1 + max([m.version for m in self._by_code(base.code)] or [0]),
            name=base.name, structure=dict(merged["structure"]), params=dict(merged["params"]),
            random_effects=dict(merged["random_effects"]), covariates=list(merged["covariates"]),
            variables=list(merged["variables"]), assumptions=list(merged["assumptions"]),
            dataset_code=merged["dataset_code"], dataset_version=merged["dataset_version"],
            author=actor, derived_from=base.ref)
        new.definition_hash = content_hash(self._executable_payload(new))
        self.session.add(new)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="model_definition",
                          object_id=new.ref, trace_id=trace_id,
                          reason=f"由 {base.ref} 另存新版本",
                          after={"changes": list((changes or {}).keys())})
        self.session.flush()
        return new

    def update(self, model_id: str, *, actor: str, **changes: Any) -> ModelDefinition:
        """就地修改只允许发生在草稿且未放行的版本上。"""
        model = self.get(model_id)
        if model.state != STATE_DRAFT or self._released(model.code, model.version):
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="model_definition", object_id=model.ref,
                                         outcome="deny",
                                         reason="已发布/已评审版本不允许就地修改，须另存新版本")
            raise BusinessRule(f"{model.ref} 已发布或已进入评审，不得就地修改；请另存新版本")
        if "params" in changes:
            self._validate_params(changes["params"])
        if "structure" in changes:
            self._validate_structure(changes["structure"])
        for key, value in changes.items():
            setattr(model, key, value)
        model.definition_hash = content_hash(self._executable_payload(model))
        self.session.flush()
        return model

    def to_executable(self, model_id: str) -> "ExecutableModel":
        """④ 把定义解析成可执行模型对象（引擎侧的输入契约）。"""
        model = self.get(model_id)
        return ExecutableModel(model)

    # ---------------- MOD-02 复现三要素 ----------------

    def mark_reproducible(self, *, model_id: str, engine_ref: str, data_hash: str,
                          env_snapshot: str, actor: str, engine_image: str = "",
                          trace_id: str = "") -> Reproducibility:
        model = self.get(model_id)
        row = self.session.get(Reproducibility, model.id) or Reproducibility(model_id=model.id)
        row.engine_ref, row.data_hash, row.env_snapshot = engine_ref, data_hash, env_snapshot
        row.engine_image = engine_image or engine_ref
        missing = [label for field, label in TRIPLE_FIELDS if not getattr(row, field)]
        row.missing = missing
        if missing:
            row.marked = False
            self.session.add(row)
            self.session.flush()
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="reproducibility", object_id=model.ref,
                                         outcome="deny",
                                         reason=f"复现三要素缺项：{'、'.join(missing)}",
                                         trace_id=trace_id)
            raise BusinessRule(f"复现三要素缺项，不得标记为可复现：{'、'.join(missing)}")
        row.marked, row.marked_by, row.marked_at = True, actor, utcnow()
        self.session.add(row)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="reproducibility",
                          object_id=model.ref, trace_id=trace_id,
                          after={"engine_ref": engine_ref, "data_hash": data_hash,
                                 "engine_image": row.engine_image})
        self.session.flush()
        return row

    def reproducibility_of(self, model_id: str) -> Reproducibility:
        row = self.session.get(Reproducibility, model_id)
        if row is None:
            raise PlatformError(f"模型尚未登记复现三要素：{model_id}")
        return row

    def recompute(self, *, model_id: str, current_data_hash: str, current_engine_ref: str,
                  actor: str, results: dict[str, Any] | None = None,
                  reference: dict[str, Any] | None = None,
                  trace_id: str = "") -> dict[str, Any]:
        """一键复算：数据已变更则终止；引擎主版本变更则用归档镜像（验收②③）。"""
        model = self.get(model_id)
        row = self.reproducibility_of(model.id)
        if not row.marked:
            raise BusinessRule("该模型未标记为可复现，不能复算")

        # ② 数据哈希不符 → 终止并提示数据已变更
        if current_data_hash != row.data_hash:
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="model_recompute", object_id=model.ref,
                                         outcome="deny",
                                         reason="数据已变更：哈希与登记值不一致，复算终止",
                                         trace_id=trace_id)
            raise BusinessRule("数据已变更：当前数据哈希与复现登记不一致，复算已终止")

        # ③ 引擎主版本变更 → 用归档镜像，不用当前版本
        current_major = current_engine_ref.split("@")[-1].split(".")[0]
        archived_major = row.engine_ref.split("@")[-1].split(".")[0]
        used_archived = current_major != archived_major
        image = row.engine_image if used_archived else current_engine_ref

        verdict = {"consistent": None, "differences": []}
        if results is not None and reference is not None:
            verdict = compare_results(reference, results)

        record = RecomputeRecord(model_id=model.id, engine_ref=row.engine_ref,
                                 engine_image=image, used_archived_image=used_archived,
                                 data_hash=current_data_hash,
                                 consistent=bool(verdict["consistent"]),
                                 differences=verdict["differences"], actor=actor)
        self.session.add(record)
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="model_recompute",
                          object_id=record.id, trace_id=trace_id,
                          after={"model": model.ref, "engine_image": image,
                                 "used_archived_image": used_archived,
                                 "consistent": verdict["consistent"]})
        self.session.flush()
        return {"model": model.ref, "engine_ref": row.engine_ref, "engine_image": image,
                "used_archived_image": used_archived,
                "note": ("引擎主版本已变更，本次复算使用归档镜像"
                         if used_archived else "引擎版本未跨主版本，使用当前版本"),
                "data_hash": row.data_hash, "env_snapshot": row.env_snapshot,
                "definition_hash": model.definition_hash,
                "consistent": verdict["consistent"], "differences": verdict["differences"],
                "recompute_id": record.id}

    # ---------------- MOD-03 QG3 评审 ----------------

    def submit_review(self, *, model_id: str, actor: str, trace_id: str = "") -> ModelDefinition:
        model = self.get(model_id)
        missing: list[str] = []
        if not model.assumptions:
            missing.append("结构假设依据")
        else:
            missing += [f"假设「{a.get('text', a)}」缺少依据"
                        for a in model.assumptions
                        if isinstance(a, dict) and not a.get("basis")]
        row = self.session.get(Reproducibility, model.id)
        missing += [label for field, label in TRIPLE_FIELDS
                    if row is None or not getattr(row, field)]
        if missing:
            self.audit.record_standalone(actor_id=actor, action="deny",
                                         object_type="model_definition", object_id=model.ref,
                                         outcome="deny",
                                         reason=f"QG3 判据缺项：{'、'.join(missing)}",
                                         trace_id=trace_id)
            raise BusinessRule(f"QG3 放行判据缺项：{'、'.join(missing)}")
        model.state = STATE_REVIEW
        self.session.flush()
        return model

    def touch_definition(self, *, model_id: str, actor: str, changes: dict[str, Any],
                         trace_id: str = "") -> ModelDefinition:
        """③ 评审期间定义被变更 → 评审实例重置为待评审（原意见归档）。"""
        model = self.get(model_id)
        if model.state == STATE_REVIEW:
            model.state = STATE_DRAFT
            model.opinions = [*model.opinions,
                              {"actor": actor, "at": utcnow().isoformat(),
                               "text": "评审期间定义被变更，评审实例重置为待评审"}]
            for gate in self.gates._records_of("model_definition", model.id):
                if gate.gate == "QG3" and gate.state == "已放行":
                    self.gates.withdraw_evidence(gate.id, actor=actor,
                                                 reason="模型定义变更，QG3 放行作废")
        for key, value in changes.items():
            setattr(model, key, value)
        model.definition_hash = content_hash(self._executable_payload(model))
        self.session.flush()
        return model

    def release(self, *, model_id: str, reviewer: str, approver: str, actor: str,
                trace_id: str = "") -> ModelDefinition:
        """四眼放行：编制人不得自评（验收②），放行即登记 QG3 门记录。"""
        model = self.get(model_id)
        if model.state != STATE_REVIEW:
            raise BusinessRule(f"模型当前状态不可放行：{model.state}")
        if reviewer == model.author or approver == model.author or reviewer == approver:
            self.audit.record_standalone(actor_id=approver, action="deny",
                                         object_type="model_definition", object_id=model.ref,
                                         outcome="deny", reason="四眼原则不满足：编制人不得自评或自批",
                                         trace_id=trace_id)
            raise RoleConflict("四眼原则不满足：评审人与批准人不得是编制人，且两者须不同人")
        row = self.reproducibility_of(model.id)
        gate = self.gates.open_gate(gate="QG3", object_type="model_definition",
                                    object_id=model.id, author=model.author,
                                    object_version=str(model.version),
                                    evidence={"模型定义": model.definition_hash,
                                              "复现三要素": f"{row.engine_ref}/{row.data_hash[:12]}",
                                              "独立复核": reviewer})
        self.gates.submit(gate.id, actor=model.author)
        self.gates.review(gate.id, reviewer=reviewer)
        self.gates.approve(gate.id, approver=approver)
        model.state = STATE_RELEASED
        self.session.flush()
        return model

    def ensure_released(self, model_ref: str, *, hint: str = "") -> ModelDefinition:
        """④ 未放行的模型不得提交正式计算任务（运行服务侧调用）。"""
        model = self.get_by_ref(model_ref)
        if not self.gates.is_released(gate="QG3", object_type="model_definition",
                                      object_id=model.id, version=str(model.version)):
            raise GateNotReleased(
                f"模型 {model.ref} 未通过 QG3 评审，不得提交正式计算任务。{hint}".strip())
        return model

    # ---------------- 查询 ----------------

    def get(self, model_id: str) -> ModelDefinition:
        model = self.session.get(ModelDefinition, model_id)
        if model is None:
            raise PlatformError(f"模型定义不存在：{model_id}")
        return model

    def get_by_ref(self, model_ref: str) -> ModelDefinition:
        code, _, version = model_ref.partition("@")
        stmt = select(ModelDefinition).where(ModelDefinition.code == code)
        if version:
            stmt = stmt.where(ModelDefinition.version == int(version))
        else:
            stmt = stmt.order_by(ModelDefinition.version.desc())
        model = self.session.execute(stmt.limit(1)).scalars().first()
        if model is None:
            raise PlatformError(f"模型定义不存在：{model_ref}")
        return model

    def _by_code(self, code: str) -> list[ModelDefinition]:
        return list(self.session.execute(
            select(ModelDefinition).where(ModelDefinition.code == code)).scalars())

    def _released(self, code: str, version: int) -> bool:
        for model in self._by_code(code):
            if model.version == version and model.state == STATE_RELEASED:
                return True
        return False

    # ---------------- 内部校验 ----------------

    @staticmethod
    def _validate_structure(structure: dict) -> None:
        if not structure:
            raise BusinessRule("模型定义缺少结构模型（房室数与吸收方式）")
        compartments = structure.get("compartments")
        if compartments not in STRUCTURES:
            raise BusinessRule(f"房室结构不合法：{compartments}（限 {STRUCTURES}）")
        absorption = structure.get("absorption")
        if absorption not in ABSORPTIONS:
            raise BusinessRule(f"吸收方式不合法：{absorption}（限 {ABSORPTIONS}）")

    @staticmethod
    def _validate_params(params: dict) -> None:
        if not params:
            raise BusinessRule("模型参数与初值不能为空")
        for name, value in params.items():
            rule = PARAM_CONSTRAINTS.get(name)
            if rule is None:
                continue
            if not isinstance(value, (int, float)) or math.isnan(float(value)):
                raise BusinessRule(f"参数 {name} 必须是数值（当前 {value!r}）")
            if "min_exclusive" in rule and not float(value) > float(rule["min_exclusive"]):
                raise BusinessRule(f"参数 {name}={value} 越界：{rule['desc']}"
                                   f"（单位 {rule['unit']}）")
            if "min_inclusive" in rule and not float(value) >= float(rule["min_inclusive"]):
                raise BusinessRule(f"参数 {name}={value} 越界：{rule['desc']}")
            if "max_inclusive" in rule and not float(value) <= float(rule["max_inclusive"]):
                raise BusinessRule(f"参数 {name}={value} 越界：{rule['desc']}")

    def _assert_dataset_and_variables(self, dataset_code: str, dataset_version: int,
                                      variables: list[str], actor: str, code: str,
                                      trace_id: str) -> None:
        try:
            dataset = DatasetService(self.session, self.store).get(dataset_code,
                                                                  dataset_version)
        except PlatformError as exc:
            self._deny(actor, code, f"引用的数据集版本不存在：{dataset_code}@{dataset_version}",
                       trace_id)
            raise BusinessRule(str(exc)) from exc
        columns = self._columns_of(dataset.source_object_key)
        unknown = [v for v in variables if columns and v not in columns]
        if unknown:
            self._deny(actor, code, f"引用了数据集中不存在的变量：{unknown}", trace_id)
            raise BusinessRule(f"以下变量不在 {dataset_code}@{dataset_version} 中：{unknown}")

    def _columns_of(self, object_key: str) -> list[str]:
        """DEV：从 L0 的 CSV 对象读表头（生产应从 L1 标准层读列元数据）。"""
        if not object_key or self.store is None or not object_key.endswith(".csv"):
            return []
        try:
            blob = self.store.get(object_key)
        except Exception:
            return []
        reader = csv.reader(io.StringIO(blob.decode("utf-8-sig")))
        return next(reader, [])

    def _deny(self, actor: str, code: str, reason: str, trace_id: str) -> None:
        self.audit.record_standalone(actor_id=actor, action="deny",
                                     object_type="model_definition", object_id=code,
                                     outcome="deny", reason=reason, trace_id=trace_id)

    @staticmethod
    def _executable_payload(model: ModelDefinition) -> dict[str, Any]:
        return {"structure": model.structure, "params": model.params,
                "random_effects": model.random_effects, "covariates": model.covariates,
                "dataset": f"{model.dataset_code}@{model.dataset_version}"}


class ExecutableModel:
    """可执行模型对象：引擎拿它做预测。一室静脉推注给解析解，其余待引擎实现。"""

    def __init__(self, model: ModelDefinition) -> None:
        self.ref = model.ref
        self.structure = dict(model.structure)
        self.params = dict(model.params)
        self.random_effects = dict(model.random_effects)
        self.definition_hash = model.definition_hash

    def predict(self, times: list[float], dose: float) -> list[float]:
        """目前只实现一室静脉推注的解析解（C = C0·e^(−k·t)），用于验证
        「保存前后参数一致」（MOD-01 验收④）；其余结构由引擎内核实现。"""
        if self.structure.get("compartments") != "一室" or \
                self.structure.get("absorption") != "静脉推注":
            raise BusinessRule("当前可执行对象仅支持一室静脉推注（其余结构待引擎内核）")
        volume, clearance = self.params.get("V"), self.params.get("CL")
        if not volume or not clearance:
            raise BusinessRule("一室静脉推注需要 V 与 CL 两个参数")
        c0, k = dose / float(volume), float(clearance) / float(volume)
        return [c0 * math.exp(-k * t) for t in times]


def compare_results(reference: dict[str, Any], recomputed: dict[str, Any],
                    tolerance: float = 1e-9) -> dict[str, Any]:
    differences = []
    for key in sorted(set(reference) | set(recomputed)):
        a, b = reference.get(key), recomputed.get(key)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if abs(a - b) > tolerance:
                differences.append({"field": key, "original": a, "recomputed": b})
        elif a != b:
            differences.append({"field": key, "original": a, "recomputed": b})
    return {"consistent": not differences, "differences": differences}


def to_json(model: ModelDefinition) -> str:
    return json.dumps(ModelService._executable_payload(model), sort_keys=True, ensure_ascii=False)
