# -*- coding: utf-8 -*-
"""单人模式的验收测试。

判据：**能一个人锁库，但记录里必须看得见"没有独立复核人"**。
不允许出现"单人签了却显示四眼通过"这种假合规状态。
"""

from __future__ import annotations

import pytest

from pmx.gov import solo


def test_默认关闭单人模式(monkeypatch):
    monkeypatch.delenv(solo.SOLO_ENV, raising=False)
    assert solo.solo_mode_enabled() is False


@pytest.mark.parametrize("value", ["1", "true", "YES", "on", " On "])
def test_多种写法都能开启(monkeypatch, value):
    monkeypatch.setenv(solo.SOLO_ENV, value)
    assert solo.solo_mode_enabled() is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", ""])
def test_否定写法不开启(monkeypatch, value):
    monkeypatch.setenv(solo.SOLO_ENV, value)
    assert solo.solo_mode_enabled() is False


def test_单人签署只含一个签署人():
    signatures = solo.solo_signatures("me")
    assert list(signatures.values()) == ["me"]
    assert len(signatures) == 1


def test_警告文案明确说四眼未满足():
    assert "四眼" in solo.SOLO_WARNING
    assert "没有独立复核人" in solo.SOLO_WARNING


def test_后缀归一化():
    assert solo.strip_solo({"数据管理员（单人模式）": "me"}) == {"数据管理员": "me"}
    assert solo.strip_solo({"数据管理员": "me"}) == {"数据管理员": "me"}
