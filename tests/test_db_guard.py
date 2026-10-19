# -*- coding: utf-8 -*-
"""存储层环境护栏的验收。

判据：`PMX_ENV=VAL/PROD` 时落到 SQLite 必须**启动即拒绝**，而不是静默降级——
RLS、分区、并发写入在 SQLite 上都不存在，等发现问题时数据已经在错的库上了。
"""

from __future__ import annotations

import pytest

from pmx.db import make_engine


def test_prod环境拒绝SQLite(monkeypatch, tmp_path):
    monkeypatch.setenv("PMX_ENV", "PROD")
    monkeypatch.setenv("PMX_DB_URL", f"sqlite+pysqlite:///{tmp_path / 'x.db'}")
    with pytest.raises(RuntimeError, match="不允许使用 SQLite"):
        make_engine()


def test_val环境拒绝SQLite(monkeypatch, tmp_path):
    monkeypatch.setenv("PMX_ENV", "VAL")
    monkeypatch.setenv("PMX_DB_URL", f"sqlite+pysqlite:///{tmp_path / 'y.db'}")
    with pytest.raises(RuntimeError, match="不允许使用 SQLite"):
        make_engine()


def test_dev环境仍可用SQLite(monkeypatch, tmp_path):
    monkeypatch.setenv("PMX_ENV", "DEV")
    monkeypatch.setenv("PMX_DB_URL", f"sqlite+pysqlite:///{tmp_path / 'z.db'}")
    engine = make_engine()
    assert engine.url.drivername.startswith("sqlite")
    engine.dispose()


def test_test环境仍可用SQLite(monkeypatch, tmp_path):
    monkeypatch.setenv("PMX_ENV", "TEST")
    monkeypatch.setenv("PMX_DB_URL", f"sqlite+pysqlite:///{tmp_path / 't.db'}")
    make_engine().dispose()
