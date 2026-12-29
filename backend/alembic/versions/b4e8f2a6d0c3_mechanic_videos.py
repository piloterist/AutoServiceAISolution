"""видео механика из ESP Mobile

Revision ID: b4e8f2a6d0c3
Revises: a3d7e1b5c9f2
Create Date: 2026-12-30 18:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'b4e8f2a6d0c3'
down_revision: Union[str, None] = 'a3d7e1b5c9f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'mechanic_videos',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('plate', sa.String(length=20), nullable=False),
        sa.Column('work_order_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('workshop_job_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('occupancy_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('author_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('author_name', sa.String(length=255), nullable=False),
        sa.Column('seconds', sa.Integer(), nullable=False),
        sa.Column('size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('mime_type', sa.String(length=50), nullable=False),
        sa.Column('disk_path', sa.String(length=300), nullable=False),
        sa.Column('thumb_path', sa.String(length=300), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['work_order_id'], ['work_orders.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['workshop_job_id'], ['workshop_jobs.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['occupancy_id'], ['bay_occupancy.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['author_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_mechanic_videos_work_order_id', 'mechanic_videos', ['work_order_id'])
    op.create_index('ix_mechanic_videos_workshop_job_id', 'mechanic_videos', ['workshop_job_id'])
    op.create_index('ix_mechanic_videos_occupancy_id', 'mechanic_videos', ['occupancy_id'])


def downgrade() -> None:
    op.drop_index('ix_mechanic_videos_occupancy_id', table_name='mechanic_videos')
    op.drop_index('ix_mechanic_videos_workshop_job_id', table_name='mechanic_videos')
    op.drop_index('ix_mechanic_videos_work_order_id', table_name='mechanic_videos')
    op.drop_table('mechanic_videos')
