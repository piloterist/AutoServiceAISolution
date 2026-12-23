"""cost_expenses.bonus_only: expenses loaded from rows marked X (only for the Бонусный фонд)

Revision ID: d6b2f8a4c1e9
Revises: c9a3e5d7b1f4
Create Date: 2026-12-23 19:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd6b2f8a4c1e9'
down_revision: Union[str, None] = 'c9a3e5d7b1f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'cost_expenses',
        sa.Column('bonus_only', sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.drop_constraint('uq_cost_expense_cell', 'cost_expenses', type_='unique')
    op.create_unique_constraint(
        'uq_cost_expense_cell',
        'cost_expenses',
        ['cost_item_id', 'workshop_id', 'year', 'month', 'bonus_only'],
    )


def downgrade() -> None:
    op.execute("DELETE FROM cost_expenses WHERE bonus_only")
    op.drop_constraint('uq_cost_expense_cell', 'cost_expenses', type_='unique')
    op.create_unique_constraint(
        'uq_cost_expense_cell',
        'cost_expenses',
        ['cost_item_id', 'workshop_id', 'year', 'month'],
    )
    op.drop_column('cost_expenses', 'bonus_only')
