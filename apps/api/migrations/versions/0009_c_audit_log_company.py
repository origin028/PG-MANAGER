"""fill in the missing company on old audit rows

Revision ID: 0009_c
Revises: 0009_b
Create Date: 2026-12-19 10:00:00

"""
from typing import Sequence, Union

from alembic import op


revision: str = '0009_c'
down_revision: Union[str, Sequence[str], None] = '0009_b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Owners only see rows carrying their company. A property or user never changes company,
    # so both sources are certain; rows with neither stay NULL.
    op.execute(
        "UPDATE audit_logs SET company_id = properties.company_id FROM properties "
        "WHERE audit_logs.company_id IS NULL AND audit_logs.property_id = properties.id"
    )
    op.execute(
        "UPDATE audit_logs SET company_id = users.company_id FROM users "
        "WHERE audit_logs.company_id IS NULL AND audit_logs.property_id IS NULL AND audit_logs.user_id = users.id"
    )


def downgrade() -> None:
    # The filled-in values are correct either way and cannot be told apart from the rest.
    pass
