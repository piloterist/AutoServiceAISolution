"""telephony_calls: «Целевой» звонок (is_target, is_target_manual)

Revision ID: c1e5a9d3b7f4
Revises: a7c3e9d1f5b2
Create Date: 2026-12-08 17:00:00.000000

В конверсию попадают только звонки с галкой «Целевой». Чтобы не менять уже посчитанную историю,
галка выставляется по прежнему правилу: настоящий разговор (от 5 с) с определённой темой либо
дольше 20 секунд.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c1e5a9d3b7f4'
down_revision: Union[str, None] = 'a7c3e9d1f5b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'telephony_calls',
        sa.Column('is_target', sa.Boolean(), server_default='false', nullable=False),
    )
    op.add_column(
        'telephony_calls',
        sa.Column('is_target_manual', sa.Boolean(), server_default='false', nullable=False),
    )
    op.execute(
        """
        UPDATE telephony_calls
        SET is_target = true
        WHERE talk_sec >= 5
          AND (
            (topic_tag IS NOT NULL AND topic_tag <> 'Тема не определена')
            OR talk_sec > 20
          )
        """
    )


def downgrade() -> None:
    op.drop_column('telephony_calls', 'is_target_manual')
    op.drop_column('telephony_calls', 'is_target')
