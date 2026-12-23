"""cost_expenses.bonus_only -> budget_only: rows marked X count in the Бюджет only

Revision ID: e8c4a1d7b3f2
Revises: d6b2f8a4c1e9
Create Date: 2026-12-23 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'e8c4a1d7b3f2'
down_revision: Union[str, None] = 'd6b2f8a4c1e9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The column is renamed in place (the unique key follows it); a row flagged "X" before
    # this change (none were loaded) keeps its flag and now means "only in the Бюджет".
    op.alter_column('cost_expenses', 'bonus_only', new_column_name='budget_only')


def downgrade() -> None:
    op.alter_column('cost_expenses', 'budget_only', new_column_name='bonus_only')
