"""Add llm_calls (language model usage ledger)

Revision ID: a41f6c2e9d07
Revises: 1c3a6f804dfb
Create Date: 2027-01-25 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a41f6c2e9d07'
down_revision: Union[str, Sequence[str], None] = '1c3a6f804dfb'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'llm_calls',
        sa.Column('call_id', sa.String(length=36), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('task', sa.String(length=32), nullable=False),
        sa.Column('model_id', sa.String(length=120), nullable=False),
        sa.Column('request_id', sa.String(length=120), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column('prompt_tokens', sa.Integer(), nullable=False),
        sa.Column('completion_tokens', sa.Integer(), nullable=False),
        sa.Column('cost_usd', sa.Float(), nullable=False),
        sa.Column('elapsed_seconds', sa.Float(), nullable=False),
        sa.Column('estimated', sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint('call_id'),
    )
    op.create_index('idx_llm_calls_created_at', 'llm_calls', ['created_at'], unique=False)


def downgrade() -> None:
    op.drop_index('idx_llm_calls_created_at', table_name='llm_calls')
    op.drop_table('llm_calls')
