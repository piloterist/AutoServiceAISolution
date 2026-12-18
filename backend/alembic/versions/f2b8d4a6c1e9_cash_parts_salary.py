"""cash_entries: is_parts, is_salary, salary_employee (zapchasti / zarplata v Raskhode NAL)

Revision ID: f2b8d4a6c1e9
Revises: e1a7c3d9b5f2
Create Date: 2026-12-18 14:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'f2b8d4a6c1e9'
down_revision: Union[str, None] = 'e1a7c3d9b5f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('cash_entries', sa.Column('is_parts', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('cash_entries', sa.Column('is_salary', sa.Boolean(), server_default='false', nullable=False))
    op.add_column(
        'cash_entries',
        sa.Column(
            'salary_employee_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('employees.id', ondelete='SET NULL'),
            nullable=True,
        ),
    )
    op.add_column('cash_entries', sa.Column('salary_employee_name', sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column('cash_entries', 'salary_employee_name')
    op.drop_column('cash_entries', 'salary_employee_id')
    op.drop_column('cash_entries', 'is_salary')
    op.drop_column('cash_entries', 'is_parts')
