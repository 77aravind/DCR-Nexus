"""Authentication, session rotation, and audit recording service."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.config import BackendSettings
from backend.core.errors import ConflictError, UnauthorizedError
from backend.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from backend.db.models import AuditLog, User, UserCredential, UserSession
from backend.schemas.auth import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserProfileResponse,
)


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _record_auth_audit(
    db: Session,
    *,
    action: str,
    outcome: str,
    actor_user_id: Optional[uuid.UUID] = None,
    email: Optional[str] = None,
) -> None:
    meta = {"email": email} if email else {}
    db.add(
        AuditLog(
            actor_user_id=actor_user_id,
            action=action,
            resource_type="auth",
            resource_id=str(actor_user_id) if actor_user_id else None,
            outcome=outcome,
            metadata_json=meta,
        )
    )


def _to_profile(user: User) -> UserProfileResponse:
    return UserProfileResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        is_platform_admin=user.is_platform_admin,
        created_at=user.created_at,
    )


def _issue_tokens(
    db: Session,
    *,
    user: User,
    settings: BackendSettings,
    user_agent: Optional[str] = None,
    ip_address: Optional[str] = None,
) -> TokenResponse:
    access_token, expires_in = create_access_token(
        user_id=user.id,
        email=user.email,
        is_platform_admin=user.is_platform_admin,
        settings=settings,
    )
    raw_refresh = generate_refresh_token()
    session = UserSession(
        user_id=user.id,
        refresh_token_hash=hash_refresh_token(raw_refresh),
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days),
        user_agent=user_agent,
        ip_address=ip_address,
    )
    db.add(session)
    db.flush()
    return TokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_in=expires_in,
        user=_to_profile(user),
    )


class AuthService:
    """Handles user registration, login, token refresh, and logout."""

    def register(
        self,
        db: Session,
        payload: RegisterRequest,
        settings: BackendSettings,
        *,
        user_agent: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> TokenResponse:
        normalized_email = payload.email.strip().lower()
        existing = db.execute(select(User).where(User.email == normalized_email)).scalar_one_or_none()
        if existing is not None:
            raise ConflictError("An account with this email already exists.")

        user = User(
            email=normalized_email,
            full_name=payload.full_name.strip(),
            status="active",
            is_platform_admin=False,
        )
        db.add(user)
        db.flush()

        cred = UserCredential(
            user_id=user.id,
            password_hash=hash_password(payload.password),
        )
        db.add(cred)
        _record_auth_audit(
            db,
            action="auth.register",
            outcome="success",
            actor_user_id=user.id,
            email=user.email,
        )
        return _issue_tokens(db, user=user, settings=settings, user_agent=user_agent, ip_address=ip_address)

    def login(
        self,
        db: Session,
        payload: LoginRequest,
        settings: BackendSettings,
        *,
        user_agent: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> TokenResponse:
        normalized_email = payload.email.strip().lower()
        user = db.execute(select(User).where(User.email == normalized_email)).scalar_one_or_none()
        if user is None or user.credential is None or not verify_password(payload.password, user.credential.password_hash):
            _record_auth_audit(
                db,
                action="auth.login",
                outcome="denied",
                actor_user_id=user.id if user else None,
                email=normalized_email,
            )
            db.commit()
            raise UnauthorizedError("Invalid email or password.")

        if user.status != "active":
            _record_auth_audit(
                db,
                action="auth.login",
                outcome="denied",
                actor_user_id=user.id,
                email=normalized_email,
            )
            db.commit()
            raise UnauthorizedError("User account is not active.")

        _record_auth_audit(
            db,
            action="auth.login",
            outcome="success",
            actor_user_id=user.id,
            email=user.email,
        )
        return _issue_tokens(db, user=user, settings=settings, user_agent=user_agent, ip_address=ip_address)

    def refresh(
        self,
        db: Session,
        refresh_token: str,
        settings: BackendSettings,
        *,
        user_agent: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> TokenResponse:
        token_hash = hash_refresh_token(refresh_token)
        session = db.execute(
            select(UserSession).where(UserSession.refresh_token_hash == token_hash)
        ).scalar_one_or_none()

        now = datetime.now(timezone.utc)
        if session is None or session.revoked_at is not None or _ensure_utc(session.expires_at) <= now:
            raise UnauthorizedError("Refresh token is invalid, expired, or revoked.")

        user = db.execute(select(User).where(User.id == session.user_id)).scalar_one_or_none()
        if user is None or user.status != "active":
            raise UnauthorizedError("User account is not active.")

        # Rotate: revoke old session and issue a new one
        session.revoked_at = now
        _record_auth_audit(
            db,
            action="auth.refresh",
            outcome="success",
            actor_user_id=user.id,
        )
        return _issue_tokens(db, user=user, settings=settings, user_agent=user_agent, ip_address=ip_address)

    def logout(self, db: Session, refresh_token: str, actor: Optional[User] = None) -> None:
        token_hash = hash_refresh_token(refresh_token)
        session = db.execute(
            select(UserSession).where(UserSession.refresh_token_hash == token_hash)
        ).scalar_one_or_none()
        if session is not None and session.revoked_at is None:
            session.revoked_at = datetime.now(timezone.utc)
            _record_auth_audit(
                db,
                action="auth.logout",
                outcome="success",
                actor_user_id=actor.id if actor else session.user_id,
            )

    def request_password_reset(self, db: Session, email: str) -> tuple[Optional[str], bool]:
        import os
        import smtplib
        from email.message import EmailMessage
        from backend.api.dependencies import get_settings

        normalized_email = email.strip().lower()
        user = db.execute(select(User).where(User.email == normalized_email)).scalar_one_or_none()
        if user is None or user.status != "active":
            return None, False
        reset_token, _ = create_access_token(
            user_id=user.id,
            email=user.email,
            is_platform_admin=user.is_platform_admin,
            settings=get_settings(),
        )
        _record_auth_audit(
            db,
            action="auth.password_reset_requested",
            outcome="success",
            actor_user_id=user.id,
        )

        smtp_host = os.getenv("SMTP_HOST", "").strip()
        if not smtp_host:
            try:
                from dotenv import load_dotenv
                load_dotenv()
                smtp_host = os.getenv("SMTP_HOST", "").strip()
            except Exception:
                pass
        smtp_user = os.getenv("SMTP_USER", "").strip()
        smtp_pass = os.getenv("SMTP_PASSWORD", "").strip()
        if smtp_host and smtp_user and smtp_pass:
            smtp_port = int(os.getenv("SMTP_PORT", "587"))
            smtp_from = os.getenv("SMTP_FROM", smtp_user).strip()
            frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")
            reset_link = f"{frontend_url}/forgot-password?token={reset_token}"

            msg = EmailMessage()
            msg["Subject"] = "DCR Nexus — Password Reset"
            msg["From"] = smtp_from
            msg["To"] = user.email
            msg.set_content(
                f"Hello {user.full_name},\n\n"
                f"Use the link below to reset your DCR Nexus password (valid for 15 minutes):\n"
                f"{reset_link}\n\n"
                f"Or paste this recovery token directly:\n{reset_token}\n\n"
                f"If you did not request this, you can safely ignore this email."
            )
            with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
                server.starttls()
                server.login(smtp_user, smtp_pass)
                server.send_message(msg)
            return None, True

        return reset_token, False

    def reset_password(self, db: Session, token: str, new_password: str) -> None:
        try:
            payload = decode_token(token)
        except Exception as exc:
            raise InvalidCredentialsError("Invalid or expired password reset token.") from exc

        try:
            user_id = uuid.UUID(str(payload.get("sub")))
        except Exception as exc:
            raise InvalidCredentialsError("Invalid password reset token.") from exc

        user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
        if user is None or user.status != "active":
            raise InvalidCredentialsError("User account not found or inactive.")

        user.password_hash = hash_password(new_password)
        _record_auth_audit(
            db,
            action="auth.password_reset_completed",
            outcome="success",
            actor_user_id=user.id,
        )
