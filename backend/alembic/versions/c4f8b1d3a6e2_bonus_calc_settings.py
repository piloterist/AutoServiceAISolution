"""bonus_calc_settings: editable parameters of the bonus calculation per tab (Settings -> Raschety bonusov)

Revision ID: c4f8b1d3a6e2
Revises: b3e7a9c2d5f1
Create Date: 2026-12-25 18:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c4f8b1d3a6e2'
down_revision: Union[str, None] = 'b3e7a9c2d5f1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'bonus_calc_settings',
        sa.Column('group_key', sa.String(length=20), primary_key=True, nullable=False),
        sa.Column('config', postgresql.JSONB(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('bonus_calc_settings')
