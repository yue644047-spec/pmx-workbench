# -*- coding: utf-8 -*-
"""数据库迁移的验收（P2 数据与运维）。

判据三条，缺一条迁移就不能信：

1. `alembic upgrade head` 建出来的表集合，必须和 `create_all` 建出来的一致——
   否则「DEV 能跑、生产升级丢掉一张表」这类事故迟早发生；
2. 迁移脚本与模型**没有未生成的差异**（`alembic check`）——防止有人改了模型忘了生成迁移；
3. `downgrade base` 能干净回退，不留残表。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect

from pmx.db import create_all

ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = ROOT / "alembic.ini"
MIGRATIONS = ROOT / "migrations"


def _config(url: str):
    from alembic.config import Config

    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(MIGRATIONS))
    config.set_main_option("prepend_sys_path", str(ROOT / "src"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def _tables(url: str) -> set[str]:
    engine = create_engine(url, future=True)
    try:
        return set(inspect(engine).get_table_names()) - {"alembic_version"}
    finally:
        engine.dispose()


def test_迁移与create_all产生的表一致(tmp_path, monkeypatch):
    from alembic import command

    migrated = f"sqlite+pysqlite:///{tmp_path / 'migrated.db'}"
    direct = f"sqlite+pysqlite:///{tmp_path / 'direct.db'}"
    monkeypatch.setenv("PMX_DB_URL", migrated)

    command.upgrade(_config(migrated), "head")
    create_all(create_engine(direct, future=True))

    migrated_tables = _tables(migrated)
    direct_tables = _tables(direct)
    assert migrated_tables, "迁移没有建出任何表"
    assert migrated_tables == direct_tables, (
        f"迁移多出：{migrated_tables - direct_tables}；迁移缺少：{direct_tables - migrated_tables}")


def test_模型改动都已经生成迁移(tmp_path, monkeypatch):
    from alembic import command

    url = f"sqlite+pysqlite:///{tmp_path / 'check.db'}"
    monkeypatch.setenv("PMX_DB_URL", url)
    config = _config(url)
    command.upgrade(config, "head")
    # 有未生成的差异时 alembic 会抛异常
    command.check(config)


def test_可以干净回退到空库(tmp_path, monkeypatch):
    from alembic import command

    url = f"sqlite+pysqlite:///{tmp_path / 'down.db'}"
    monkeypatch.setenv("PMX_DB_URL", url)
    config = _config(url)
    command.upgrade(config, "head")
    assert _tables(url)
    command.downgrade(config, "base")
    assert _tables(url) == set(), "回退后仍有残留表"
