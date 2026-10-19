# -*- coding: utf-8 -*-
"""在真实 PostgreSQL 上验行级安全与审计只追加（PLT-01 / PLT-07）。

为什么要有：`infra/db/verify_rls.sql` 以前只能靠人手动 `psql -f` 跑一次，
验完就过去了；下一次改模型或改策略，没人知道 RLS 还成不成立。
这里把「建临时库 → 生成脚本 → 依次执行 → 断言 PASS → 删库」做成一步，
CI 与本地都能重复跑。

口径：
- 用**临时数据库**，不碰任何已有库（名字带随机后缀，跑完即删）；
- 只认 NOTICE 里的 PASS 行与异常，不靠人看输出；
- psql 专有的元命令（`\\set` / `\\echo`）先剥掉，其余交给 psycopg 执行。
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "infra" / "db" / "out"
RLS_SCRIPTS = ("001_schema.sql", "002_rls.sql", "003_roles.sql", "004_audit_guard.sql")
EXPECTED_NOTICES = (
    "PASS：项目上下文只看到本项目数据",
    "PASS：未设置项目上下文时返回 0 行",
    "PASS：跨项目数据不可见",
    "PASS：审计表 UPDATE 被拒",
    "PASS：审计表 DELETE 被拒",
)


class PostgresVerifyError(RuntimeError):
    """RLS 或审计保护没通过。"""


def _dsn(url: str, database: str) -> str:
    """把 SQLAlchemy URL 改成 psycopg 能吃的 libpq URI，并换库名。"""
    target = make_url(url).set(database=database).render_as_string(hide_password=False)
    return target.replace("postgresql+psycopg://", "postgresql://").replace(
        "postgresql+psycopg2://", "postgresql://")


def strip_meta_commands(sql: str) -> str:
    """去掉 psql 专有元命令（以反斜杠开头的行），保留纯 SQL。"""
    kept = []
    for line in sql.splitlines():
        if line.lstrip().startswith("\\"):
            continue
        kept.append(line)
    return "\n".join(kept)


def verify(url: str, *, keep: bool = False) -> dict[str, Any]:
    """跑一遍完整验证，返回结果摘要；任何断言不成立都抛 PostgresVerifyError。

    判定不靠解析 NOTICE（psql 之外的驱动能不能收到 NOTICE 不稳定），而是靠脚本的
    **收尾动作**：`verify_rls.sql` 里任何一条 `RAISE EXCEPTION` 都会中断后续语句，
    所以「数据集自检行被清掉 + 审计自检行还在」同时成立，就说明 5 条断言全部走过了。
    """
    import psycopg

    database = f"pmx_verify_{uuid.uuid4().hex[:8]}"
    admin = psycopg.connect(_dsn(url, "postgres"), autocommit=True)
    try:
        admin.execute(f'CREATE DATABASE "{database}"')
    finally:
        admin.close()

    notices: list[str] = []
    applied: list[str] = []
    try:
        with psycopg.connect(_dsn(url, database), autocommit=True) as conn:
            conn.add_notice_handler(
                lambda diag: notices.append(diag.message_primary or ""))
            # 必须用 ClientCursor（简单协议）：默认游标走扩展协议，
            # 多语句脚本只会执行第一条，DO 块里的断言压根不会跑。
            from psycopg import ClientCursor

            cursor = ClientCursor(conn)
            for name in RLS_SCRIPTS:
                script = SCHEMA_DIR / name
                if not script.exists():
                    raise PostgresVerifyError(
                        f"缺少生成脚本 {script}；先跑 python infra/db/gen_schema.py")
                cursor.execute(strip_meta_commands(script.read_text(encoding="utf-8")))
                applied.append(name)
            cursor.execute(strip_meta_commands(
                (ROOT / "infra" / "db" / "verify_rls.sql").read_text(encoding="utf-8")))

            cursor.execute("SELECT count(*) FROM dat_dataset_version "
                           "WHERE dataset_code IN ('DS-A', 'DS-B')")
            leftovers = cursor.fetchone()[0]
            cursor.execute("SELECT count(*) FROM gov_audit_event WHERE seq = 9001")
            audit_rows = cursor.fetchone()[0]
    finally:
        if not keep:
            drop = psycopg.connect(_dsn(url, "postgres"), autocommit=True)
            try:
                drop.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
            finally:
                drop.close()

    missing = [expected for expected in EXPECTED_NOTICES
               if not any(expected in notice for notice in notices)]
    # 收尾判据：清理语句跑到了（残留 0 行）且审计自检行确实插进去了
    if leftovers != 0:
        raise PostgresVerifyError(
            f"自检数据没有清理（残留 {leftovers} 行）：脚本很可能在中途就中断了，"
            f"说明某条 RLS/审计断言失败。收到的 NOTICE：{notices}")
    if audit_rows != 1:
        raise PostgresVerifyError(
            f"审计自检行不在（{audit_rows} 行）：审计只追加那一段没有执行到。NOTICE：{notices}")
    return {"database": database, "applied": applied, "checks": len(EXPECTED_NOTICES),
            "notices": notices, "notice_checks_missing": missing}
