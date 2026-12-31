"""Structured domain exceptions and FastAPI error handlers."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, Optional

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger("dcr_nexus.errors")


class DCRBackendError(Exception):
    """Base exception for all DCR Nexus API errors."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code: str = "INTERNAL_ERROR"

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        error_code: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code
        self.details = details or {}


class InvalidInputError(DCRBackendError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "INVALID_REQUEST"


class UnauthorizedError(DCRBackendError):
    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = "UNAUTHORIZED"


class ForbiddenError(DCRBackendError):
    status_code = status.HTTP_403_FORBIDDEN
    error_code = "FORBIDDEN"


class ConflictError(DCRBackendError):
    status_code = status.HTTP_409_CONFLICT
    error_code = "CONFLICT"


class UnsupportedInputError(DCRBackendError):
    status_code = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    error_code = "UNSUPPORTED_INPUT"


class DocumentNotFoundError(DCRBackendError):
    status_code = status.HTTP_404_NOT_FOUND
    error_code = "NOT_FOUND"


class RetrievalError(DCRBackendError):
    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "RETRIEVAL_FAILURE"


class EmbeddingError(DCRBackendError):
    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "EMBEDDING_FAILURE"


class VectorStoreError(DCRBackendError):
    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "VECTOR_STORE_FAILURE"


class LLMProviderError(DCRBackendError):
    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "LLM_PROVIDER_FAILURE"


class ConfigurationError(DCRBackendError):
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code = "CONFIGURATION_ERROR"


class ServiceTimeoutError(DCRBackendError):
    status_code = status.HTTP_504_GATEWAY_TIMEOUT
    error_code = "SERVICE_TIMEOUT"


def _error_payload(
    error_code: str,
    message: str,
    details: Optional[Dict[str, Any]] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "error": {
            "code": error_code,
            "message": message,
            "details": details or {},
            "request_id": request_id or str(uuid.uuid4()),
        }
    }


def register_exception_handlers(app: FastAPI) -> None:
    """Attach structured exception handlers to the FastAPI app."""

    @app.exception_handler(DCRBackendError)
    async def handle_backend_error(request: Request, exc: DCRBackendError) -> JSONResponse:
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        logger.warning(
            "Handled DCRBackendError [%s] on %s %s: %s",
            exc.error_code,
            request.method,
            request.url.path,
            exc.message,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(exc.error_code, exc.message, exc.details, req_id),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=_error_payload(
                "VALIDATION_ERROR",
                "Request validation failed.",
                {"errors": exc.errors()},
                req_id,
            ),
        )

    @app.exception_handler(SQLAlchemyError)
    async def handle_database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        logger.error(
            "Database error (%s) on %s %s (request_id=%s)",
            exc.__class__.__name__,
            request.method,
            request.url.path,
            req_id,
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=_error_payload(
                "DATABASE_ERROR",
                "Database operation failed.",
                {},
                req_id,
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        logger.exception(
            "Unhandled exception on %s %s (request_id=%s)",
            request.method,
            request.url.path,
            req_id,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_error_payload(
                "INTERNAL_ERROR",
                "An unexpected internal error occurred.",
                {},
                req_id,
            ),
        )

