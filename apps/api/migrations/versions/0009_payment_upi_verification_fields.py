"""add payment upi verification fields

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-13 15:55:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0009"
down_revision: Union[str, Sequence[str], None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("payments", sa.Column("utr_number", sa.String(length=100), nullable=True))
    op.add_column("payments", sa.Column("transaction_screenshot", sa.String(length=512), nullable=True))
    op.add_column(
        "payments",
        sa.Column("verification_status", sa.String(length=50), server_default="PENDING", nullable=False),
    )
    op.add_column("payments", sa.Column("verified_by", sa.Uuid(as_uuid=True), nullable=True))
    op.add_column("payments", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("payments", sa.Column("rejection_reason", sa.Text(), nullable=True))
    op.add_column("payments", sa.Column("notes", sa.Text(), nullable=True))

    op.create_index("ix_payments_utr_number", "payments", ["utr_number"])
    op.create_index("ix_payments_verification_status", "payments", ["verification_status"])
    op.create_index("ix_payments_verified_by", "payments", ["verified_by"])
    op.create_foreign_key(
        "fk_payments_verified_by_users",
        "payments",
        "users",
        ["verified_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_payments_verified_by_users", "payments", type_="foreignkey")
    op.drop_index("ix_payments_verified_by", table_name="payments")
    op.drop_index("ix_payments_verification_status", table_name="payments")
    op.drop_index("ix_payments_utr_number", table_name="payments")
    op.drop_column("payments", "notes")
    op.drop_column("payments", "rejection_reason")
    op.drop_column("payments", "verified_at")
    op.drop_column("payments", "verified_by")
    op.drop_column("payments", "verification_status")
    op.drop_column("payments", "transaction_screenshot")
    op.drop_column("payments", "utr_number")

