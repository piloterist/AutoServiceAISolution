"""planner_day_masters: master-priemshchik dnya slesarnogo ceha

Revision ID: b7d3f1a9c5e2
Revises: a6c2e8f4b1d7
Create Date: 2026-12-15 15:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b7d3f1a9c5e2'
down_revision: Union[str, None] = 'a6c2e8f4b1d7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'planner_day_masters',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('workshop_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('workshops.id', ondelete='CASCADE'), nullable=False),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('employee_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('employees.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_by_name', sa.String(length=255), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('workshop_id', 'day', name='uq_planner_day_master'),
    )


def downgrade() -> None:
    op.drop_table('planner_day_masters')
