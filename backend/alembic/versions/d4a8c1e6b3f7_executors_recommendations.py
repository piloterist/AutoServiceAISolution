"""исполнители строк работ ЗН, рекомендации по автомобилю, ключ строки работ

Revision ID: d4a8c1e6b3f7
Revises: a7c2e5b9d1f4
Create Date: 2026-12-29 18:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'd4a8c1e6b3f7'
down_revision: Union[str, None] = 'e5b9d2c7a4f8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('work_order_labor_lines', sa.Column('line_key', sa.String(64), nullable=True))
    op.create_table(
        'work_order_executors',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('work_order_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('work_orders.id', ondelete='CASCADE'), nullable=False),
        sa.Column('line_key', sa.String(64), nullable=True),
        sa.Column('employee_name', sa.String(255), nullable=True),
        sa.Column('workshop_name', sa.String(150), nullable=True),
        sa.Column('percent', sa.Numeric(7, 2), nullable=True),
    )
    op.create_index('ix_work_order_executors_work_order_id', 'work_order_executors', ['work_order_id'])
    op.create_table(
        'car_recommendations',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('car_key', sa.String(32), nullable=False),
        sa.Column('vehicle_description', sa.String(500), nullable=True),
        sa.Column('item_name', sa.String(500), nullable=True),
        sa.Column('comment', sa.Text(), nullable=True),
        sa.Column('item_kind', sa.String(16), nullable=True),
        sa.Column('quantity', sa.Numeric(14, 3), nullable=True),
        sa.Column('amount', sa.Numeric(14, 2), nullable=True),
        sa.Column('damage', sa.Numeric(14, 2), nullable=True),
        sa.Column('criticality', sa.String(100), nullable=True),
        sa.Column('period', sa.Date(), nullable=False),
        sa.Column('actual_until', sa.Date(), nullable=True),
        sa.Column('done', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('done_date', sa.DateTime(timezone=True), nullable=True),
        sa.Column('refusal_reason', sa.String(200), nullable=True),
        sa.Column('author', sa.String(255), nullable=True),
        sa.Column('executor', sa.String(255), nullable=True),
        sa.Column('work_order_number', sa.String(64), nullable=True),
        sa.Column('source_key', sa.String(128), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_car_recommendations_car_key', 'car_recommendations', ['car_key'])
    op.create_index('ix_car_recommendations_car_key_period', 'car_recommendations', ['car_key', 'period'])


def downgrade() -> None:
    op.drop_table('car_recommendations')
    op.drop_table('work_order_executors')
    op.drop_column('work_order_labor_lines', 'line_key')
