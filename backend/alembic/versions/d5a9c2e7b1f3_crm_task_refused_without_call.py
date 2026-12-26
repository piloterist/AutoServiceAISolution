"""crm_tasks.refused_without_call: при отказе не было исходящего звонка клиенту

Revision ID: d5a9c2e7b1f3
Revises: c4f8b1d3a6e2
Create Date: 2026-12-26 20:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd5a9c2e7b1f3'
down_revision: Union[str, None] = 'c4f8b1d3a6e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('crm_tasks', sa.Column('refused_without_call', sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column('crm_tasks', 'refused_without_call')
