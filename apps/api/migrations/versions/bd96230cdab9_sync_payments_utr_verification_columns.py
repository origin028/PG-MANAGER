"""sync_payments_utr_verification_columns

Revision ID: bd96230cdab9
Revises: 0009
Create Date: 2026-12-16 14:24:44.112793

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'bd96230cdab9'
down_revision: Union[str, Sequence[str], None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c['name'] for c in inspector.get_columns('payments')}
    idxs = {i['name'] for i in inspector.get_indexes('payments')}
    fks = {fk['name'] for fk in inspector.get_foreign_keys('payments')}

    if 'utr_number' not in cols:
        op.add_column('payments', sa.Column('utr_number', sa.String(length=100), nullable=True))
    if 'transaction_screenshot' not in cols:
        op.add_column('payments', sa.Column('transaction_screenshot', sa.String(length=512), nullable=True))
    if 'verification_status' not in cols:
        op.add_column('payments', sa.Column('verification_status', sa.String(length=50), nullable=False, server_default='PENDING'))
    if 'verified_by' not in cols:
        op.add_column('payments', sa.Column('verified_by', sa.Uuid(), nullable=True))
    if 'verified_at' not in cols:
        op.add_column('payments', sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True))
    if 'rejection_reason' not in cols:
        op.add_column('payments', sa.Column('rejection_reason', sa.Text(), nullable=True))
    if 'notes' not in cols:
        op.add_column('payments', sa.Column('notes', sa.Text(), nullable=True))

    if 'uq_payments_claimed_utr_active' in idxs:
        op.drop_index(
            op.f('uq_payments_claimed_utr_active'),
            table_name='payments',
            postgresql_where="((claimed_utr IS NOT NULL) AND ((status)::text <> ALL ((ARRAY['FAILED'::character varying, 'CANCELLED'::character varying, 'EXPIRED'::character varying])::text[])))",
        )
    if 'ix_payments_utr_number' not in idxs:
        op.create_index(op.f('ix_payments_utr_number'), 'payments', ['utr_number'], unique=False)
    if 'ix_payments_verification_status' not in idxs:
        op.create_index(op.f('ix_payments_verification_status'), 'payments', ['verification_status'], unique=False)
    if 'ix_payments_verified_by' not in idxs:
        op.create_index(op.f('ix_payments_verified_by'), 'payments', ['verified_by'], unique=False)
    if 'fk_payments_verified_by_users' not in fks:
        op.create_foreign_key('fk_payments_verified_by_users', 'payments', 'users', ['verified_by'], ['id'], ondelete='SET NULL')

    if 'utr_submitted_at' in cols:
        op.drop_column('payments', 'utr_submitted_at')
    if 'claimed_utr' in cols:
        op.drop_column('payments', 'claimed_utr')
    if 'review_note' in cols:
        op.drop_column('payments', 'review_note')


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c['name'] for c in inspector.get_columns('payments')}
    idxs = {i['name'] for i in inspector.get_indexes('payments')}
    fks = {fk['name'] for fk in inspector.get_foreign_keys('payments')}

    if 'review_note' not in cols:
        op.add_column('payments', sa.Column('review_note', sa.VARCHAR(length=500), autoincrement=False, nullable=True))
    if 'claimed_utr' not in cols:
        op.add_column('payments', sa.Column('claimed_utr', sa.VARCHAR(length=35), autoincrement=False, nullable=True))
    if 'utr_submitted_at' not in cols:
        op.add_column('payments', sa.Column('utr_submitted_at', postgresql.TIMESTAMP(timezone=True), autoincrement=False, nullable=True))
    if 'fk_payments_verified_by_users' in fks:
        op.drop_constraint('fk_payments_verified_by_users', 'payments', type_='foreignkey')
    if 'ix_payments_verified_by' in idxs:
        op.drop_index(op.f('ix_payments_verified_by'), table_name='payments')
    if 'ix_payments_verification_status' in idxs:
        op.drop_index(op.f('ix_payments_verification_status'), table_name='payments')
    if 'ix_payments_utr_number' in idxs:
        op.drop_index(op.f('ix_payments_utr_number'), table_name='payments')
    if 'uq_payments_claimed_utr_active' not in idxs:
        op.create_index(
            op.f('uq_payments_claimed_utr_active'),
            'payments',
            ['claimed_utr'],
            unique=True,
            postgresql_where="((claimed_utr IS NOT NULL) AND ((status)::text <> ALL ((ARRAY['FAILED'::character varying, 'CANCELLED'::character varying, 'EXPIRED'::character varying])::text[])))",
        )
    for col in ('notes', 'rejection_reason', 'verified_at', 'verified_by', 'verification_status', 'transaction_screenshot', 'utr_number'):
        if col in cols:
            op.drop_column('payments', col)
