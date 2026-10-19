# -*- coding: utf-8 -*-
"""数据访问层（PLT-01 PostgreSQL 业务库；DEV 允许 SQLite 适配）。

生产口径：PostgreSQL 16，按月分区、行级安全（RLS）、主从复制。
本地开发没有 PostgreSQL，DEV 环境允许 `sqlite+pysqlite` 跑通应用逻辑；
**TEST/VAL/PROD 一律 PostgreSQL**，且 VAL 与 PROD 同构（技术方案 2.5.2）。

PLT-01 验收②「任一域服务尝试直连他域表的连接被拒绝」在本地以**代码约定**落实：
每个域只能通过自己的仓储访问自己的表（见 `pmx/gov/repository.py` 等），
跨域读要走对方域的应用服务；数据库层的强制由 PostgreSQL 角色权限脚本在部署期落地
（`infra/db/README.md` 记录了待补的授权脚本与 RLS 策略）。
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    """全部 ORM 模型的基类。"""


def make_engine(url: str | None = None) -> Engine:
    settings = get_settings()
    target = url or settings.db_url
    if target.startswith("sqlite") and settings.env.upper() in {"VAL", "PROD"}:
        # 生产/验证落到 SQLite 是静默降级：RLS、分区、并发写入全都没有，
        # 等发现问题时数据已经在错误的库上了，所以启动即拒绝（清单 4.4）。
        raise RuntimeError(
            f"{settings.env} 环境不允许使用 SQLite（当前 {target}）。"
            "请设置 PMX_DB_URL=postgresql+psycopg://... 指向 PostgreSQL 16。")
    if target.startswith("sqlite"):
        settings.ensure_dev_storage()
    engine = create_engine(
        target, future=True,
        # TestClient 等线程池场景下会话会跨线程使用，SQLite 需显式放行
        connect_args={"check_same_thread": False} if target.startswith("sqlite") else {})

    if target.startswith("sqlite"):
        # SQLite 默认不校验外键；打开后本地行为更接近 PostgreSQL。
        # WAL 让「拒绝类审计用独立事务写」在业务事务开着读锁时也能提交（否则报 database is locked）。
        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - 驱动回调
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=5000")
            cur.close()

    return engine


_ENGINE: Engine | None = None


def get_engine() -> Engine:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = make_engine()
    return _ENGINE


def use_engine(engine: Engine) -> None:
    """测试与脚本用：把进程内默认引擎换成指定引擎。"""
    global _ENGINE
    _ENGINE = engine


def session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    return sessionmaker(bind=engine or get_engine(), expire_on_commit=False, future=True)


@contextmanager
def session_scope(engine: Engine | None = None) -> Iterator[Session]:
    """一个事务边界：正常提交，异常整体回滚（审计与业务同事务，见 GOV-06）。"""
    factory = session_factory(engine)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def load_all_models() -> None:
    """导入全部 ORM 模型，确保它们注册到 `Base.metadata`。

    迁移工具（alembic）与 `create_all` 必须共用这一处：漏掉一个模块，
    autogenerate 就会悄悄少建一张表，而且 DEV 的 create_all 同样会漏——
    这种错误只有到生产升级时才会暴露。
    """
    from . import audit  # noqa: F401
    from .dat import models as _dat_models  # noqa: F401
    from .dat import lineage as _dat_lineage  # noqa: F401
    from .dat import export as _dat_export  # noqa: F401
    from .dat import preview as _dat_preview  # noqa: F401
    from .ext import models as _ext_models  # noqa: F401
    from .gov import models as _gov_models  # noqa: F401
    from .mod import models as _mod_models  # noqa: F401
    from .mod import library as _mod_library  # noqa: F401
    from .ai import gateway as _ai_gateway  # noqa: F401
    from .ai import governance as _ai_governance  # noqa: F401
    from .ai import knowledge as _ai_knowledge  # noqa: F401
    from .gov import quality as _gov_quality  # noqa: F401
    from .ext import mapping as _ext_mapping  # noqa: F401
    from .ext import scan as _ext_scan  # noqa: F401
    from .run import models as _run_models  # noqa: F401
    from .run import scheduler as _run_scheduler  # noqa: F401
    from .run import observability as _run_observability  # noqa: F401
    from .run import checkpoint as _run_checkpoint  # noqa: F401
    from .ana import models as _ana_models  # noqa: F401
    from .ana import review as _ana_review  # noqa: F401
    from .rep import models as _rep_models  # noqa: F401
    from .prj import models as _prj_models  # noqa: F401


def create_all(engine: Engine | None = None) -> None:
    """DEV 建表；生产升级走 `alembic upgrade head`（见 migrations/README.md）。"""
    load_all_models()
    Base.metadata.create_all(engine or get_engine())


def reset_for_tests(engine: Engine) -> None:
    """测试用：清空所有表（保持结构）。"""
    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())


def dev_marker() -> str:
    """当前数据面身份，写进启动日志，避免误把 DEV 适配当成生产配置。"""
    url = os.getenv("PMX_DB_URL", get_settings().db_url)
    return "SQLite（DEV 适配，不可用于 TEST/VAL/PROD）" if url.startswith("sqlite") else url
