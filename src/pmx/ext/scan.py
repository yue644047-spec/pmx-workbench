# -*- coding: utf-8 -*-
"""EXT-06 扫描件 OCR、EXT-07 领域实体抽取（NER）、EXT-08 抽取结果四眼复核。

**口径（用户决策，晚于 V2.1）**：
  * OCR **调用 PaddleOCR 开源库**（Apache-2.0）。文档原写「不调用任何外部 OCR/AI API」，
    现按新决策改为使用 PaddleOCR；它是**本地推理**，影像与识别文本都不出站，对合规更有利。
  * NER 可走通用大模型（唯一被允许的**外部**依赖），但受 AI 网关的数据出站分级约束：
    含患者标识的文本一律不出站。
  * 识别器仍是可注入接口：生产用 `PaddleOcrRecognizer`，测试用假识别器，
    两边的合规约束（只落中间区、须四眼复核）完全一致。

对齐 V2.1 验收标准：
  EXT-06 ① 抽取结果仅落待复核中间区，未复核前不写入任何数据层 ② 准确率基线达标（基线值 [待填写]）
         ③ 置信度低于阈值的整单转人工；同一文档重复提交复用已有结果
         ④ 全过程不调用任何外部 OCR/AI API，抽取过程与模型版本留痕
  EXT-07 ① F1 基线达标（[待填写]）② 未达标类型的实体不进入自动流程 ③ 跨文献单位冲突进人工裁决队列
         ④ 含患者隐私的文本不进训练集；结果须经 EXT-08 复核；模型版本与语料来源留痕
  EXT-08 ① 未复核项不得进 L1，仅已复核项可写入 ② 复核人与发起人相同则拒绝
         ③ 复核积压超阈值触发告警 ④ 复核人身份与时间进审计追踪
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable

from sqlalchemy import JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..dat.service import DatasetService
from ..db import Base
from ..errors import BusinessRule, RoleConflict
from ..gov.models import utcnow
from ..storage import ObjectStore, sha256_file

STATUS_PENDING, STATUS_MANUAL, STATUS_FINAL = "待复核", "转人工", "已定稿"
FIELD_PENDING, FIELD_CONFIRMED, FIELD_CORRECTED, FIELD_REJECTED = (
    "待复核", "已确认", "已修正", "已驳回")

# 识别器契约：吃文件字节，吐带置信度的字段候选。生产接自研内核。
Recognizer = Callable[[bytes, str], list[dict[str, Any]]]

# 准确率/F1 基线在文档里是 [待填写]：没有基线就不许声称达标，也不许自动放行。
DEFAULT_CONFIDENCE_THRESHOLD = 0.60
BACKLOG_THRESHOLD = 20
BASELINE_UNSET = "[待填写]"


def _new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


@dataclass
class Baseline:
    """验证基线。**未标定时不许声称达标**——文档里这两处都是 [待填写]。"""

    value: float | None = None
    note: str = BASELINE_UNSET

    @property
    def calibrated(self) -> bool:
        return self.value is not None

    def assert_met(self, measured: float, *, what: str) -> dict[str, Any]:
        if not self.calibrated:
            raise BusinessRule(
                f"{what} 的基线尚未标定（{BASELINE_UNSET}）：须先由 QA 按 QG4 标定后才能判定是否达标")
        return {"what": what, "measured": measured, "baseline": self.value,
                "met": measured >= float(self.value)}


class ExtractionJob(Base):
    __tablename__ = "ext_job"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("xtr"))
    project_id: Mapped[str] = mapped_column(index=True)
    document_type: Mapped[str] = mapped_column(default="")
    source_object_key: Mapped[str] = mapped_column(default="")
    sha256: Mapped[str] = mapped_column(index=True)
    status: Mapped[str] = mapped_column(default=STATUS_PENDING, index=True)
    recognizer_version: Mapped[str] = mapped_column(default="")
    confidence_threshold: Mapped[float] = mapped_column(default=DEFAULT_CONFIDENCE_THRESHOLD)
    min_confidence: Mapped[float] = mapped_column(default=1.0)
    reused_from: Mapped[str] = mapped_column(default="")     # 重复提交时复用
    initiator: Mapped[str] = mapped_column(default="")       # 抽取任务发起人
    data_class: Mapped[str] = mapped_column(default="受控")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ExtractionField(Base):
    __tablename__ = "ext_field"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[str] = mapped_column(index=True)
    name: Mapped[str] = mapped_column(index=True)
    value: Mapped[str] = mapped_column(default="")
    confidence: Mapped[float] = mapped_column(default=0.0)
    anchor: Mapped[str] = mapped_column(default="")          # 原文/坐标锚点
    entity_type: Mapped[str] = mapped_column(default="")
    unit: Mapped[str] = mapped_column(default="")
    status: Mapped[str] = mapped_column(default=FIELD_PENDING, index=True)
    decided_value: Mapped[str] = mapped_column(default="")
    decided_by: Mapped[str] = mapped_column(default="")
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    conflict_group: Mapped[str] = mapped_column(default="")   # 跨文献单位冲突


class BacklogAlert(Base):
    __tablename__ = "ext_backlog_alert"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("alb"))
    project_id: Mapped[str] = mapped_column(index=True)
    pending_count: Mapped[int] = mapped_column(default=0)
    threshold: Mapped[int] = mapped_column(default=BACKLOG_THRESHOLD)
    message: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ExtractionService:
    def __init__(self, session, store: ObjectStore, recognizer: Recognizer | None = None,
                 recognizer_version: str = "selfbuilt-ocr-0.1") -> None:
        self.session = session
        self.store = store
        self.recognizer = recognizer
        self.recognizer_version = recognizer_version
        self.audit = AuditTrail(session)

    # ---------------- EXT-06 提交与抽取 ----------------

    def submit_document(self, *, project_id: str, path: str, actor: str,
                        document_type: str = "", data_class: str = "受控",
                        threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
                        trace_id: str = "") -> ExtractionJob:
        digest = sha256_file(path)
        existing = self.session.execute(
            select(ExtractionJob).where(ExtractionJob.sha256 == digest).order_by(
                ExtractionJob.created_at.desc())).scalars().first()
        if existing is not None:
            # ③ 同一文档重复提交：复用已有结果，不重复识别
            self.audit.record(actor_id=actor, action="read", object_type="extraction_job",
                              object_id=existing.id, trace_id=trace_id,
                              reason="同一文档已抽取过，复用已有结果")
            return existing
        if self.recognizer is None:
            raise BusinessRule("未配置识别器（自研 OCR 内核），拒绝静默改用外部服务")

        with open(path, "rb") as fh:
            blob = fh.read()
        # ① 原件落 L0（原样留存、对象锁保护）
        ref = self.store.put(f"l0/{project_id}/scan/{digest[:12]}-{path.split(chr(92))[-1]}",
                             blob, content_type="application/octet-stream", lock=True)

        candidates = self.recognizer(blob, document_type) or []
        job = ExtractionJob(project_id=project_id, document_type=document_type,
                            source_object_key=ref.key, sha256=digest, initiator=actor,
                            recognizer_version=self.recognizer_version,
                            confidence_threshold=threshold, data_class=data_class)
        min_conf = min([float(c.get("confidence", 0.0)) for c in candidates] or [0.0])
        job.min_confidence = min_conf
        # ③ 置信度低于阈值 → 整单转人工
        job.status = STATUS_MANUAL if (not candidates or min_conf < threshold) else STATUS_PENDING
        self.session.add(job)
        self.session.flush()
        for order, cand in enumerate(candidates):
            self.session.add(ExtractionField(
                job_id=job.id, name=cand.get("name", f"field{order}"),
                value=str(cand.get("value", "")), confidence=float(cand.get("confidence", 0.0)),
                anchor=cand.get("anchor", ""), entity_type=cand.get("entity_type", ""),
                unit=cand.get("unit", ""), conflict_group=cand.get("conflict_group", "")))
        self.session.flush()
        # ④ 抽取过程与模型版本留痕；结果只落中间区，不进任何数据层
        self.audit.record(actor_id=actor, action="create", object_type="extraction_job",
                          object_id=job.id, trace_id=trace_id,
                          after={"document": digest, "object": f"{ref.key}@v{ref.version}",
                                 "recognizer": self.recognizer_version,
                                 "fields": len(candidates), "min_confidence": min_conf,
                                 "status": job.status, "data_class": data_class})
        self.session.flush()
        return job

    def open_job_from_entities(self, *, project_id: str, actor: str, document_type: str,
                              source_object_key: str, sha256: str, entities: list[dict],
                              recognizer_version: str, data_class: str = "受控",
                              trace_id: str = "") -> ExtractionJob:
        """把 NER（或任一抽取通道）的实体开成待复核单：**与 OCR 走同一套四眼复核**，
        不因为「是模型给的」就免检。"""
        job = ExtractionJob(project_id=project_id, document_type=document_type,
                            source_object_key=source_object_key, sha256=sha256,
                            initiator=actor, recognizer_version=recognizer_version,
                            data_class=data_class, status=STATUS_PENDING,
                            min_confidence=min([float(e.get("confidence", 0.0))
                                                for e in entities] or [0.0]))
        self.session.add(job)
        self.session.flush()
        for order, entity in enumerate(entities):
            self.session.add(ExtractionField(
                job_id=job.id, name=entity.get("name", f"field{order}"),
                value=str(entity.get("value", "")),
                confidence=float(entity.get("confidence", 0.0)),
                anchor=entity.get("anchor", ""), entity_type=entity.get("entity_type", ""),
                unit=entity.get("unit", ""), conflict_group=entity.get("conflict_group", "")))
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="extraction_job",
                          object_id=job.id, trace_id=trace_id,
                          after={"document_type": document_type, "source": "ner",
                                 "recognizer": recognizer_version,
                                 "fields": len(entities), "data_class": data_class})
        self.session.flush()
        return job

    # ---------------- EXT-07 实体与冲突 ----------------

    def conflict_queue(self, *, project_id: str | None = None) -> list[dict[str, Any]]:
        """③ 跨文献单位冲突 → 人工裁决队列。"""
        stmt = select(ExtractionField).where(ExtractionField.conflict_group != "")
        rows = [f for f in self.session.execute(stmt).scalars()]
        grouped: dict[str, list[ExtractionField]] = {}
        for row in rows:
            grouped.setdefault(row.conflict_group, []).append(row)
        out = []
        for group, items in grouped.items():
            units = {i.unit for i in items if i.unit}
            if len(units) > 1:
                out.append({"conflict_group": group, "units": sorted(units),
                            "candidates": [{"job": i.job_id, "name": i.name,
                                            "value": i.value, "unit": i.unit}
                                           for i in items],
                            "action": "人工裁决（同一实体在不同文献中单位不一致）"})
        return out

    def training_corpus_guard(self) -> dict[str, Any]:
        """④ 含患者隐私的文本不得进入训练集：本服务产出的数据一律标记为受控/患者数据，
        训练语料只能取公开文献集（由 AI 域管理）。"""
        return {"policy": "含患者隐私的文本不得进入训练集",
                "extraction_outputs_are_training_eligible": False,
                "allowed_corpus": ["公开文献", "公开报告数据集"],
                "note": "抽取结果的数据分级见 ExtractionJob.data_class；受控与患者数据仅可用于平台内分析"}

    # ---------------- EXT-08 四眼复核 ----------------

    def pending_fields(self, *, project_id: str | None = None) -> list[ExtractionField]:
        """① 低置信度优先排序（工作量排序）。"""
        stmt = select(ExtractionField).where(ExtractionField.status == FIELD_PENDING)
        rows = list(self.session.execute(stmt).scalars())
        return sorted(rows, key=lambda f: f.confidence)

    def decide(self, *, field_id: int, actor: str, decision: str, value: str = "",
               trace_id: str = "") -> ExtractionField:
        field = self.session.get(ExtractionField, field_id)
        if field is None:
            raise BusinessRule(f"抽取字段不存在：{field_id}")
        job = self.session.get(ExtractionJob, field.job_id)
        # ② 复核人与发起人不得同一人
        if job is not None and actor == job.initiator:
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="ext_field",
                                         object_id=str(field_id), outcome="deny",
                                         reason="复核人与抽取任务发起人为同一人", trace_id=trace_id)
            raise RoleConflict("复核人不得与抽取任务发起人为同一人（四眼原则）")
        if decision not in ("确认", "修正", "驳回"):
            raise BusinessRule(f"未知复核动作：{decision}")
        field.status = {"确认": FIELD_CONFIRMED, "修正": FIELD_CORRECTED,
                        "驳回": FIELD_REJECTED}[decision]
        field.decided_value = value if decision == "修正" else field.value
        field.decided_by, field.decided_at = actor, utcnow()
        self.session.flush()
        self.audit.record(actor_id=actor, action="sign", object_type="ext_field",
                          object_id=str(field_id), trace_id=trace_id,
                          reason=f"复核{decision}", after={"value": field.decided_value})
        self.session.flush()
        return field

    def finalize(self, *, job_id: str, reviewer: str, dataset_code: str, actor: str,
                 trace_id: str = "") -> dict[str, Any]:
        """① 仅已复核项可写入 L1；② 复核人不得是发起人；④ 复核人与时间进审计。"""
        job = self.session.get(ExtractionJob, job_id)
        if job is None:
            raise BusinessRule(f"抽取任务不存在：{job_id}")
        if reviewer == job.initiator:
            self.audit.record_standalone(actor_id=reviewer, action="deny",
                                         object_type="extraction_job", object_id=job_id,
                                         outcome="deny", reason="复核人与发起人为同一人",
                                         trace_id=trace_id)
            raise RoleConflict("复核人不得与抽取任务发起人为同一人")
        fields = self.fields_of(job_id)
        pending = [f for f in fields if f.status == FIELD_PENDING]
        if pending:
            self.audit.record_standalone(actor_id=reviewer, action="deny",
                                         object_type="extraction_job", object_id=job_id,
                                         outcome="deny",
                                         reason=f"仍有 {len(pending)} 个未复核项，不得写入 L1",
                                         trace_id=trace_id)
            raise BusinessRule(f"仍有 {len(pending)} 个字段未复核，不得写入标准层")
        accepted = {f.name: f.decided_value for f in fields if f.status != FIELD_REJECTED}
        if not accepted:
            raise BusinessRule("全部字段被驳回，无可写入内容")
        # 写入 L1：派生自原件所在的 L0 对象，登记映射版本
        dataset = DatasetService(self.session, self.store).register(
            dataset_code=dataset_code, project_id=job.project_id, layer="L1", actor=actor,
            domain="SDTM", derived_from=f"{dataset_code.split('_')[0]}@1"
            if False else self._upstream_of(job), mapping_version=f"ocr/{self.recognizer_version}",
            trace_id=trace_id)
        job.status = STATUS_FINAL
        self.session.flush()
        self.audit.record(actor_id=reviewer, action="approve", object_type="extraction_job",
                          object_id=job.id, trace_id=trace_id,
                          reason="抽取结果复核通过并写入标准层",
                          after={"dataset": dataset.ref, "fields": len(accepted),
                                 "rejected": len(fields) - len(accepted),
                                 "reviewer": reviewer})
        self.session.flush()
        return {"job": job.id, "dataset": dataset.ref, "written_fields": accepted,
                "reviewer": reviewer, "reviewed_at": utcnow().isoformat()}

    def _upstream_of(self, job: ExtractionJob) -> str:
        """上游：该原件登记过的 L0 数据集（若还没登记，就按扫描件专用命名登记一个）。"""
        dataset = DatasetService(self.session, self.store)
        code = f"SCAN-{job.sha256[:12]}"
        if not dataset.versions(code):
            dataset.register(dataset_code=code, project_id=job.project_id, layer="L0",
                             actor=job.initiator, domain="RAW",
                             source_object_key=job.source_object_key)
        return f"{code}@1"

    # ---------------- 积压告警（EXT-08 ③） ----------------

    def backlog_alert(self, *, project_id: str, threshold: int = BACKLOG_THRESHOLD,
                      actor: str = "system") -> BacklogAlert | None:
        count = len(self.pending_fields(project_id=project_id))
        if count <= threshold:
            return None
        alert = BacklogAlert(project_id=project_id, pending_count=count, threshold=threshold,
                             message=f"待复核抽取项 {count} 条，超过阈值 {threshold}，请安排复核人力")
        self.session.add(alert)
        self.audit.record(actor_id=actor, action="notify", object_type="ext_backlog_alert",
                          object_id=alert.id, reason=alert.message)
        self.session.flush()
        return alert

    # ---------------- 查询 ----------------

    def fields_of(self, job_id: str) -> list[ExtractionField]:
        return list(self.session.execute(
            select(ExtractionField).where(ExtractionField.job_id == job_id)).scalars())

    def get_job(self, job_id: str) -> ExtractionJob:
        job = self.session.get(ExtractionJob, job_id)
        if job is None:
            raise BusinessRule(f"抽取任务不存在：{job_id}")
        return job


# ---------------- OCR 识别器：PaddleOCR 适配器 ----------------

FIELD_PATTERNS: list[tuple[str, str, str]] = [
    ("DOSE", r"(?:剂量|dose|Dose)\s*[:：]?\s*([0-9.]+)\s*(mg|g|μg|ug|mL|mg/kg)?", "剂量"),
    ("CONC", r"(?:浓度|conc(?:entration)?)\s*[:：]?\s*([0-9.]+)\s*(ng/mL|μg/mL|ug/mL|mg/L)?", "浓度"),
    ("TIME", r"(?:时间|time|Time)\s*[:：]?\s*([0-9.]+)\s*(h|hr|min|day)?", "时间点"),
    ("SUBJID", r"(?:受试者|subject|Subject)\s*(?:编号|ID)?\s*[:：]?\s*([A-Za-z0-9_-]{1,16})", "受试者编号"),
]


def extract_fields_from_text(text: str, scores: dict[str, float] | None = None,
                             default_confidence: float = 0.9) -> list[dict[str, Any]]:
    """规则通道：从 OCR 文本里抽固定字段（EXT-06 说的「双通道」里的规则引擎那一半）。

    统一按「带出处锚点 + 置信度」输出，供 EXT-08 逐项复核。
    """
    import re

    scores = scores or {}
    fields: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for name, pattern, entity_type in FIELD_PATTERNS:
            for match in re.finditer(pattern, line):
                value = match.group(1)
                unit = (match.group(2) or "") if match.lastindex and match.lastindex >= 2 else ""
                fields.append({
                    "name": name,
                    "value": value,
                    "unit": unit,
                    "entity_type": entity_type,
                    "confidence": float(scores.get(line.strip(), default_confidence)),
                    "anchor": f"line:{line_no}:{match.start()}-{match.end()}",
                })
    return fields


class PaddleOcrRecognizer:
    """PaddleOCR 适配器。

    设计取舍：PaddleOCR 只在首次真正调用时加载（模型大、启动慢），
    未安装依赖时**显式报错**，不悄悄退回假识别器——那会让复核人以为看的是真结果。
    """

    def __init__(self, *, lang: str = "ch", device: str = "cpu",
                 enable_mkldnn: bool = False) -> None:
        self.lang = lang
        self.device = device
        # oneDNN 加速开关：本机实测 paddlepaddle 3.x 走 oneDNN 时会撞 PIR 属性转换
        # （ConvertPirAttribute2RuntimeAttribute not support ... onednn_instruction.cc），
        # 关掉即可正常推理（CPU 上略慢，结果一致）。所以默认关闭，可显式打开。
        self.enable_mkldnn = enable_mkldnn
        self._engine = None

    @property
    def version(self) -> str:
        try:
            import paddleocr

            return f"paddleocr-{getattr(paddleocr, '__version__', 'unknown')}"
        except ImportError:                       # pragma: no cover - 依赖缺失路径
            return "paddleocr-未安装"

    def _load(self):
        if self._engine is None:
            try:
                from paddleocr import PaddleOCR
            except ImportError as exc:            # pragma: no cover - 依赖缺失路径
                raise BusinessRule(
                    "未安装 PaddleOCR（pip install -e .[ocr]），拒绝用假识别器替代正式识别"
                ) from exc
            # 3.x 的构造参数与 2.x 不同，这里按 3.x 调；版本不匹配时抛错而不是静默降级
            try:
                self._engine = PaddleOCR(lang=self.lang, device=self.device,
                                         enable_mkldnn=self.enable_mkldnn,
                                         use_doc_orientation_classify=False,
                                         use_doc_unwarping=False,
                                         use_textline_orientation=False)
            except Exception as exc:
                # 后端缺失（paddlepaddle 未装）或模型不可用时，paddlex 抛的是 RuntimeError。
                # 翻译成能指导下一步的错误：不静默降级、也不留一个看不懂的栈给复核人。
                raise BusinessRule(
                    "PaddleOCR 引擎不可用：" + str(exc).splitlines()[0] +
                    "（安装推理后端：pip install -e .[ocr]）"
                ) from exc
        return self._engine

    def __call__(self, blob: bytes, document_type: str = "") -> list[dict[str, Any]]:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "scan.png"
            target.write_bytes(blob)
            raw = self._load().predict(str(target))
        lines: list[str] = []
        scores: dict[str, float] = {}
        for page in raw or []:
            data = getattr(page, "json", None) or page
            if isinstance(data, dict):
                body = data.get("res", data)
                texts = body.get("rec_texts") or []
                confidences = body.get("rec_scores") or []
            else:                                  # pragma: no cover - 2.x 结构
                texts, confidences = [], []
            for text, score in zip(texts, confidences):
                lines.append(str(text))
                scores[str(text).strip()] = float(score)
        return extract_fields_from_text("\n".join(lines), scores)


def recognizer_from_env() -> PaddleOcrRecognizer:
    return PaddleOcrRecognizer()
