# -*- coding: utf-8 -*-
"""AI 能力域：外部通用大模型 API 的唯一出入口。

**口径变更（用户决策，晚于 V2.1）**：文档原写「AI 模型一律本地自部署，不调用任何外部 AI API」，
现改为允许调用通用大模型 API（DeepSeek 等）——这是**唯一**被允许的外部依赖，其余全部自研。

放行这一条带来三个必须配套的约束，本模块就是这三个约束的落点：
  1. **数据出站分级**：受控数据与患者数据一律不得出站（拒绝并留审计）；
  2. **调用留痕**：每次调用记录模型标识、提示词哈希、响应哈希与用量——外部模型会漂移，
     没有这些记录就无法复现，也就过不了 QG4/QG5 的可追溯要求；
  3. **输出定位为初稿**：返回结果一律带「AI 初稿」标注，未经人工定稿不得进入审批
     （REP-02 已有该硬约束，这里保证标注从源头就带上）。

真实客户端由 `transport` 注入：本模块不绑定任何厂商 SDK，测试用假 transport 即可全覆盖。
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any, Callable

from sqlalchemy import JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from ..audit import AuditTrail
from ..db import Base
from ..errors import BusinessRule, PlatformError
from ..gov.models import utcnow

# 数据分级 → 是否允许出站到外部模型 API
EGRESS_ALLOWED = ("公开", "内部", "脱敏")
EGRESS_FORBIDDEN = ("受控", "患者数据")
DATA_CLASSES = EGRESS_ALLOWED + EGRESS_FORBIDDEN

Transport = Callable[[str, str], dict[str, Any]]


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


class AiCall(Base):
    """一次外部模型调用。**不存提示词与响应全文**，只存哈希与用量：
    既留下可追溯证据，又避免把数据再抄一份进库里。"""

    __tablename__ = "ai_call"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: _new_id("ai"))
    project_id: Mapped[str] = mapped_column(index=True)
    purpose: Mapped[str] = mapped_column(default="")
    data_class: Mapped[str] = mapped_column(index=True)
    model_id: Mapped[str] = mapped_column(index=True)
    model_version: Mapped[str] = mapped_column(default="")
    prompt_hash: Mapped[str] = mapped_column(index=True)
    response_hash: Mapped[str] = mapped_column(default="")
    tokens_in: Mapped[int] = mapped_column(default=0)
    tokens_out: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(default="ok", index=True)
    caller: Mapped[str] = mapped_column(default="")
    trace_id: Mapped[str] = mapped_column(default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class EgressDenied(PlatformError):
    code = "API.AUTH_DENIED"


class AiGateway:
    def __init__(self, session, transport: Transport | None = None) -> None:
        self.session = session
        self.transport = transport
        self.audit = AuditTrail(session)

    def call(self, *, project_id: str, purpose: str, prompt: str, data_class: str,
             model_id: str, caller: str, model_version: str = "", trace_id: str = "",
             **options: Any) -> dict[str, Any]:
        if data_class not in DATA_CLASSES:
            raise PlatformError(f"未知数据分级：{data_class}（限 {list(DATA_CLASSES)}）")
        # ① 出站分级：受控与患者数据一律不得出站
        if data_class in EGRESS_FORBIDDEN:
            self.audit.record_standalone(
                actor_id=caller, action="deny", object_type="ai_call",
                object_id=f"{project_id}/{purpose}", outcome="deny",
                reason=f"{data_class} 级数据禁止出站到外部模型 API", trace_id=trace_id)
            self.session.add(AiCall(project_id=project_id, purpose=purpose,
                                    data_class=data_class, model_id=model_id,
                                    model_version=model_version, prompt_hash=_hash(prompt),
                                    status="denied", caller=caller, trace_id=trace_id))
            self.session.flush()
            raise EgressDenied(f"{data_class} 级数据禁止出站到外部模型 API（{purpose}）")

        # ② 模型标识必填：没有它就无法追溯与复现
        if not model_id:
            self.audit.record_standalone(actor_id=caller, action="deny", object_type="ai_call",
                                         object_id=f"{project_id}/{purpose}", outcome="deny",
                                         reason="未声明模型标识，调用无法追溯", trace_id=trace_id)
            raise PlatformError("调用外部模型必须声明模型标识（否则无法追溯与复现）")
        if self.transport is None:
            raise BusinessRule("未配置外部模型客户端（transport），拒绝静默降级为本地模型")

        result = self.transport(prompt, model_id, **options) or {}
        text = str(result.get("text", ""))
        call = AiCall(project_id=project_id, purpose=purpose, data_class=data_class,
                      model_id=model_id, model_version=model_version or result.get("model", ""),
                      prompt_hash=_hash(prompt), response_hash=_hash(text),
                      tokens_in=int(result.get("tokens_in", 0)),
                      tokens_out=int(result.get("tokens_out", 0)),
                      caller=caller, trace_id=trace_id,
                      meta={k: v for k, v in result.items() if k not in ("text",)})
        self.session.add(call)
        self.session.flush()
        self.audit.record(actor_id=caller, action="create", object_type="ai_call",
                          object_id=call.id, trace_id=trace_id,
                          after={"model": model_id, "model_version": call.model_version,
                                 "purpose": purpose, "data_class": data_class,
                                 "prompt_hash": call.prompt_hash,
                                 "response_hash": call.response_hash,
                                 "tokens": call.tokens_in + call.tokens_out})
        self.session.flush()

        # ③ 输出一律定位为初稿：标注从源头带上，供人工定稿流程消费
        return {"text": text, "ai_drafted": True, "finalized": False,
                "model": model_id, "model_version": call.model_version,
                "call_id": call.id, "prompt_hash": call.prompt_hash,
                "response_hash": call.response_hash,
                "disclaimer": "AI 初稿，须经人工定稿与四眼复核后方可进入正式产物"}

    def history(self, *, project_id: str | None = None, prompt_hash: str | None = None) -> list[AiCall]:
        stmt = select(AiCall)
        if project_id:
            stmt = stmt.where(AiCall.project_id == project_id)
        if prompt_hash:
            stmt = stmt.where(AiCall.prompt_hash == prompt_hash)
        return list(self.session.execute(stmt.order_by(AiCall.created_at)).scalars())

    @staticmethod
    def egress_policy() -> dict[str, list[str]]:
        return {"allowed": list(EGRESS_ALLOWED), "forbidden": list(EGRESS_FORBIDDEN)}
