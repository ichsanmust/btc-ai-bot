"""Indeks untuk query halaman web dan pemulihan skenario. Tidak mengubah data.

Revision ID: 0009
Revises: 0008
"""
from alembic import op


revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index('ix_ai_decisions_account_ts', 'ai_decisions', ['account', 'ts'])
    op.create_index('ix_ai_decisions_trade_id', 'ai_decisions', ['trade_id'])
    op.create_index('ix_trade_events_ts', 'trade_events', ['ts'])
    op.create_index('ix_plan_scenarios_state', 'plan_scenarios', ['state'])


def downgrade() -> None:
    op.drop_index('ix_plan_scenarios_state', 'plan_scenarios')
    op.drop_index('ix_trade_events_ts', 'trade_events')
    op.drop_index('ix_ai_decisions_trade_id', 'ai_decisions')
    op.drop_index('ix_ai_decisions_account_ts', 'ai_decisions')
