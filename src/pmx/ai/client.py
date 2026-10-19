# -*- coding: utf-8 -*-
"""外部通用大模型客户端（DeepSeek 等）——AI 网关的默认 transport。

三条纪律：
  1. **密钥只从环境变量读**（`PMX_AI_API_KEY`），不写配置文件、不入库、不进日志；
  2. 没配密钥时**明确拒绝**，不静默降级到本地假模型（那会让复核人以为看的是真结果）；
  3. 返回结构就是网关要的形状（text + 用量 + 模型标识），模型版本以服务端返回为准。

环境变量：`PMX_AI_API_KEY`（必填）、`PMX_AI_BASE_URL`（默认 https://api.deepseek.com）、
`PMX_AI_MODEL`（默认 deepseek-chat）、`PMX_AI_TIMEOUT`（默认 60 秒）。
"""

from __future__ import annotations

import os
from typing import Any, Callable

from ..errors import BusinessRule

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"


class DeepSeekClient:
    """OpenAI 兼容的 chat/completions 客户端。"""

    def __init__(self, *, api_key: str | None = None, base_url: str | None = None,
                 model: str | None = None, timeout: float | None = None,
                 http_post: Callable[..., Any] | None = None) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("PMX_AI_API_KEY", "")
        self.base_url = (base_url or os.getenv("PMX_AI_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.model = model or os.getenv("PMX_AI_MODEL") or DEFAULT_MODEL
        self.timeout = float(timeout or os.getenv("PMX_AI_TIMEOUT") or 60)
        self._http_post = http_post          # 测试注入；生产用 httpx

    # ---------------- 供网关调用 ----------------

    def __call__(self, prompt: str, model_id: str, **options: Any) -> dict[str, Any]:
        if not self.api_key:
            raise BusinessRule(
                "未配置通用大模型密钥（环境变量 PMX_AI_API_KEY），拒绝调用；"
                "平台不会静默降级到本地假模型")
        payload = {
            "model": model_id or self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": float(options.get("temperature", 0.0)),
            "stream": False,
        }
        if options.get("max_tokens"):
            payload["max_tokens"] = int(options["max_tokens"])
        response = self._post("/chat/completions", payload)
        try:
            choice = response["choices"][0]["message"]["content"]
            usage = response.get("usage", {})
        except (KeyError, IndexError, TypeError) as exc:
            raise BusinessRule(f"模型返回结构异常，无法解析：{str(response)[:200]}") from exc
        return {"text": choice, "tokens_in": int(usage.get("prompt_tokens", 0)),
                "tokens_out": int(usage.get("completion_tokens", 0)),
                "model": response.get("model", payload["model"])}

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers = {"Authorization": f"Bearer {self.api_key}",
                   "Content-Type": "application/json"}
        if self._http_post is not None:            # 测试通道
            return self._http_post(url, headers, payload, self.timeout)
        import httpx

        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                return resp.json()
        except Exception as exc:                   # 网络/鉴权失败都明确报错
            # 注意：错误信息里**不带** headers，避免密钥泄进日志
            raise BusinessRule(f"调用通用大模型失败：{type(exc).__name__}: {exc}") from exc

    def describe(self) -> dict[str, Any]:
        """给运维看的一行（**不含密钥**）。"""
        return {"base_url": self.base_url, "model": self.model, "timeout": self.timeout,
                "key_configured": bool(self.api_key)}


def gateway_from_env(session):
    """按环境变量组装网关：没配密钥时 transport 为空，调用会显式失败。"""
    from .gateway import AiGateway

    client = DeepSeekClient()
    return AiGateway(session, transport=client if client.api_key else None)
