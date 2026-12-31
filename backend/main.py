"""FastAPI application entrypoint for DCR Nexus."""

from __future__ import annotations

from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.routes import (
    analytics,
    auth,
    health,
    ingestion,
    jobs,
    ml,
    organizations,
    query,
    resources,
    retrieval,
    tracking,
    uploads,
    workspace_dcr,
    workspaces,
)
from backend.core.config import BackendSettings, get_backend_settings
from backend.core.errors import register_exception_handlers
from backend.core.logging import configure_logging
from backend.services.dcr_service import DCRService
from backend.services.tenant_dcr_registry import TenantDCRRegistry


def create_app(
    settings: Optional[BackendSettings] = None,
    dcr_service: Optional[DCRService] = None,
    tenant_dcr_registry: Optional[TenantDCRRegistry] = None,
) -> FastAPI:
    cfg = settings or get_backend_settings()
    configure_logging(cfg.log_level)

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description="DCR Nexus multi-tenant SaaS backend exposing the Dynamic Context Compression & Re-ranking (DCR) engine.",
    )
    app.state.dcr_service = dcr_service
    app.state.tenant_dcr_registry = tenant_dcr_registry

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_origin_regex=r"http://(localhost|127\.0\.0\.1|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+)(:\d+)?",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(organizations.router)
    app.include_router(workspaces.router)
    app.include_router(resources.router)
    app.include_router(jobs.router)
    app.include_router(uploads.router)
    app.include_router(analytics.router)
    app.include_router(ml.router)
    app.include_router(workspace_dcr.router)
    app.include_router(tracking.router)
    app.include_router(ingestion.router)
    app.include_router(retrieval.router)
    app.include_router(query.router)

    return app


app = create_app()
