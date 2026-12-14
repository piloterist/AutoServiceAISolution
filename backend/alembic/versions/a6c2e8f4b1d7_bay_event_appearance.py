"""bay_events: отпечаток внешнего вида машины (въезд без номера)

Revision ID: a6c2e8f4b1d7
Revises: f4b8d2e6a1c3
Create Date: 2026-12-14 17:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a6c2e8f4b1d7'
down_revision: Union[str, None] = 'f4b8d2e6a1c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('bay_events', sa.Column('appearance', sa.ARRAY(sa.Float()), nullable=True))


def downgrade() -> None:
    op.drop_column('bay_events', 'appearance')
