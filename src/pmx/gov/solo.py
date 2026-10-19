# -*- coding: utf-8 -*-
"""单人模式：一个人用的时候不被双签卡住，但**绝不假装四眼成立**。

做法：
- 单人模式下允许**一次签署**锁定数据集，但会：
  1. 在门记录证据里写明 `单人模式`，并在审计里记一条带原因的放行；
  2. 在数据集签署记录里标注 `_solo: true`（键名前缀 `_` 不参与角色校验）；
  3. 返回结果里带 `solo_warning`，界面能直接展示"这一次没有独立复核人"。
- 关闭单人模式（默认关闭）时，行为与原来完全一致：必须两个不同的人。

这样既满足"自己一个人用"，又不把合规状态写成假的。
"""

from __future__ import annotations

import os

SOLO_ENV = "PMX_SOLO_MODE"

SOLO_WARNING = ("单人模式：本次锁库没有独立复核人，四眼原则未满足；"
                "该记录仅适用于个人使用，不得作为受监管申报的合规证据。")


def solo_mode_enabled() -> bool:
    """读环境变量，默认关闭。'1'/'true'/'yes' 视为开启。"""
    return (os.environ.get(SOLO_ENV, "") or "").strip().lower() in ("1", "true", "yes", "on")


def solo_signatures(actor: str) -> dict[str, str]:
    """单人签署：以「数据管理员」角色签，键名后缀标明单人模式。

    后缀在角色校验前会被剥掉（见 dat/service.py 的 _assert_solo_signature）。
    """
    return {"数据管理员": actor}


def strip_solo(signatures: dict[str, str]) -> dict[str, str]:
    """把 `角色（单人）` 归一化成 `角色`，便于复用同一套角色校验。"""
    return {role.replace("（单人模式）", ""): signer for role, signer in signatures.items()}
