"""planner refresh sec (автообновление страницы планировщика)

Revision ID: a7c3e9d1f5b2
Revises: b9e4d7a1c3f2
Create Date: 2026-12-08 15:00:00.000000

planner_refresh_sec: как часто (секунд) страница планировщика сама подтягивает записи, 0 - не
обновлять. planner_dialog_idle_sec: через сколько секунд бездействия открытая запись сама
сохраняется и закрывается, 0 - не закрывать.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7c3e9d1f5b2'
down_revision: Union[str, None] = 'b9e4d7a1c3f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'app_settings',
        sa.Column('planner_refresh_sec', sa.Integer(), server_default='60', nullable=False),
    )
    op.add_column(
        'app_settings',
        sa.Column('planner_dialog_idle_sec', sa.Integer(), server_default='120', nullable=False),
    )


def downgrade() -> None:
    op.drop_column('app_settings', 'planner_dialog_idle_sec')
    op.drop_column('app_settings', 'planner_refresh_sec')
