"""роль Страховщик (копия Мастера приёмщика), галки закладок «Расчета бонусов»

Revision ID: e5b9d2c7a4f8
Revises: a7c2e5b9d1f4
Create Date: 2026-12-29 19:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e5b9d2c7a4f8'
down_revision: Union[str, None] = 'a7c2e5b9d1f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for column in ('bonus_calc_manager', 'bonus_calc_insurance', 'bonus_calc_receptionist'):
        op.add_column(
            'role_tab_visibility',
            sa.Column(column, sa.Boolean(), server_default='false', nullable=False),
        )
    # Кому «Расчет бонусов» уже выдан, у тех остаются видны все три закладки, как было.
    op.execute(
        "UPDATE role_tab_visibility SET bonus_calc_manager = true, bonus_calc_insurance = true, "
        "bonus_calc_receptionist = true WHERE bonus_calc"
    )
    # Роль «Страховщик» - копия «Мастер приёмщик» (закладки и права на момент копирования;
    # «Расчет бонусов» у неё выключен).
    op.execute(
        """
        INSERT INTO role_tab_visibility (
            id, role, visible_tabs, all_departments, cash_correction, request_disqualify_unchecked,
            manual_payments, task_board_employee_filter, video_jobs_manage, cash_view,
            planner_any_status_orders, bonus_calc, video_archive
        )
        SELECT gen_random_uuid(), 'Страховщик', visible_tabs, all_departments, cash_correction,
               request_disqualify_unchecked, manual_payments, task_board_employee_filter,
               video_jobs_manage, cash_view, planner_any_status_orders, false, video_archive
        FROM role_tab_visibility
        WHERE role = 'Мастер приёмщик'
          AND NOT EXISTS (SELECT 1 FROM role_tab_visibility WHERE role = 'Страховщик')
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM role_tab_visibility WHERE role = 'Страховщик'")
    for column in ('bonus_calc_receptionist', 'bonus_calc_insurance', 'bonus_calc_manager'):
        op.drop_column('role_tab_visibility', column)
