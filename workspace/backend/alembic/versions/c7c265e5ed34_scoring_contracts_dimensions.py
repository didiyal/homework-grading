"""scoring_contracts dimensions column（结构化评分维度，FR-09 确认页表格）

Revision ID: c7c265e5ed34
Revises: 6cc0202c4864
Create Date: 2026-11-23
"""
from alembic import op
import sqlalchemy as sa


revision = 'c7c265e5ed34'
down_revision = '6cc0202c4864'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('scoring_contracts', sa.Column('dimensions', sa.JSON(), nullable=True, comment='结构化评分维度（名称/权重/要点，FR-09 确认页表格）'))


def downgrade() -> None:
    op.drop_column('scoring_contracts', 'dimensions')
