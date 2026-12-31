"""DCR Query endpoint."""

from __future__ import annotations

from typing import Optional
import uuid

from fastapi import APIRouter, Depends, Header
from sqlalchemy.orm import Session

from backend.api.dependencies import get_dcr_service
from backend.core.config import get_backend_settings
from backend.core.security import decode_access_token
from backend.db.models import User
from backend.db.session import get_db
from backend.schemas.common import ErrorResponse
from backend.schemas.query import QueryRequest, QueryResponse
from backend.services.agent_orchestrator import AgentOrchestrator
from backend.services.dcr_service import DCRService

router = APIRouter(prefix="/api/v1/query", tags=["Query"])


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
    response_model=QueryResponse,
    responses={
        403: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
        504: {"model": ErrorResponse},
    },
    summary="Execute end-to-end DCR pipeline or Stage 6 LangGraph Agent Orchestration",
)
def execute_query(
    payload: QueryRequest,
    service: DCRService = Depends(get_dcr_service),
    db: Session = Depends(get_db),
    authorization: Optional[str] = Header(default=None),
) -> QueryResponse:
    if any(
        [
            payload.workspace_id is not None,
            payload.dataset_id is not None,
            payload.doc_ids is not None,
            payload.task_hint is not None,
        ]
    ):
        actor = _resolve_optional_user(db, authorization)
        orchestrator = AgentOrchestrator(dcr_service=service)
        return orchestrator.run(payload, db=db, actor=actor)
    return service.query(payload)

