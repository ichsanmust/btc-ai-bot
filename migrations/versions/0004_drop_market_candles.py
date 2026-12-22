"""drop market_candles: the Cycle page was removed on 2026-12-22

Downgrade recreates the table empty; the candles can be downloaded again from Binance.

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table('market_candles')


def downgrade() -> None:
    op.create_table('market_candles',
    sa.Column('interval', sa.String(length=4), nullable=False),
    sa.Column('time', sa.BigInteger(), autoincrement=False, nullable=False),
    sa.Column('open', sa.Double(), nullable=False),
    sa.Column('high', sa.Double(), nullable=False),
    sa.Column('low', sa.Double(), nullable=False),
    sa.Column('close', sa.Double(), nullable=False),
    sa.Column('volume', sa.Double(), nullable=False),
    sa.PrimaryKeyConstraint('interval', 'time')
    )
