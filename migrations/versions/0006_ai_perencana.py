"""AI Perencana: akun di ai_decisions, tambah posisi di trades, dan tabel plan_scenarios

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('ai_decisions', sa.Column('account', sa.String(length=16), server_default='AI', nullable=False))
    op.add_column('trades', sa.Column('base_price', sa.Double(), nullable=True))
    op.add_column('trades', sa.Column('added_ts', sa.BigInteger(), nullable=True))
    op.create_table('plan_scenarios',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('decision_id', sa.Integer(), nullable=False),
    sa.Column('ts', sa.BigInteger(), nullable=False),
    sa.Column('renewed_ts', sa.BigInteger(), nullable=False),
    sa.Column('side', sa.String(length=8), nullable=False),
    sa.Column('zone_low', sa.Double(), nullable=False),
    sa.Column('zone_high', sa.Double(), nullable=False),
    sa.Column('confirm_price', sa.Double(), nullable=False),
    sa.Column('stop_loss', sa.Double(), nullable=False),
    sa.Column('take_profit', sa.Double(), nullable=False),
    sa.Column('invalid_price', sa.Double(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('state', sa.String(length=12), nullable=False),
    sa.Column('touched_ts', sa.BigInteger(), nullable=True),
    sa.Column('ended_ts', sa.BigInteger(), nullable=True),
    sa.Column('end_reason', sa.String(length=255), nullable=True),
    sa.Column('trade_id', sa.Integer(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_plan_scenarios_decision_id'), 'plan_scenarios', ['decision_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_plan_scenarios_decision_id'), table_name='plan_scenarios')
    op.drop_table('plan_scenarios')
    with op.batch_alter_table('trades') as batch:
        batch.drop_column('added_ts')
        batch.drop_column('base_price')
    with op.batch_alter_table('ai_decisions') as batch:
        batch.drop_column('account')
