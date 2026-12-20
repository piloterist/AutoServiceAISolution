"""role_tab_visibility.planner_any_status_orders: zakaz-naryady v lyubom statuse v poiske planirovshchika

Revision ID: b4e8f1a6d3c7
Revises: a3d9e5b7c2f1
Create Date: 2026-12-20 14:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b4e8f1a6d3c7'
down_revision: Union[str, None] = 'a3d9e5b7c2f1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'role_tab_visibility',
        sa.Column('planner_any_status_orders', sa.Boolean(), server_default='false', nullable=False),
    )
    op.execute(
        "UPDATE role_tab_visibility SET planner_any_status_orders = true "
        "WHERE role IN ('Админ', 'Управляющий')"
    )


def downgrade() -> None:
    op.drop_column('role_tab_visibility', 'planner_any_status_orders')
