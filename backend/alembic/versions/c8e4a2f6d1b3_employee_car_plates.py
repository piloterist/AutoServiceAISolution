"""employees.car_plates: goshomera avto sotrudnikov (cherez zapyatuyu)

Revision ID: c8e4a2f6d1b3
Revises: b7d3f1a9c5e2
Create Date: 2026-12-15 17:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c8e4a2f6d1b3'
down_revision: Union[str, None] = 'b7d3f1a9c5e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('employees', sa.Column('car_plates', sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column('employees', 'car_plates')
