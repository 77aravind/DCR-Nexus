"""Authentication routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from backend.api.dependencies import get_current_user, get_settings
from backend.core.config import BackendSettings
from backend.db.models import User
from backend.db.session import get_db
from backend.schemas.auth import (
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
    ResetPasswordResponse,
    TokenResponse,
    UserProfileResponse,
)
from backend.services.auth_service import AuthService, _to_profile

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])
_auth_service = AuthService()


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: BackendSettings = Depends(get_settings),
) -> TokenResponse:
    return _auth_service.register(
        db,
        payload,
        settings,
        user_agent=request.headers.get("User-Agent"),
        ip_address=request.client.host if request.client else None,
    )


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: BackendSettings = Depends(get_settings),
) -> TokenResponse:
    return _auth_service.login(
        db,
        payload,
        settings,
        user_agent=request.headers.get("User-Agent"),
        ip_address=request.client.host if request.client else None,
    )


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    payload: RefreshRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: BackendSettings = Depends(get_settings),
) -> TokenResponse:
    return _auth_service.refresh(
        db,
        payload.refresh_token,
        settings,
        user_agent=request.headers.get("User-Agent"),
        ip_address=request.client.host if request.client else None,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    payload: LogoutRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    _auth_service.logout(db, payload.refresh_token, actor=current_user)


@router.get("/me", response_model=UserProfileResponse)
def me(current_user: User = Depends(get_current_user)) -> UserProfileResponse:
    return _to_profile(current_user)


@router.post("/forgot-password", response_model=ForgotPasswordResponse)
def forgot_password(
    payload: ForgotPasswordRequest,
    db: Session = Depends(get_db),
) -> ForgotPasswordResponse:
    token, email_sent = _auth_service.request_password_reset(db, payload.email)
    msg = (
        "If an active account exists for that email, a password reset link has been sent to your inbox."
        if email_sent
        else "If an active account exists for that email, a password reset token has been generated."
    )
    return ForgotPasswordResponse(message=msg, reset_token=token)


@router.post("/reset-password", response_model=ResetPasswordResponse)
def reset_password(
    payload: ResetPasswordRequest,
    db: Session = Depends(get_db),
) -> ResetPasswordResponse:
    _auth_service.reset_password(db, payload.token, payload.new_password)
    return ResetPasswordResponse(message="Password has been reset successfully. You can now sign in.")
