"""run task lifecycle fields

Revision ID: 0402de3d5554
Revises: 707699cf6f3f
Create Date: 2026-10-20 18:30:35.597547

为什么给非空列带 server_default：这次是**给已有表加列**，线上库里已经有运行记录。
不带默认值时 PostgreSQL/SQLite 会因「NOT NULL 无值可填」直接失败，
或者把旧行写成 NULL 而模型声明的是非空——两种都不可接受。
默认值只在加列这一刻用，之后写路径一定会显式赋值。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '0402de3d5554'
down_revision = '707699cf6f3f'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('run_task', schema=None) as batch_op:
        batch_op.add_column(sa.Column('retry_of', sa.String(), nullable=False,
                                      server_default=''))
        batch_op.add_column(sa.Column('attempt', sa.Integer(), nullable=False,
                                      server_default='1'))
        batch_op.add_column(sa.Column('cancel_reason', sa.String(), nullable=False,
                                      server_default=''))
        batch_op.add_column(sa.Column('started_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('finished_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('run_task', schema=None) as batch_op:
        batch_op.drop_column('finished_at')
        batch_op.drop_column('started_at')
        batch_op.drop_column('cancel_reason')
        batch_op.drop_column('attempt')
        batch_op.drop_column('retry_of')
