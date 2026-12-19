import uuid
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin


class LicenseActivation(Base, UUIDMixin, TimestampMixin):
    """Every licence key ever activated here. Never deleted: a key listed here belongs to one company for good."""

    __tablename__ = "license_activations"

    # SHA-256 of the signed payload, so re-encoding the same key does not make it look new.
    key_hash: Mapped[str] = mapped_column(sa.String(64), unique=True, nullable=False)
    license_id: Mapped[Optional[str]] = mapped_column(sa.String(64), index=True, nullable=True)
    # Stays (as NULL) if the company is deleted, so its keys do not become usable again.
    company_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("companies.id", ondelete="SET NULL"), index=True, nullable=True
    )
    # When the key was issued (unix seconds, from the key). NULL for keys made before keys carried this.
    issued_at: Mapped[Optional[int]] = mapped_column(sa.BigInteger, nullable=True)
