import uuid
from datetime import datetime
from typing import Optional
import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin


class StoredUpload(Base, UUIDMixin, TimestampMixin):
    """One row per file this database asked storage to keep, written before the file itself.

    It gives every file an owner (for quotas) and lets cleanup delete only files it can prove are
    ours: anything in storage without a row here is never touched.
    """
    __tablename__ = "stored_uploads"

    storage_key: Mapped[str] = mapped_column(sa.String(512), unique=True, nullable=False)
    purpose: Mapped[str] = mapped_column(sa.String(30), nullable=False)  # REGISTRATION, KYC, COMPLAINT_PHOTO, MENU_PHOTO
    size_bytes: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    owner_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Set once the file is gone. The row is kept for a week so that deleting does not reset quotas.
    deleted_at: Mapped[Optional[datetime]] = mapped_column(sa.DateTime(timezone=True), nullable=True)
