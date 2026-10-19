# -*- coding: utf-8 -*-
"""EXT-07 领域实体抽取（NER）：模型通道接 AI 网关 + 类型级放行门。

口径（用户决策，晚于 V2.1）：NER 可以走**通用大模型 API**（唯一被允许的外部依赖），
但必须过 AI 网关的两道闸：① 数据出站分级（受控/患者数据一律不出站）；
② 每次调用留痕（模型标识+版本、提示词哈希、响应哈希）。

对齐 V2.1 验收标准：
  ① F1 基线达标（基线值 [待填写]，纳入 QG4 验证）——**未标定就不许判定达标**；
  ② 未达标类型的实体不进入自动流程（进人工队列）；
  ③ 同一实体跨文献单位冲突 → 人工裁决队列；
  ④ 含患者隐私的文本不进训练集；结果须经 EXT-08 复核；模型版本与语料来源留痕。

出站被拒时**不静默失败**：退回规则通道并显式标记 `degraded`，让人看见「这次没用模型」。
"""

from __future__ import annotations

import re
from typing import Any

from ..ai.gateway import EGRESS_FORBIDDEN, AiGateway
from ..audit import AuditTrail
from ..errors import BusinessRule
from .scan import Baseline, extract_fields_from_text

ENTITY_TYPES = ("药物", "剂量", "浓度", "时间点", "给药途径", "受试者编号")

# 单位归一化：把识别到的单位换算到基准单位，便于发现跨文献冲突
UNIT_CANON: dict[str, tuple[str, float]] = {
    "mg": ("mg", 1.0), "g": ("mg", 1000.0), "μg": ("mg", 0.001), "ug": ("mg", 0.001),
    "ng": ("mg", 0.000001),
    "ng/ml": ("ng/mL", 1.0), "μg/ml": ("ng/mL", 1000.0), "ug/ml": ("ng/mL", 1000.0),
    "mg/l": ("ng/mL", 1000.0),
    "h": ("h", 1.0), "hr": ("h", 1.0), "min": ("h", 1 / 60), "day": ("h", 24.0),
}


def canonical_unit(unit: str) -> tuple[str, float]:
    return UNIT_CANON.get((unit or "").strip().lower(), (unit or "", 1.0))


class NerExtractor:
    """实体抽取：模型通道（通用大模型）+ 规则通道（本地），按数据分级自动选择。"""

    def __init__(self, session, gateway: AiGateway, *, model_id: str = "deepseek-chat",
                 baselines: dict[str, Baseline] | None = None) -> None:
        self.session = session
        self.gateway = gateway
        self.model_id = model_id
        self.baselines: dict[str, Baseline] = baselines or {t: Baseline() for t in ENTITY_TYPES}
        self.audit = AuditTrail(session)

    # ---------------- 基线（验收①②） ----------------

    def set_baseline(self, *, entity_type: str, f1: float, note: str, actor: str) -> Baseline:
        if entity_type not in ENTITY_TYPES:
            raise BusinessRule(f"未知实体类型：{entity_type}（限 {ENTITY_TYPES}）")
        if not 0 <= f1 <= 1:
            raise BusinessRule("F1 基线须在 [0, 1] 之间")
        baseline = Baseline(value=f1, note=note)
        self.baselines[entity_type] = baseline
        self.audit.record(actor_id=actor, action="update", object_type="ner_baseline",
                          object_id=entity_type, reason=note, after={"f1": f1})
        self.session.flush()
        return baseline

    def flow_policy(self, measured_f1: dict[str, float] | None = None) -> dict[str, dict[str, Any]]:
        """② 每个实体类型是否可走自动流程。**基线未标定 → 一律人工**。"""
        measured_f1 = measured_f1 or {}
        policy: dict[str, dict[str, Any]] = {}
        for entity_type in ENTITY_TYPES:
            baseline = self.baselines.get(entity_type, Baseline())
            measured = measured_f1.get(entity_type)
            if not baseline.calibrated:
                policy[entity_type] = {"flow": "manual", "reason": "F1 基线未标定，暂不进自动流程"}
            elif measured is None:
                policy[entity_type] = {"flow": "manual", "reason": "该类型尚无实测 F1，暂不进自动流程"}
            elif measured >= float(baseline.value):
                policy[entity_type] = {"flow": "auto", "measured": measured,
                                       "baseline": baseline.value}
            else:
                policy[entity_type] = {"flow": "manual", "measured": measured,
                                       "baseline": baseline.value,
                                       "reason": f"实测 F1 {measured} 低于基线 {baseline.value}"}
        return policy

    # ---------------- 抽取（验收③④） ----------------

    def extract(self, *, project_id: str, text: str, data_class: str, actor: str,
                corpus_source: str, document_ref: str = "",
                measured_f1: dict[str, float] | None = None,
                trace_id: str = "") -> dict[str, Any]:
        if corpus_source not in ("公开文献", "公开报告数据集", "平台导入文本"):
            raise BusinessRule(f"语料来源不合法：{corpus_source}（含患者隐私的文本不得入库/入训练集）")

        degraded, model_info = False, {}
        entities: list[dict[str, Any]] = []

        if data_class in EGRESS_FORBIDDEN:
            # ① 出站被拦：退回规则通道，并**显式标记降级**，不假装模型跑过
            degraded = True
            model_info = {"model": "local-rule-channel", "reason":
                          f"{data_class} 级文本不得出站到通用大模型，本次仅用本地规则通道"}
        else:
            out = self.gateway.call(project_id=project_id, purpose="NER 实体抽取",
                                    prompt=_ner_prompt(text), data_class=data_class,
                                    model_id=self.model_id, caller=actor, trace_id=trace_id)
            model_info = {"model": out["model"], "model_version": out["model_version"],
                          "call_id": out["call_id"], "response_hash": out["response_hash"]}
            entities = _parse_entities(out["text"], text)
        if not entities:
            entities = _rule_entities(text)

        policy = self.flow_policy(measured_f1)
        for entity in entities:
            decision = policy.get(entity["entity_type"], {"flow": "manual",
                                                          "reason": "未知类型"})
            entity["flow"] = decision["flow"]
            entity["flow_reason"] = decision.get("reason", "")
            base, factor = canonical_unit(entity.get("unit", ""))
            entity["canonical_unit"] = base
            try:
                entity["canonical_value"] = float(entity["value"]) * factor
            except (TypeError, ValueError):
                entity["canonical_value"] = None
            entity["conflict_group"] = f"{entity['entity_type']}:{entity.get('drug', '')}"

        conflicts = _unit_conflicts(entities)
        self.audit.record(actor_id=actor, action="create", object_type="ner_extraction",
                          object_id=document_ref or project_id, trace_id=trace_id,
                          after={"data_class": data_class, "corpus_source": corpus_source,
                                 "degraded": degraded, **model_info,
                                 "entities": len(entities),
                                 "auto": sum(1 for e in entities if e["flow"] == "auto"),
                                 "conflicts": len(conflicts)})
        self.session.flush()
        return {"entities": entities, "degraded": degraded, "model": model_info,
                "policy": policy, "conflicts": conflicts,
                "corpus_source": corpus_source, "data_class": data_class}

    def to_review_entities(self, result: dict[str, Any]) -> list[dict[str, Any]]:
        """转成 EXT-08 复核所需的字段形状：自动流程的实体可直接复核，
        人工流程的实体也一并进中间区（**没有复核就没有入库**，两者都走四眼）。"""
        return [{"name": f"{e['entity_type']}", "value": str(e["value"]),
                 "unit": e.get("unit", ""), "entity_type": e["entity_type"],
                 "confidence": float(e.get("confidence", 0.0)),
                 "anchor": e.get("anchor", ""),
                 "conflict_group": e.get("conflict_group", "")}
                for e in result["entities"]]


def _ner_prompt(text: str) -> str:
    types = "、".join(ENTITY_TYPES)
    return ("从下面的文本中抽取专业实体，输出 JSON 数组，每项含 "
            '{"entity_type": 类型, "value": 值, "unit": 单位, "anchor": 原文片段, '
            '"confidence": 0-1}。类型限：' + types + "。\n文本：\n" + text)


def _parse_entities(raw: str, source_text: str) -> list[dict[str, Any]]:
    import json

    match = re.search(r"\[.*\]", raw, re.S)
    if not match:
        return []
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    out = []
    for item in parsed if isinstance(parsed, list) else []:
        if not isinstance(item, dict) or "value" not in item:
            continue
        anchor = str(item.get("anchor", ""))
        span = source_text.find(anchor) if anchor else -1
        out.append({"entity_type": str(item.get("entity_type", "未知")),
                    "value": item["value"], "unit": str(item.get("unit", "")),
                    "confidence": float(item.get("confidence", 0.0)),
                    "anchor": f"text:{span}-{span + len(anchor)}" if span >= 0 else "text:?",
                    "drug": str(item.get("drug", ""))})
    return out


def _rule_entities(text: str) -> list[dict[str, Any]]:
    """规则通道兜底：复用 OCR 那套固定字段正则，锚点同样是行内字符区间。"""
    fields = extract_fields_from_text(text, default_confidence=0.5)
    return [{"entity_type": f["entity_type"], "value": f["value"], "unit": f["unit"],
             "confidence": f["confidence"], "anchor": f["anchor"], "drug": ""}
            for f in fields]


def _unit_conflicts(entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """冲突判据两条，都要人工裁决：

    1. **原始单位不一致**（如 mg 与 μg）：即便归一化后可换算，文献口径不同也要人定；
    2. 原始单位一致但**归一化后的取值相差超过 1%**：同一实体的数值对不上，属实质性冲突。
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for entity in entities:
        grouped.setdefault(entity["conflict_group"], []).append(entity)
    conflicts = []
    for group, items in grouped.items():
        source_units = sorted({(i.get("unit") or "").strip() for i in items if i.get("unit")})
        values = [i["canonical_value"] for i in items if i.get("canonical_value") is not None]
        kind, reason = "", ""
        if len(source_units) > 1:
            kind, reason = "unit_mismatch", "同一实体在不同文献中原始单位不一致"
        elif len(values) > 1 and max(values) != 0 and \
                abs(max(values) - min(values)) / max(abs(max(values)), abs(min(values))) > 0.01:
            kind, reason = "value_mismatch", "同一实体在不同文献中取值相差超过 1%"
        if kind:
            conflicts.append({"conflict_group": group, "kind": kind,
                              "source_units": source_units,
                              "canonical_values": values,
                              "action": f"人工裁决（{reason}）"})
    return conflicts
