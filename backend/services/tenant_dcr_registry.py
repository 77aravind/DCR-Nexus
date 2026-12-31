"""Tenant-isolated DCR engine registry (per organization + workspace)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Callable, Dict, Optional, Tuple

from backend.core.config import ensure_dcr_engine_on_path, load_dcr_settings
from backend.services.dcr_service import DCRService

ensure_dcr_engine_on_path()

from config.settings import Settings  # noqa: E402


class TenantDCRRegistry:
    """Provides strictly isolated DCRService instances keyed by (organization_id, workspace_id)."""

    def __init__(
        self,
        base_settings: Optional[Settings] = None,
        service_factory: Optional[Callable[[uuid.UUID, uuid.UUID, Settings], DCRService]] = None,
    ) -> None:
        self.base_settings = base_settings or load_dcr_settings()
        self._service_factory = service_factory
        self._instances: Dict[Tuple[uuid.UUID, uuid.UUID], DCRService] = {}

    def _build_tenant_settings(self, organization_id: uuid.UUID, workspace_id: uuid.UUID) -> Settings:
        org_hex = organization_id.hex
        ws_hex = workspace_id.hex
        base = self.base_settings
        return replace(
            base,
            paths=replace(
                base.paths,
                chroma_dir=base.paths.chroma_dir / org_hex / ws_hex,
                cache_dir=base.paths.cache_dir / org_hex / ws_hex,
            ),
            vector_store=replace(
                base.vector_store,
                collection_name=f"dcr_org_{org_hex}_ws_{ws_hex}",
            ),
        )

    def get_service(self, organization_id: uuid.UUID, workspace_id: uuid.UUID) -> DCRService:
        key = (organization_id, workspace_id)
        if key not in self._instances:
            tenant_settings = self._build_tenant_settings(organization_id, workspace_id)
            if self._service_factory is not None:
                self._instances[key] = self._service_factory(organization_id, workspace_id, tenant_settings)
            else:
                self._instances[key] = DCRService(settings=tenant_settings)
        return self._instances[key]
