"""role Director (copy of Manager) + role_tab_visibility.bonus_calc (Finance -> Raschet bonusov)

Revision ID: f1a7c3d9e5b2
Revises: e8c4a1d7b3f2
Create Date: 2026-12-25 15:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f1a7c3d9e5b2'
down_revision: Union[str, None] = 'e8c4a1d7b3f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'role_tab_visibility',
        sa.Column('bonus_calc', sa.Boolean(), server_default='false', nullable=False),
    )
    # Vkladka «Расчет бонусов» (Финансы): по умолчанию только Админ и Управляющий.
    op.execute("UPDATE role_tab_visibility SET bonus_calc = true WHERE role IN ('Админ', 'Управляющий')")
    # Роль «Директор» - копия «Управляющий» (все вкладки и права на момент копирования; право
    # «Расчет бонусов» выдаётся только Админу и Управляющему, Директору его можно включить в настройках).
    op.execute(
        """
        INSERT INTO role_tab_visibility (
            id, role, visible_tabs, all_departments, cash_correction, request_disqualify_unchecked,
            manual_payments, task_board_employee_filter, video_jobs_manage, cash_view,
            planner_any_status_orders, bonus_calc
        )
        SELECT gen_random_uuid(), 'Директор', visible_tabs, all_departments, cash_correction,
               request_disqualify_unchecked, manual_payments, task_board_employee_filter,
               video_jobs_manage, cash_view, planner_any_status_orders, false
        FROM role_tab_visibility
        WHERE role = 'Управляющий'
          AND NOT EXISTS (SELECT 1 FROM role_tab_visibility WHERE role = 'Директор')
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM role_tab_visibility WHERE role = 'Директор'")
    op.drop_column('role_tab_visibility', 'bonus_calc')
