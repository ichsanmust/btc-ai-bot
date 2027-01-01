"""Rally dan crash dicatat per akun: kolom account di report_moves (baris lama milik AI Perencana)

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa


revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('report_moves', sa.Column('account', sa.String(length=16), server_default='AIP', nullable=False))


def downgrade() -> None:
    op.drop_column('report_moves', 'account')
