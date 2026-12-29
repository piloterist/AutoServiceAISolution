"""роль Механик с единственной закладкой «ESP Mobile» (/mobile)

Revision ID: f2c6a8d4b1e9
Revises: d4a8c1e6b3f7
Create Date: 2026-12-30 10:00:00.000000
"""
from typing import Sequence, Union

from alembic import op


revision: str = 'f2c6a8d4b1e9'
down_revision: Union[str, None] = 'd4a8c1e6b3f7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Права роли - только закладка /mobile; все остальные флаги выключены (значения по умолчанию).
    op.execute(
        """
        INSERT INTO role_tab_visibility (id, role, visible_tabs)
        SELECT gen_random_uuid(), 'Механик', ARRAY['/mobile']
        WHERE NOT EXISTS (SELECT 1 FROM role_tab_visibility WHERE role = 'Механик')
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM role_tab_visibility WHERE role = 'Механик'")
