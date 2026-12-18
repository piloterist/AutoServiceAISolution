"""role_tab_visibility.video_jobs_manage: pravo udalyat zapisi videokontrolya i menyat v nih post/vremya

Revision ID: e1a7c3d9b5f2
Revises: d9f5b3a7c1e4
Create Date: 2026-12-18 10:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e1a7c3d9b5f2'
down_revision: Union[str, None] = 'd9f5b3a7c1e4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'role_tab_visibility',
        sa.Column('video_jobs_manage', sa.Boolean(), server_default='false', nullable=False),
    )
    op.execute(
        "UPDATE role_tab_visibility SET video_jobs_manage = true "
        "WHERE role IN ('Админ', 'Управляющий')"
    )


def downgrade() -> None:
    op.drop_column('role_tab_visibility', 'video_jobs_manage')
