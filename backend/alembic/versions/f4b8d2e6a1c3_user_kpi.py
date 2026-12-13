"""users: KPI по звонкам (источники, время на перезвон, контроль)

Revision ID: f4b8d2e6a1c3
Revises: e3a7c1d9b5f2
Create Date: 2026-12-13 15:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f4b8d2e6a1c3'
down_revision: Union[str, None] = 'e3a7c1d9b5f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'users',
        sa.Column('kpi_source_lines', sa.ARRAY(sa.String()), server_default='{}', nullable=False),
    )
    op.add_column(
        'users',
        sa.Column('kpi_callback_minutes', sa.Integer(), server_default='120', nullable=False),
    )
    op.add_column(
        'users',
        sa.Column('kpi_control_calls', sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column('users', 'kpi_control_calls')
    op.drop_column('users', 'kpi_callback_minutes')
    op.drop_column('users', 'kpi_source_lines')
