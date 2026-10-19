# -*- coding: utf-8 -*-
"""alembic 运行环境。

三条口径写在这里，别处不再重复：

1. **URL 只有一个来源**：`-x url=` > `PMX_DB_URL` > `pmx.config.Settings`。
   ini 里不写 URL，避免「迁移跑在 A 库、应用连的是 B 库」。
2. **模型清单只有一个来源**：`pmx.db.load_all_models()`。漏一个模块，
   autogenerate 就悄悄少建一张表。
3. SQLite 下开 `render_as_batch`：SQLite 不支持大部分 ALTER，批量重建是唯一可行路径。
"""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from pmx.config import get_settings            # noqa: E402
from pmx.db import Base, load_all_models       # noqa: E402

load_all_models()
config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def database_url() -> str:
    override = context.get_x_argument(as_dictionary=True).get("url")
    return override or os.getenv("PMX_DB_URL") or get_settings().db_url


def run_migrations_offline() -> None:
    context.configure(url=database_url(), target_metadata=target_metadata,
                      literal_binds=True, compare_type=True, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(database_url(), future=True)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata,
                          compare_type=True, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
