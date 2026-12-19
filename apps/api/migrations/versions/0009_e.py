"""licence activations: one company per licence key

Revision ID: 0009_e
Revises: 0009_d
Create Date: 2026-12-19 12:00:00

"""
import base64
import hashlib
import json
import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0009_e'
down_revision: Union[str, Sequence[str], None] = '0009_d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    table = op.create_table(
        'license_activations',
        sa.Column('key_hash', sa.String(length=64), nullable=False),
        sa.Column('license_id', sa.String(length=64), nullable=True),
        sa.Column('company_id', sa.Uuid(), nullable=True),
        sa.Column('issued_at', sa.BigInteger(), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('key_hash'),
    )
    op.create_index(op.f('ix_license_activations_id'), 'license_activations', ['id'], unique=False)
    op.create_index(op.f('ix_license_activations_license_id'), 'license_activations', ['license_id'], unique=False)
    op.create_index(op.f('ix_license_activations_company_id'), 'license_activations', ['company_id'], unique=False)

    # Keys already in use belong to the company using them. If one key was shared, the first company to activate it
    # gets it; the others keep the licence they have now, but cannot activate that key as a new one.
    rows = op.get_bind().execute(sa.text(
        "SELECT id, license_key FROM companies WHERE license_key IS NOT NULL ORDER BY license_activated_at NULLS LAST, id"
    )).all()
    seen = set()
    for company_id, key in rows:
        try:
            body_b64 = key.strip().split('.')[1]
            body = base64.urlsafe_b64decode(body_b64 + '=' * (-len(body_b64) % 4))
            license_id = str(json.loads(body).get('lid') or '')[:64] or None
        except (ValueError, IndexError, AttributeError):
            continue  # not a readable key, so it could never be activated again anyway
        key_hash = hashlib.sha256(body).hexdigest()
        if key_hash not in seen:
            seen.add(key_hash)
            op.bulk_insert(table, [{
                'id': uuid.uuid4(), 'key_hash': key_hash, 'license_id': license_id, 'company_id': company_id,
            }])


def downgrade() -> None:
    op.drop_table('license_activations')
