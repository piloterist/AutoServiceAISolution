"""bonus_calculations.details: structured form values and the frozen Prilyabnost sheet of a version

Revision ID: b3e7a9c2d5f1
Revises: a2d6f8b1c4e7
Create Date: 2026-12-25 17:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b3e7a9c2d5f1'
down_revision: Union[str, None] = 'a2d6f8b1c4e7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('bonus_calculations', sa.Column('details', postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column('bonus_calculations', 'details')
