"""per-property attendance device keys

Revision ID: 0009_d
Revises: 0009_c
Create Date: 2026-12-19 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0009_d'
down_revision: Union[str, Sequence[str], None] = '0009_c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'attendance_device_keys',
        sa.Column('property_id', sa.Uuid(), nullable=False),
        sa.Column('key_hash', sa.String(length=64), nullable=False),
        sa.Column('label', sa.String(length=100), nullable=True),
        sa.Column('created_by_user_id', sa.Uuid(), nullable=True),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['property_id'], ['properties.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('key_hash'),
    )
    op.create_index(op.f('ix_attendance_device_keys_id'), 'attendance_device_keys', ['id'], unique=False)
    op.create_index(op.f('ix_attendance_device_keys_property_id'), 'attendance_device_keys', ['property_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_attendance_device_keys_property_id'), table_name='attendance_device_keys')
    op.drop_index(op.f('ix_attendance_device_keys_id'), table_name='attendance_device_keys')
    op.drop_table('attendance_device_keys')
