"""plate_label_frames: kadry dlya razmetki nomerov (obuchenie detektora)

Revision ID: d9f5b3a7c1e4
Revises: c8e4a2f6d1b3
Create Date: 2026-12-16 21:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'd9f5b3a7c1e4'
down_revision: Union[str, None] = 'c8e4a2f6d1b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'plate_label_frames',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('event_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('bay_events.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('bay_name', sa.String(length=100), nullable=False),
        sa.Column('camera_code', sa.String(length=50), nullable=True),
        sa.Column('captured_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('reason', sa.String(length=20), nullable=False, server_default='hard'),
        sa.Column('auto_box', postgresql.ARRAY(sa.Float()), nullable=True),
        sa.Column('auto_conf', sa.Float(), nullable=True),
        sa.Column('label_box', postgresql.ARRAY(sa.Float()), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='pending'),
        sa.Column('labeled_by', sa.String(length=255), nullable=True),
        sa.Column('labeled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('plate_label_frames')
