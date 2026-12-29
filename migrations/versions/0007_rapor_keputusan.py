"""Rapor keputusan AI Perencana: tabel report_trades dan report_moves

Revision ID: 0007
Revises: 0006
"""
from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('report_trades',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('source', sa.String(length=12), nullable=False),
    sa.Column('scenario_id', sa.Integer(), nullable=True),
    sa.Column('side', sa.String(length=8), nullable=False),
    sa.Column('ts', sa.BigInteger(), nullable=False),
    sa.Column('stop_loss', sa.Double(), nullable=False),
    sa.Column('take_profit', sa.Double(), nullable=False),
    sa.Column('entry_ts', sa.BigInteger(), nullable=True),
    sa.Column('entry_price', sa.Double(), nullable=True),
    sa.Column('exit_ts', sa.BigInteger(), nullable=True),
    sa.Column('r', sa.Double(), nullable=True),
    sa.Column('note', sa.String(length=64), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('scenario_id')
    )
    op.create_table('report_moves',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('ts', sa.BigInteger(), nullable=False),
    sa.Column('start_ts', sa.BigInteger(), nullable=False),
    sa.Column('side', sa.String(length=8), nullable=False),
    sa.Column('pct', sa.Double(), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('result', sa.String(length=12), nullable=False),
    sa.Column('reason', sa.String(length=255), nullable=True),
    sa.Column('trade_id', sa.Integer(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    op.drop_table('report_moves')
    op.drop_table('report_trades')
