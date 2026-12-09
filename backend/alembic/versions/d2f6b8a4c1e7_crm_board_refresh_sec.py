"""crm board refresh sec (автообновление доски задач)

Revision ID: d2f6b8a4c1e7
Revises: c1e5a9d3b7f4
Create Date: 2026-12-09 15:00:00.000000

crm_board_refresh_sec: как часто (секунд) доска задач CRM сама подтягивает карточки, 0 - не
обновлять.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd2f6b8a4c1e7'
down_revision: Union[str, None] = 'c1e5a9d3b7f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'app_settings',
        sa.Column('crm_board_refresh_sec', sa.Integer(), server_default='120', nullable=False),
    )


def downgrade() -> None:
    op.drop_column('app_settings', 'crm_board_refresh_sec')
