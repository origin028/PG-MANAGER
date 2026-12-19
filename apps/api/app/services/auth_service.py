import hashlib
import uuid
from datetime import datetime, timezone
from typing import Optional, Tuple
import sqlalchemy as sa
from sqlalchemy.orm import Session
import jwt

from app.core.config import settings
from app.core.exceptions import (
    AccountPendingApprovalError,
    AccountRejectedError,
    AuthenticationError,
    PGException,
    PermissionDeniedError,
    TooManyRequestsError,
    ValidationError,
)
from app.core.password_policy import ensure_staff_password
from app.core.rate_limit import clear_failures, ip_bucket, lockout_seconds_remaining, record_failure
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_password_hash,
    verify_password,
)
from app.models.device_token import DeviceToken
from app.models.user import RefreshToken, User
from app.repositories.property_repository import PropertyRepository
from app.repositories.user_repository import UserRepository, canonical_identifier
from app.schemas.auth import TokenResponse
from app.schemas.property import PropertySummary
from app.schemas.user import RoleRead, UserProfile
from app.services.audit_service import record_audit_log
from app.services.password_links import STAFF_ROLES


_DUMMY_HASH = get_password_hash("not-a-real-password")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def refresh_session_key(token: str) -> Optional[str]:
    """Which sign-in a validly signed refresh token belongs to, for rate limiting; None for junk."""
    try:
        payload = decode_token(token)
    except jwt.PyJWTError:
        return None
    return str(payload.get("sid") or payload["sub"]) if payload.get("type") == "refresh" else None


def revoke_all_sessions(db: Session, user_id: uuid.UUID, keep_session_id: Optional[uuid.UUID] = None) -> None:
    """Signs a user out everywhere: refresh tokens, the access tokens tied to them, and phone alerts.

    Call it whenever a credential changes. Does not commit; the caller commits it together with the
    new credential. ``keep_session_id`` spares one sign-in (the person changing their own password).
    """
    # Serialises with refresh() and login, which take the same lock, so none can add a session mid-way.
    db.execute(sa.select(User.id).where(User.id == user_id).with_for_update())
    sessions = sa.update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.is_revoked.is_(False))
    devices = sa.update(DeviceToken).where(DeviceToken.user_id == user_id, DeviceToken.is_active.is_(True))
    if keep_session_id:
        sessions = sessions.where(sa.or_(RefreshToken.family_id.is_(None), RefreshToken.family_id != keep_session_id))
        devices = devices.where(sa.or_(DeviceToken.session_id.is_(None), DeviceToken.session_id != keep_session_id))
    db.execute(sessions.values(is_revoked=True))
    db.execute(devices.values(is_active=False))


def ensure_resident_approved(user: User) -> None:
    """Every way of getting a session (password, OTP, refresh) applies the same approval gate."""
    if user.role.name != "RESIDENT":
        return
    resident = user.resident_profile
    states = {user.approval_status, resident.status if resident else None}
    if states & {"PENDING_APPROVAL", "PENDING"}:
        raise AccountPendingApprovalError()
    if "REJECTED" in states:
        raise AccountRejectedError()


class AuthService:
    def __init__(self, db: Session):
        self.db = db
        self.user_repo = UserRepository(db)
        self.prop_repo = PropertyRepository(db)

    def authenticate_user(self, identifier: str, password: str, ip_address: Optional[str] = None) -> User:
        user = self.user_repo.get_by_identifier(identifier)
        # Count by account, so every spelling of a phone (and the email) shares one budget. Wrong
        # guesses lock out the address making them; only the far higher ceiling affects everyone.
        account_key = f"login:{user.id if user else canonical_identifier(identifier)}"
        client_key = f"{account_key}|{ip_bucket(ip_address)}"
        if settings.RATE_LIMIT_ENABLED:
            wait = lockout_seconds_remaining(client_key) or lockout_seconds_remaining(
                account_key, settings.LOGIN_MAX_ATTEMPTS_PER_ACCOUNT
            )
            if wait:
                raise PGException(
                    status_code=429,
                    message=f"Too many failed attempts. Try again in {max(1, wait // 60)} minute(s).",
                    code="ACCOUNT_LOCKED",
                    details={"retry_after_seconds": wait},
                )
        # Always run a password check so response time does not reveal whether the account exists.
        hash_to_check = user.password_hash if user else _DUMMY_HASH
        password_ok = verify_password(password, hash_to_check)
        if user and password_ok:
            # Hold the row until the session is stored, and re-check: the password may just have been changed.
            self.db.refresh(user, with_for_update=True)
            password_ok = user.password_hash == hash_to_check
        if not user or not password_ok:
            record_failure(client_key)
            record_failure(account_key)
            raise AuthenticationError("Invalid email/phone or password.")
        if not user.is_active:
            raise AuthenticationError("Account is inactive. Please contact the administrator.")
        clear_failures(client_key)
        return user

    def validate_client_access(self, user: User, client_type: str) -> None:
        normalized = client_type.strip().lower()
        if normalized in ["admin_web", "admin_mobile"]:
            if user.role.name == "RESIDENT":
                raise PermissionDeniedError(
                    "Residents cannot access the Admin panel. Please log in via the Resident mobile application."
                )
        elif normalized == "resident_mobile":
            if user.role.name != "RESIDENT":
                raise PermissionDeniedError(
                    "Administrative accounts must log in via the Admin portal."
                )
        else:
            raise ValidationError(f"Invalid client_type '{client_type}'.")

    def build_user_profile(self, user: User) -> UserProfile:
        props = self.prop_repo.list_accessible_properties(user)
        summaries = [
            PropertySummary(
                id=p.id,
                name=p.name,
                code=p.code,
                property_type=p.property_type,
                city=p.city,
                is_active=p.is_active,
            )
            for p in props
        ]
        return UserProfile(
            id=user.id,
            company_id=user.company_id,
            full_name=user.full_name,
            email=user.email,
            phone=user.phone,
            role=RoleRead.model_validate(user.role),
            allowed_properties=summaries,
            is_active=user.is_active,
            is_verified=user.is_verified,
            approval_status=getattr(user, "approval_status", "APPROVED"),
            avatar_url=user.avatar_url,
            last_login_at=user.last_login_at,
            created_at=user.created_at,
        )

    def _add_session(
        self, user: User, client_type: str, device_info: Optional[str] = None, session_id: Optional[uuid.UUID] = None
    ) -> Tuple[str, str]:
        """Creates an access/refresh pair bound to one sign-in. Does not commit."""
        session_id = session_id or uuid.uuid4()
        props = self.prop_repo.list_accessible_properties(user)
        access_token = create_access_token(
            subject=str(user.id),
            claims={
                "role": user.role.name,
                "company_id": str(user.company_id),
                "allowed_properties": ["*"] if user.role.name == "SUPER_ADMIN" else [str(p.id) for p in props],
                "client_type": client_type,
                "sid": str(session_id),
            },
        )
        refresh_token = create_refresh_token(
            subject=str(user.id), claims={"client_type": client_type, "sid": str(session_id)}
        )
        self.db.add(
            RefreshToken(
                user_id=user.id,
                family_id=session_id,
                token_hash=hash_token(refresh_token),
                client_type=client_type,
                device_info=device_info,
                expires_at=datetime.fromtimestamp(decode_token(refresh_token)["exp"], tz=timezone.utc),
                is_revoked=False,
            )
        )
        return access_token, refresh_token

    def login(
        self,
        identifier: str,
        password: str,
        client_type: str = "admin_web",
        device_info: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> TokenResponse:
        user = self.authenticate_user(identifier, password, ip_address)
        self.validate_client_access(user, client_type)
        ensure_resident_approved(user)
        if user.role.name == "KITCHEN":
            from app.services.kitchen_access import require_kitchen_enabled

            require_kitchen_enabled(self.db, user.company_id)

        user.last_login_at = datetime.now(timezone.utc)
        access_token, refresh_token = self._add_session(user, client_type, device_info)
        self.db.commit()

        record_audit_log(
            db=self.db,
            action="AUTH_LOGIN",
            resource_type="auth",
            user_id=user.id,
            user_email=user.email,
            user_role=user.role.name,
            company_id=user.company_id,
            resource_id=str(user.id),
            details={"client_type": client_type, "device_info": device_info},
            ip_address=ip_address,
            user_agent=user_agent,
        )

        profile = self.build_user_profile(user)
        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer",
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            user=profile,
        )

    def issue_tokens_for_admin(
        self,
        user: User,
        client_type: str = "admin_web",
        device_info: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> TokenResponse:
        """Issues authentication tokens for an admin user authenticated via 2FA Super Key."""
        self.validate_client_access(user, client_type)

        user.last_login_at = datetime.now(timezone.utc)
        access_token, refresh_token = self._add_session(user, client_type, device_info)
        self.db.commit()

        record_audit_log(
            db=self.db,
            action="AUTH_ADMIN_2FA_LOGIN",
            resource_type="auth",
            user_id=user.id,
            user_email=user.email,
            user_role=user.role.name,
            company_id=user.company_id,
            resource_id=str(user.id),
            details={"client_type": client_type, "auth_method": "SUPER_KEY_2FA"},
            ip_address=ip_address,
            user_agent=user_agent,
        )

        profile = self.build_user_profile(user)
        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer",
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            user=profile,
        )

    def issue_tokens_for_resident(
        self,
        user: User,
        client_type: str = "resident_mobile",
        device_info: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> TokenResponse:
        """Issues authentication tokens for a resident authenticated via OTP without password."""
        self.validate_client_access(user, client_type)

        ensure_resident_approved(user)
        if not user.is_active:
            raise PermissionDeniedError("Resident account is inactive. Please contact PG administrator.")

        user.last_login_at = datetime.now(timezone.utc)
        access_token, refresh_token = self._add_session(user, client_type, device_info)
        self.db.commit()

        record_audit_log(
            db=self.db,
            action="AUTH_RESIDENT_LOGIN_OTP",
            resource_type="auth",
            user_id=user.id,
            user_email=user.email,
            user_role=user.role.name,
            company_id=user.company_id,
            resource_id=str(user.id),
            details={"client_type": client_type, "device_info": device_info, "method": "email_otp"},
            ip_address=ip_address,
            user_agent=user_agent,
        )

        profile = self.build_user_profile(user)
        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer",
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            user=profile,
        )

    def refresh(self, refresh_token_str: str, client_type: Optional[str] = None) -> TokenResponse:
        """Rotates the refresh token. Replaying an already-used token revokes every session."""
        try:
            payload = decode_token(refresh_token_str)
        except jwt.PyJWTError:
            raise AuthenticationError("Invalid or expired refresh token.")

        if payload.get("type") != "refresh":
            raise AuthenticationError("Invalid token type. Refresh token required.")

        try:
            user_id = uuid.UUID(payload.get("sub", ""))
        except ValueError:
            raise AuthenticationError("Invalid token subject.")

        # Same lock as revoke_all_sessions(): a password change cannot slip between the check and the rotation.
        self.db.execute(sa.select(User.id).where(User.id == user_id).with_for_update())
        db_token = self.user_repo.get_refresh_token(user_id, hash_token(refresh_token_str))
        if not db_token:
            raise AuthenticationError("Refresh token has been revoked or is invalid.")
        if db_token.is_revoked:
            # Reuse of a rotated token while its sign-in is still alive: assume theft, kill all sessions. A device
            # whose sign-in was ended (sign-out, password change) is just refused: it must not sign out the others.
            if db_token.family_id is None or self.user_repo.is_session_active(user_id, db_token.family_id):
                self.user_repo.revoke_all_refresh_tokens(user_id)
            raise AuthenticationError("Refresh token reuse detected. Please sign in again.")

        user = self.user_repo.get_by_id(user_id)
        if not user or not user.is_active:
            raise AuthenticationError("User is inactive or no longer exists.")

        resolved_client = client_type or db_token.client_type
        self.validate_client_access(user, resolved_client)
        ensure_resident_approved(user)

        db_token.is_revoked = True
        new_access_token, new_refresh_token = self._add_session(
            user, resolved_client, db_token.device_info, db_token.family_id
        )
        self.db.commit()

        return TokenResponse(
            access_token=new_access_token,
            refresh_token=new_refresh_token,
            token_type="bearer",
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            user=self.build_user_profile(user),
        )

    def logout(self, user: User, refresh_token_str: str, ip_address: Optional[str] = None, user_agent: Optional[str] = None, session_id: Optional[uuid.UUID] = None, device_token: Optional[str] = None) -> None:
        token = self.user_repo.get_refresh_token(user.id, hash_token(refresh_token_str))
        ended = {s for s in (session_id, token.family_id if token else None) if s}
        if token:
            token.is_revoked = True
        if ended:
            self.db.execute(
                sa.update(RefreshToken)
                .where(RefreshToken.user_id == user.id, RefreshToken.family_id.in_(ended))
                .values(is_revoked=True)
            )
        # Stop alerts to this phone. Phones registered before sessions had ids cannot be matched to a
        # sign-in, so those stop too; the app registers again the next time it opens.
        phones = [DeviceToken.session_id.is_(None), DeviceToken.session_id.in_(ended)]
        if device_token:
            phones.append(DeviceToken.device_token == device_token)
        self.db.execute(
            sa.update(DeviceToken).where(DeviceToken.user_id == user.id, sa.or_(*phones)).values(is_active=False)
        )
        self.db.commit()
        record_audit_log(
            db=self.db,
            action="AUTH_LOGOUT",
            resource_type="auth",
            user_id=user.id,
            user_email=user.email,
            user_role=user.role.name,
            company_id=user.company_id,
            resource_id=str(user.id),
            details={"logout_time": datetime.now(timezone.utc).isoformat()},
            ip_address=ip_address,
            user_agent=user_agent,
        )

    def change_password(self, user: User, current_password: str, new_password: str, ip_address: Optional[str] = None, user_agent: Optional[str] = None, current_session_id: Optional[uuid.UUID] = None) -> None:
        lock_key = f"password:{user.id}"
        wait = lockout_seconds_remaining(lock_key) if settings.RATE_LIMIT_ENABLED else 0
        if wait:
            raise TooManyRequestsError(f"Too many failed attempts. Try again in {max(1, wait // 60)} minute(s).")
        if not verify_password(current_password, user.password_hash):
            record_failure(lock_key)
            raise AuthenticationError("Incorrect current password.")
        if current_password == new_password:
            raise ValidationError("New password cannot be identical to current password.")
        if user.role.name in STAFF_ROLES:
            ensure_staff_password(new_password, (user.full_name, user.email, user.phone))

        user.password_hash = get_password_hash(new_password)
        # Every other device is signed out; the one making the change stays signed in.
        revoke_all_sessions(self.db, user.id, keep_session_id=current_session_id)
        self.db.commit()

        record_audit_log(
            db=self.db,
            action="AUTH_PASSWORD_CHANGE",
            resource_type="user",
            user_id=user.id,
            user_email=user.email,
            user_role=user.role.name,
            company_id=user.company_id,
            resource_id=str(user.id),
            details={"status": "password_changed"},
            ip_address=ip_address,
            user_agent=user_agent,
        )
