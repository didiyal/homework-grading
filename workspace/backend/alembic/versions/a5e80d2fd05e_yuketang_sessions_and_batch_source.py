"""yuketang_sessions 表 + batches 雨课堂来源列（v0.2.0 Step 1，D-2026-11-24-29）

Revision ID: a5e80d2fd05e
Revises: c7c265e5ed34
Create Date: 2026-11-24
"""
from alembic import op
import sqlalchemy as sa


revision = 'a5e80d2fd05e'
down_revision = 'c7c265e5ed34'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('yuketang_sessions',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('cookie_encrypted', sa.Text(), nullable=False, comment='雨课堂全量 Cookie 的 Fernet 密文（JSON 数组）'),
    sa.Column('wx_user_id', sa.Integer(), nullable=True, comment='雨课堂 user_id（可空：扫码后未回查时为 None）'),
    sa.Column('connected_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False, comment='最近一次扫码连接时间'),
    sa.Column('last_ok_at', sa.DateTime(), nullable=True, comment='最近一次业务接口成功时间（失效检测参考，60s 去抖刷新）'),
    sa.PrimaryKeyConstraint('id'),
    mysql_charset='utf8mb4'
    )
    op.add_column('batches', sa.Column('source', sa.String(length=16), server_default='manual', nullable=False, comment='批次来源：manual/yuketang'))
    op.add_column('batches', sa.Column('yuketang_classroom_id', sa.Integer(), nullable=True, comment='雨课堂 classroom_id（yuketang 来源批次；防重复导入应用层判重）'))
    op.add_column('batches', sa.Column('yuketang_exam_id', sa.Integer(), nullable=True, comment='雨课堂 exam_id（与 classroom_id 联合判重）'))


def downgrade() -> None:
    op.drop_column('batches', 'yuketang_exam_id')
    op.drop_column('batches', 'yuketang_classroom_id')
    op.drop_column('batches', 'source')
    op.drop_table('yuketang_sessions')
