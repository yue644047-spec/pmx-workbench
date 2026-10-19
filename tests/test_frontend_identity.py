# -*- coding: utf-8 -*-
"""前端身份的静态守卫（P0-5 收尾）。

为什么用静态检查而不是再写一条 e2e：自报身份头一旦被某个视图重新加回来，
浏览器里未必立刻看得出来（服务端仍会认令牌），但它把「谁在操作」这件事
重新变成了可伪造的。这条检查一秒就能跑，坏了立刻红。

判据只看**构造请求头的写法**（`"X-User-Id":`），不看注释里提到这个词。
"""

from __future__ import annotations

from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "apps" / "console" / "src"
SOURCES = sorted(SRC.glob("*.jsx")) + sorted(SRC.glob("*.js"))


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_视图里不再写自报身份头():
    offenders = [path.name for path in sorted(SRC.glob("*.jsx"))
                 if '"X-User-Id":' in _text(path) or "'X-User-Id':" in _text(path)]
    assert offenders == [], f"这些视图又写回了 X-User-Id：{offenders}"


def test_整个前端不再构造自报身份头():
    offenders = [path.name for path in SOURCES
                 if '"X-User-Id":' in _text(path) or "'X-User-Id':" in _text(path)]
    assert offenders == [], f"身份头被重新构造：{offenders}"


def test_没有写死的DEV_USER常量():
    offenders = [path.name for path in sorted(SRC.glob("*.jsx"))
                 if "DEV_USER" in _text(path)]
    assert offenders == [], f"这些视图还有 DEV_USER：{offenders}"
