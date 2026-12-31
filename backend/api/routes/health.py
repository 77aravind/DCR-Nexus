"""Health and readiness endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.api.dependencies import get_dcr_service, get_settings
from backend.core.config import BackendSettings
from backend.schemas.common import HealthResponse, ReadinessResponse
from backend.services.dcr_service import DCRService

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=HealthResponse, summary="Liveness check")
def health(settings: BackendSettings = Depends(get_settings)) -> HealthResponse:
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
    )


@router.get("/health/ready", response_model=ReadinessResponse, summary="Dependency readiness check")
def readiness(service: DCRService = Depends(get_dcr_service)) -> ReadinessResponse:
    deps = service.check_readiness()
    all_ok = all(dep.available for dep in deps.values())
    return ReadinessResponse(
        status="ready" if all_ok else "degraded",
        dependencies=deps,
    )

