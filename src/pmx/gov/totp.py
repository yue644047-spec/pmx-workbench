# -*- coding: utf-8 -*-
"""TOTP（RFC 6238）二次认证：标准库实现，不引入第三方依赖。

为什么需要它：Part 11 11.200 要求电子签名由**两个不同组件**构成，
并且非连续访问时要重新认证。口令属于「知道的东西」，只靠口令签字不满足；
动态码（手机/硬件令牌）提供第二个组件，并在签署动作发生时当场校验。

安全细节：
  * 密钥至少 160 bit，Base32 展示；
  * 校验窗口 ±1 步（±30 秒）容忍时钟偏差；
  * 记录最后一次通过的步号，**同一动态码不能重放**；
  * 密钥不写审计、不写日志。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

STEP_SECONDS = 30
DIGITS = 6
WINDOW = 1


def generate_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _key(secret: str) -> bytes:
    text = (secret or "").strip().upper()
    padding = "=" * (-len(text) % 8)
    return base64.b32decode(text + padding)


def step_at(at: float | None = None) -> int:
    return int((time.time() if at is None else at) // STEP_SECONDS)


def code(secret: str, *, at: float | None = None) -> str:
    counter = step_at(at)
    digest = hmac.new(_key(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % (10 ** DIGITS):0{DIGITS}d}"


def verify(secret: str, value: str, *, at: float | None = None,
           last_step: int = 0) -> tuple[bool, int]:
    """返回 (是否通过, 通过的步号)。步号不大于 last_step 的动态码视为重放。"""
    current = step_at(at)
    text = str(value or "").strip()
    if len(text) != DIGITS or not text.isdigit():
        return False, 0
    for delta in range(-WINDOW, WINDOW + 1):
        counter = current + delta
        if counter <= int(last_step or 0):
            continue
        expected = code(secret, at=counter * STEP_SECONDS)
        if hmac.compare_digest(expected, text):
            return True, counter
    return False, 0


def provisioning_uri(secret: str, account: str, issuer: str = "PMX Workbench") -> str:
    label = quote(f"{issuer}:{account}", safe="")
    return (f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer, safe='')}"
            f"&digits={DIGITS}&period={STEP_SECONDS}")
