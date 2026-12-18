"""role_tab_visibility.cash_view: galka "Videt kassu" (Master priemshchik - net)

Revision ID: a3d9e5b7c2f1
Revises: f2b8d4a6c1e9
Create Date: 2026-12-18 16:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a3d9e5b7c2f1'
down_revision: Union[str, None] = 'f2b8d4a6c1e9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'role_tab_visibility',
        sa.Column('cash_view', sa.Boolean(), server_default='true', nullable=False),
    )
    op.execute("UPDATE role_tab_visibility SET cash_view = false WHERE role = 'Мастер приёмщик'")


def downgrade() -> None:
    op.drop_column('role_tab_visibility', 'cash_view')
