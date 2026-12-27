"""role_tab_visibility.video_archive (Admin, Director) + video_clips: сохранённые клипы видеоархива

Revision ID: a7c2e5b9d1f4
Revises: e6b1d4a8c2f5
Create Date: 2026-12-27 18:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'a7c2e5b9d1f4'
down_revision: Union[str, None] = 'e6b1d4a8c2f5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'role_tab_visibility',
        sa.Column('video_archive', sa.Boolean(), server_default='false', nullable=False),
    )
    op.execute("UPDATE role_tab_visibility SET video_archive = true WHERE role IN ('Админ', 'Директор')")
    op.create_table(
        'video_clips',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('bay_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('bays.id', ondelete='CASCADE'), nullable=False),
        sa.Column('camera_code', sa.String(50), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('ended_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('status', sa.String(10), server_default='pending', nullable=False),
        sa.Column('size_bytes', sa.BigInteger(), nullable=True),
        sa.Column('error', sa.String(300), nullable=True),
        sa.Column('created_by_name', sa.String(255), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_video_clips_bay_id', 'video_clips', ['bay_id'])


def downgrade() -> None:
    op.drop_index('ix_video_clips_bay_id', table_name='video_clips')
    op.drop_table('video_clips')
    op.drop_column('role_tab_visibility', 'video_archive')
