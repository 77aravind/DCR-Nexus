"""FastAPI dependency providers."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.config import BackendSettings, get_backend_settings
from backend.core.errors import UnauthorizedError
from backend.core.security import decode_access_token
from backend.db.models import User
from backend.db.session import get_db
from backend.services.dcr_service import DCRService
from backend.services.tenant_dcr_registry import TenantDCRRegistry

_bearer_scheme = HTTPBearer(auto_error=False)
_default_tenant_registry: Optional[TenantDCRRegistry] = None


def get_default_tenant_registry() -> TenantDCRRegistry:
    global _default_tenant_registry
    if _default_tenant_registry is None:
        _default_tenant_registry = TenantDCRRegistry()
    return _default_tenant_registry


def set_default_tenant_registry(registry: Optional[TenantDCRRegistry]) -> None:
    global _default_tenant_registry
    _default_tenant_registry = registry


def get_settings() -> BackendSettings:
    return get_backend_settings()


def get_dcr_service(request: Request) -> DCRService:
    """Return the application-scoped DCRService instance."""
    service = getattr(request.app.state, "dcr_service", None)
    if service is None:
        service = DCRService()
        request.app.state.dcr_service = service
    return service


def get_tenant_dcr_registry(request: Request) -> TenantDCRRegistry:
    """Return the application-scoped TenantDCRRegistry instance."""
    registry = getattr(request.app.state, "tenant_dcr_registry", None)
    if registry is None:
        registry = get_default_tenant_registry()
        request.app.state.tenant_dcr_registry = registry
    return registry


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
    settings: BackendSettings = Depends(get_settings),
) -> User:
    """Authenticate the caller via Bearer JWT and validate active account status."""
    if credentials is None or not credentials.credentials:
        raise UnauthorizedError("Authentication credentials were not provided.")

    payload = decode_access_token(credentials.credentials, settings)
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise UnauthorizedError("Invalid user identifier in token.") from exc

    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None or user.status != "active":
        raise UnauthorizedError("User account is missing or inactive.")
    return user
