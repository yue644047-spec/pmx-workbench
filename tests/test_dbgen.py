# -*- coding: utf-8 -*-
"""PLT-01 数据库落地物的静态验收测试。

本机没有 PostgreSQL，所以这里做**静态校验**：覆盖完整性、语句形态、安全策略是否存在。
真机执行与备份恢复演练须在机构侧完成（脚本里已声明）。
"""

from __future__ import annotations

import re

import pytest

from pmx.db import Base, create_all, make_engine
from pmx.dbgen import (AUDIT_TABLES, DOMAIN_PREFIXES, PARTITIONED, generate)


@pytest.fixture(scope="module")
def sql(tmp_path_factory) -> dict[str, str]:
    out = tmp_path_factory.mktemp("dbout")
    files = generate(out)
    return {name: path.read_text(encoding="utf-8") for name, path in files.items()}


@pytest.fixture(scope="module")
def tables() -> set[str]:
    create_all(make_engine("sqlite+pysqlite:///:memory:"))
    return {t.name for t in Base.metadata.sorted_tables}


def test_五份脚本齐备(sql):
    assert set(sql) == {"001_schema.sql", "002_rls.sql", "003_roles.sql",
                        "004_audit_guard.sql", "005_partitions.sql"}
    for name, content in sql.items():
        assert content.strip(), f"{name} 是空文件"


def test_每张表都有建表语句(sql, tables):
    """覆盖完整性：ORM 里每一张表都必须出现在 DDL 中（漏表是审计才发现的那类错）。"""
    ddl = sql["001_schema.sql"]
    for table in sorted(tables):
        assert f"CREATE TABLE IF NOT EXISTS {table} (" in ddl, f"漏表：{table}"


def test_每张表都有主键(sql, tables):
    ddl = sql["001_schema.sql"]
    for block in ddl.split("CREATE TABLE IF NOT EXISTS ")[1:]:
        assert "PRIMARY KEY" in block.split(");")[0], f"缺主键：{block.split(' (')[0]}"


def test_项目范围内的表都开了行级安全(sql, tables):
    """PLT-01 验收①：有 project_id 的表必须开 RLS，否则跨项目可见。"""
    rls = sql["002_rls.sql"]
    scoped = [t.name for t in Base.metadata.sorted_tables
              if "project_id" in {c.name for c in t.columns} and t.name not in AUDIT_TABLES]
    assert len(scoped) >= 15, "项目范围内的表数量异常，疑似模型未全部注册"
    for table in scoped:
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;" in rls, f"未开 RLS：{table}"
        assert f"CREATE POLICY {table}_project" in rls, f"缺策略：{table}"


def test_缺项目设置时fail_closed(sql):
    """策略缺失时必须拒绝，不能兜底返回全量行。"""
    rls = sql["002_rls.sql"]
    assert "pmx_current_project()" in rls
    assert "NULLIF(current_setting('pmx.project_id', true), '')" in rls
    assert "USING (project_id = pmx_current_project())" in rls
    # 不允许出现「策略缺失就放行」的写法
    assert "USING (true)" not in rls.replace(
        "FOR SELECT USING (true);", "")          # 审计表只读策略例外


def test_审计表只授追加与读取不授改删(sql):
    """PLT-01 验收② + 审计只追加：数据库层不得有 UPDATE/DELETE 授权。"""
    roles = sql["003_roles.sql"]
    assert "GRANT INSERT, SELECT ON gov_audit_event TO pmx_gov;" in roles
    assert "REVOKE UPDATE, DELETE ON gov_audit_event FROM pmx_gov;" in roles
    assert "GRANT UPDATE ON gov_audit_event" not in roles
    guard = sql["004_audit_guard.sql"]
    assert "BEFORE UPDATE OR DELETE ON gov_audit_event" in guard
    assert "append-only" in guard


def test_每个域一个角色且只授本域表(sql):
    roles = sql["003_roles.sql"]
    domains = set(DOMAIN_PREFIXES.values())
    for role in domains:
        assert f"CREATE ROLE {role} NOLOGIN" in roles or f"CREATE ROLE {role} " in roles
    # 逐表授权：某域角色不该拿到别的域的表
    for prefix, role in DOMAIN_PREFIXES.items():
        granted = re.findall(rf"GRANT [A-Z, ]+ ON (\w+) TO {role};", roles)
        assert granted, f"{role} 没有任何授权，疑似生成遗漏"
        for table in granted:
            own_prefixes = [p for p, r in DOMAIN_PREFIXES.items() if r == role]
            assert any(table.startswith(p) for p in own_prefixes), \
                f"{role} 被授了别的域的表：{table}"


def test_撤销public默认权限(sql):
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;" in sql["003_roles.sql"]


def test_大表分区骨架覆盖关键表(sql, tables):
    skeleton = sql["005_partitions.sql"]
    for table in PARTITIONED:
        if table in tables:
            assert f"-- {table}：按" in skeleton


def test_脚本不含破坏性语句(sql):
    """迁移脚本不该出现 DROP TABLE/TRUNCATE：结构化变更只扩展不收缩。"""
    for name, content in sql.items():
        body = re.sub(r"^--.*$", "", content, flags=re.M)     # 忽略注释里的示例
        assert "DROP TABLE" not in body, f"{name} 含 DROP TABLE"
        assert "TRUNCATE" not in body, f"{name} 含 TRUNCATE"


def test_时间类型统一为timestamptz(sql):
    """跨时区可比：时间列统一 timestamptz，不用无时区的 timestamp。"""
    ddl = sql["001_schema.sql"]
    assert "timestamptz" in ddl
    assert re.search(r"\bcreated_at timestamp\b", ddl) is None
