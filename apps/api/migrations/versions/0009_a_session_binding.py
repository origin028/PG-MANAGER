"""session ids on refresh/device tokens, per-client OTP attempts

Revision ID: 0009_a
Revises: bd96230cdab9
Create Date: 2026-12-19 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0009_a'
down_revision: Union[str, Sequence[str], None] = 'bd96230cdab9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # All nullable: rows written before this release simply have no session id.
    op.add_column('refresh_tokens', sa.Column('family_id', sa.Uuid(), nullable=True))
    op.create_index(op.f('ix_refresh_tokens_family_id'), 'refresh_tokens', ['family_id'], unique=False)
    op.add_column('device_tokens', sa.Column('session_id', sa.Uuid(), nullable=True))
    op.create_index(op.f('ix_device_tokens_session_id'), 'device_tokens', ['session_id'], unique=False)
    op.add_column('otp_verifications', sa.Column('client_attempts', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('otp_verifications', 'client_attempts')
    op.drop_index(op.f('ix_device_tokens_session_id'), table_name='device_tokens')
    op.drop_column('device_tokens', 'session_id')
    op.drop_index(op.f('ix_refresh_tokens_family_id'), table_name='refresh_tokens')
    op.drop_column('refresh_tokens', 'family_id')
