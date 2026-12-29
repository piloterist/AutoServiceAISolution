"""комментарии механика из ESP Mobile

Revision ID: a3d7e1b5c9f2
Revises: f2c6a8d4b1e9
Create Date: 2026-12-30 14:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'a3d7e1b5c9f2'
down_revision: Union[str, None] = 'f2c6a8d4b1e9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'mechanic_comments',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('plate', sa.String(length=20), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('work_order_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('workshop_job_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('occupancy_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('author_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('author_name', sa.String(length=255), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['work_order_id'], ['work_orders.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['workshop_job_id'], ['workshop_jobs.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['occupancy_id'], ['bay_occupancy.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['author_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_mechanic_comments_work_order_id', 'mechanic_comments', ['work_order_id'])
    op.create_index('ix_mechanic_comments_workshop_job_id', 'mechanic_comments', ['workshop_job_id'])
    op.create_index('ix_mechanic_comments_occupancy_id', 'mechanic_comments', ['occupancy_id'])


def downgrade() -> None:
    op.drop_index('ix_mechanic_comments_occupancy_id', table_name='mechanic_comments')
    op.drop_index('ix_mechanic_comments_workshop_job_id', table_name='mechanic_comments')
    op.drop_index('ix_mechanic_comments_work_order_id', table_name='mechanic_comments')
    op.drop_table('mechanic_comments')
