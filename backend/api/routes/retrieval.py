"""Retrieval endpoint."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.dependencies import get_dcr_service, get_default_tenant_registry
from backend.core.config import get_backend_settings
from backend.core.security import decode_access_token
from backend.db.models import Document, User
from backend.db.session import get_db
from backend.schemas.common import ErrorResponse
from backend.schemas.retrieval import RetrievalRequest, RetrievalResponse
from backend.services.dcr_service import DCRService
from backend.services.rbac_service import authorize_workspace

router = APIRouter(prefix="/api/v1/retrieval", tags=["Retrieval"])


def _resolve_optional_user(db: Session, authorization: Optional[str]) -> Optional[User]:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        return None
    payload = decode_access_token(token, get_backend_settings())
    user_id = uuid.UUID(str(payload["sub"]))
    return db.get(User, user_id)


@router.post(
    "",
    response_model=RetrievalResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
    },
    summary="Run BM25, Dense, or Hybrid retrieval with optional Cross-Encoder reranking and dynamic context compression",
)
def retrieve_documents(
    payload: RetrievalRequest,
    service: DCRService = Depends(get_dcr_service),
    db: Session = Depends(get_db),
    authorization: Optional[str] = Header(default=None),
) -> RetrievalResponse:
    if payload.workspace_id:
        actor = _resolve_optional_user(db, authorization)
        if actor is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication credentials were not provided.",
            )
        ws_uuid = uuid.UUID(payload.workspace_id)
        ctx = authorize_workspace(
            db, user=actor, workspace_id=ws_uuid, required_permission="datasets:read"
        )
        rows = db.execute(
            select(Document.id, Document.dcr_doc_id).where(
                Document.organization_id == ctx.organization.id,
                Document.workspace_id == ws_uuid,
                Document.status == "active",
            )
        ).all()
        ws_doc_ids = [str(r.dcr_doc_id or r.id) for r in rows]
        if payload.doc_ids:
            allowed_set = set(payload.doc_ids)
            allowed_ids = [d for d in ws_doc_ids if d in allowed_set]
        else:
            allowed_ids = ws_doc_ids

        tenant_service = get_default_tenant_registry().get_service(ctx.organization.id, ws_uuid)
        return tenant_service.retrieve(payload, allowed_doc_ids_override=allowed_ids)

    return service.retrieve(payload)
