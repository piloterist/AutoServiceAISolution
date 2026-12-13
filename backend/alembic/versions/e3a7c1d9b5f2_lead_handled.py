"""website_leads: кнопка «Обработано» (кто, когда, комментарий)

Revision ID: e3a7c1d9b5f2
Revises: d2f6b8a4c1e7
Create Date: 2026-12-13 12:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e3a7c1d9b5f2'
down_revision: Union[str, None] = 'd2f6b8a4c1e7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('website_leads', sa.Column('handled_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('website_leads', sa.Column('handled_by_name', sa.String(length=255), nullable=True))
    op.add_column('website_leads', sa.Column('handled_comment', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('website_leads', 'handled_comment')
    op.drop_column('website_leads', 'handled_by_name')
    op.drop_column('website_leads', 'handled_at')
