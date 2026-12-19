"""stored upload ledger; staged registrations keyed by phone and email

Revision ID: 0009_b
Revises: 0009_a
Create Date: 2026-12-19 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0009_b'
down_revision: Union[str, Sequence[str], None] = '0009_a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'stored_uploads',
        sa.Column('storage_key', sa.String(length=512), nullable=False),
        sa.Column('purpose', sa.String(length=30), nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('owner_user_id', sa.Uuid(), nullable=True),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['owner_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('storage_key'),
    )
    op.create_index(op.f('ix_stored_uploads_id'), 'stored_uploads', ['id'], unique=False)
    op.create_index(op.f('ix_stored_uploads_owner_user_id'), 'stored_uploads', ['owner_user_id'], unique=False)

    # Two people may stage a sign-up for the same phone (only one can own it), so one cannot
    # overwrite the other's. Existing rows are unique by phone, so the new constraint always holds.
    op.drop_index(op.f('ix_pending_resident_registrations_phone'), table_name='pending_resident_registrations')
    op.create_index(op.f('ix_pending_resident_registrations_phone'), 'pending_resident_registrations', ['phone'], unique=False)
    op.create_unique_constraint('uq_pending_registration_phone_email', 'pending_resident_registrations', ['phone', 'email'])


def downgrade() -> None:
    op.drop_constraint('uq_pending_registration_phone_email', 'pending_resident_registrations', type_='unique')
    # Staged sign-ups live 30 minutes; keep the newest per phone so the old unique index fits.
    op.execute(
        "DELETE FROM pending_resident_registrations a USING pending_resident_registrations b "
        "WHERE a.phone = b.phone AND (a.expires_at, a.id) < (b.expires_at, b.id)"
    )
    op.drop_index(op.f('ix_pending_resident_registrations_phone'), table_name='pending_resident_registrations')
    op.create_index(op.f('ix_pending_resident_registrations_phone'), 'pending_resident_registrations', ['phone'], unique=True)
    op.drop_index(op.f('ix_stored_uploads_owner_user_id'), table_name='stored_uploads')
    op.drop_index(op.f('ix_stored_uploads_id'), table_name='stored_uploads')
    op.drop_table('stored_uploads')
