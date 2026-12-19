import re
import uuid
from typing import List, Optional, Tuple
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models.user import User, RefreshToken, UserPropertyAccess
from app.core.security import clean_identifier
from app.models.role import Role


def canonical_identifier(identifier: str) -> str:
    """The one spelling of a login name: lower-cased email/username, or the bare 10-digit phone."""
    cleaned = clean_identifier(identifier).lower()
    if re.fullmatch(r"[0-9+\-\s().]+", cleaned):
        from app.core.exceptions import BadRequestError
        from app.services.otp_service import normalize_phone

        try:
            return normalize_phone(cleaned)
        except BadRequestError:
            pass
    return cleaned


class UserRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_by_id(self, user_id: uuid.UUID) -> Optional[User]:
        return self.db.get(User, user_id)

    def get_by_email(self, email: str) -> Optional[User]:
        return self.db.scalar(sa.select(User).where(sa.func.lower(User.email) == email.lower()))

    def get_by_email_exclude_user(self, email: str, exclude_user_id: uuid.UUID) -> Optional[User]:
        return self.db.scalar(
            sa.select(User).where(
                sa.func.lower(User.email) == email.strip().lower(),
                User.id != exclude_user_id,
            )
        )

    def get_by_phone(self, phone: str) -> Optional[User]:
        return self.db.scalar(sa.select(User).where(User.phone == phone))

    def get_by_identifier(self, identifier: str) -> Optional[User]:
        """Finds the one account a login name belongs to.

        Lookups run from most to least authoritative and stop at the first match, so a row that
        merely looks like someone else's email or phone can never shadow the real owner.
        """
        name = canonical_identifier(identifier)
        if not name:
            return None
        by_username = sa.func.lower(User.email) == name
        if "@" in name:
            lookups = [by_username]
        else:
            # Last: numbers saved before they were normalised, in the spelling typed or a common one.
            spellings = {identifier.strip(), f"+91{name}", f"91{name}", f"0{name}"}
            lookups = [User.phone == name, by_username, User.phone.in_(spellings)]
        for condition in lookups:
            user = self.db.scalar(sa.select(User).where(condition).order_by(User.created_at, User.id).limit(1))
            if user:
                return user
        return None

    def is_phone_taken(self, phone: str, exclude_user_id: uuid.UUID) -> bool:
        """True if another account signs in with this (normalised) number, as phone or as username."""
        return self.db.scalar(
            sa.select(User.id)
            .where(
                sa.or_(
                    User.phone.in_([phone, f"+91{phone}", f"91{phone}", f"0{phone}"]),
                    sa.func.lower(User.email) == phone,
                ),
                User.id != exclude_user_id,
            )
            .limit(1)
        ) is not None

    def list_users(
        self,
        company_id: uuid.UUID,
        role_name: Optional[str] = None,
        is_active: Optional[bool] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[User], int]:
        query = sa.select(User).where(User.company_id == company_id)
        if role_name:
            query = query.join(Role).where(Role.name == role_name)
        if is_active is not None:
            query = query.where(User.is_active == is_active)

        total = self.db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
        offset = (page - 1) * page_size
        users = list(self.db.scalars(query.order_by(User.created_at.desc()).offset(offset).limit(page_size)).all())
        return users, total

    def get_refresh_token(self, user_id: uuid.UUID, token_hash: str) -> Optional[RefreshToken]:
        return self.db.scalar(
            sa.select(RefreshToken).where(
                RefreshToken.user_id == user_id,
                RefreshToken.token_hash == token_hash,
            )
        )

    def revoke_all_refresh_tokens(self, user_id: uuid.UUID) -> None:
        from app.services.auth_service import revoke_all_sessions

        revoke_all_sessions(self.db, user_id)
        self.db.commit()

    def is_session_active(self, user_id: uuid.UUID, session_id: uuid.UUID) -> bool:
        return self.db.scalar(
            sa.select(RefreshToken.id)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.family_id == session_id,
                RefreshToken.is_revoked.is_(False),
            )
            .limit(1)
        ) is not None
