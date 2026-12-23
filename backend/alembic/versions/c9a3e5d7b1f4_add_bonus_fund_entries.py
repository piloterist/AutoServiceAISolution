"""add bonus_fund_entries (Финансы -> Бонусный фонд)

Revision ID: c9a3e5d7b1f4
Revises: b4e8f1a6d3c7
Create Date: 2026-12-23 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c9a3e5d7b1f4'
down_revision: Union[str, None] = 'b4e8f1a6d3c7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'bonus_fund_entries',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('workshop_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('year', sa.Integer(), nullable=False),
        sa.Column('month', sa.Integer(), nullable=False),
        sa.Column('plan_revenue', sa.Numeric(14, 2), nullable=True),
        sa.Column('expenses', sa.Numeric(14, 2), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['workshop_id'], ['workshops.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('workshop_id', 'year', 'month', name='uq_bonus_fund_entry_period'),
    )
    op.create_index(op.f('ix_bonus_fund_entries_workshop_id'), 'bonus_fund_entries', ['workshop_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_bonus_fund_entries_workshop_id'), table_name='bonus_fund_entries')
    op.drop_table('bonus_fund_entries')
