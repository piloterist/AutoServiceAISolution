"""bonus_calculations: versions of the monthly bonus calculation (Finance -> Raschet bonusov)

Revision ID: a2d6f8b1c4e7
Revises: f1a7c3d9e5b2
Create Date: 2026-12-25 16:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'a2d6f8b1c4e7'
down_revision: Union[str, None] = 'f1a7c3d9e5b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'bonus_calculations',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('group_key', sa.String(length=20), nullable=False),
        sa.Column('year', sa.Integer(), nullable=False),
        sa.Column('month', sa.Integer(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('bonus_fund', sa.Numeric(14, 2), nullable=True),
        sa.Column('bonus', sa.Numeric(14, 2), nullable=True),
        sa.Column('snapshot', postgresql.JSONB(), nullable=False),
        sa.Column('formulas', postgresql.JSONB(), nullable=False),
        sa.Column('calculated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('calculated_by', sa.String(length=255), nullable=True),
        sa.Column('paid', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('paid_by', sa.String(length=255), nullable=True),
        sa.Column('comment', sa.Text(), nullable=True),
        sa.UniqueConstraint('group_key', 'year', 'month', 'version', name='uq_bonus_calc_version'),
    )
    op.create_index('ix_bonus_calculations_group_key', 'bonus_calculations', ['group_key'])


def downgrade() -> None:
    op.drop_index('ix_bonus_calculations_group_key', table_name='bonus_calculations')
    op.drop_table('bonus_calculations')
