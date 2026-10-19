# -*- coding: utf-8 -*-
"""PostgreSQL 上的门禁：迁移可升级、RLS 与审计只追加成立。

为什么必须有这组测试：SQLite 上永远验不出 RLS、分区与并发行为。
没有真实 PG 时整组跳过（本机开发者不该被环境卡住），
CI 里设 `PMX_TEST_PG_URL` 就会真跑，跳没跳过一眼看得出来。
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect

from pmx.db import create_all

ROOT = Path(__file__).resolve().parents[1]
PG_URL = os.getenv("PMX_TEST_PG_URL", "")
pytestmark = pytest.mark.skipif(
    not PG_URL, reason="未设置 PMX_TEST_PG_URL（本机无 PostgreSQL 时按设计跳过）")


def _make_database() -> tuple[str, str]:
    """建一个临时库，返回 (库 URL, 库名)。"""
    import psycopg
    from sqlalchemy.engine import make_url

    name = f"pmx_test_{uuid.uuid4().hex[:8]}"
    dsn = make_url(PG_URL).set(database="postgres").render_as_string(hide_password=False)
    dsn = dsn.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    url = make_url(PG_URL).set(database=name).render_as_string(hide_password=False)
    return url, name


def _drop_database(name: str) -> None:
    import psycopg
    from sqlalchemy.engine import make_url

    dsn = make_url(PG_URL).set(database="postgres").render_as_string(hide_password=False)
    dsn = dsn.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_迁移在PostgreSQL上建出的表与create_all一致(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config

    migrated_url, migrated_name = _make_database()
    direct_url, direct_name = _make_database()
    try:
        monkeypatch.setenv("PMX_DB_URL", migrated_url)
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "migrations"))
        command.upgrade(config, "head")

        direct = create_engine(direct_url, future=True)
        create_all(direct)
        direct.dispose()

        def tables(url: str) -> set[str]:
            engine = create_engine(url, future=True)
            try:
                return set(inspect(engine).get_table_names()) - {"alembic_version"}
            finally:
                engine.dispose()

        assert tables(migrated_url) == tables(direct_url)
    finally:
        _drop_database(migrated_name)
        _drop_database(direct_name)


def test_应用能在PostgreSQL上完成一次写入与读回(monkeypatch):
    from fastapi.testclient import TestClient

    from pmx.api.app import create_app
    from pmx.db import make_engine, session_scope, use_engine
    from pmx.bootstrap import seed

    url, name = _make_database()
    try:
        monkeypatch.setenv("PMX_DB_URL", url)
        engine = make_engine(url)
        create_all(engine)
        use_engine(engine)
        with session_scope(engine) as session:
            seed(session)
        with TestClient(create_app()) as client:
            created = client.post("/api/v1/prj/projects", headers={"X-User-Id": "admin"},
                                  json={"code": "P-PG-1", "name": "PG 冒烟", "indication": "x",
                                        "region": "NMPA", "data_class": "受控",
                                        "owner_id": "u-o", "compliance_owner_id": "u-q"})
            assert created.status_code in (200, 201), created.text
            project_id = created.json()["data"]["project_id"]
            listed = client.get("/api/v1/prj/projects", headers={"X-User-Id": "admin"})
            assert listed.status_code == 200
            assert any(item["project_id"] == project_id for item in listed.json()["data"])
        engine.dispose()
    finally:
        _drop_database(name)


def test_RLS与审计只追加在真机成立():
    from pmx.dbverify import verify

    result = verify(PG_URL)
    assert result["checks"] == 5
    assert "001_schema.sql" in result["applied"]
