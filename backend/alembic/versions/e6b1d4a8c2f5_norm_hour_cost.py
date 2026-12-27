"""app_settings.norm_hour_cost: стоимость нормочаса (для окупаемости ЗН)

Revision ID: e6b1d4a8c2f5
Revises: d5a9c2e7b1f3
Create Date: 2026-12-27 12:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e6b1d4a8c2f5'
down_revision: Union[str, None] = 'd5a9c2e7b1f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'app_settings',
        sa.Column('norm_hour_cost', sa.Numeric(10, 2), nullable=False, server_default='2500'),
    )


def downgrade() -> None:
    op.drop_column('app_settings', 'norm_hour_cost')
