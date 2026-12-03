"""manual payments (Ручная оплата ЗН) and two role rights

Revision ID: b9e4d7a1c3f2
Revises: a8f3c5d1e7b2
Create Date: 2026-12-03 00:00:00.000000

work_order_payment_events: is_manual / comment / created_by_* - a payment entered by hand on the
work order card (the 1C import never touches such rows: their source_document_id is "manual:<uuid>").
role_tab_visibility: manual_payments ("Ручная оплата ЗН") and task_board_employee_filter
("Выбор сотрудника на доске задач"); seeded true for Админ and Управляющий (Админ is always allowed
in code as well).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b9e4d7a1c3f2'
down_revision: Union[str, None] = 'a8f3c5d1e7b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'work_order_payment_events',
        sa.Column('is_manual', sa.Boolean(), server_default='false', nullable=False),
    )
    op.add_column('work_order_payment_events', sa.Column('comment', sa.String(500), nullable=True))
    op.add_column(
        'work_order_payment_events', sa.Column('created_by_name', sa.String(150), nullable=True)
    )
    op.add_column(
        'work_order_payment_events',
        sa.Column('created_by_id', postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        'role_tab_visibility',
        sa.Column('manual_payments', sa.Boolean(), server_default='false', nullable=False),
    )
    op.add_column(
        'role_tab_visibility',
        sa.Column('task_board_employee_filter', sa.Boolean(), server_default='false', nullable=False),
    )
    op.execute(
        "UPDATE role_tab_visibility SET manual_payments = true, task_board_employee_filter = true "
        "WHERE role IN ('Админ', 'Управляющий')"
    )


def downgrade() -> None:
    op.drop_column('role_tab_visibility', 'task_board_employee_filter')
    op.drop_column('role_tab_visibility', 'manual_payments')
    op.drop_column('work_order_payment_events', 'created_by_id')
    op.drop_column('work_order_payment_events', 'created_by_name')
    op.drop_column('work_order_payment_events', 'comment')
    op.drop_column('work_order_payment_events', 'is_manual')
