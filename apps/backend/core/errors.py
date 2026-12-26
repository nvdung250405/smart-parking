"""Unified ErrorResponse model and FastAPI exception handlers."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException

from .logging import mask_sensitive_text

SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; font-src 'self'; frame-src 'none'; "
        "form-action 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

_HTTP_ERROR_MAP: dict[int, tuple[str, str]] = {
    400: ("BAD_REQUEST", "Invalid request."),
    401: ("UNAUTHORIZED", "Authentication required."),
    403: ("FORBIDDEN_ORIGIN", "Access denied."),
    404: ("NOT_FOUND", "Resource not found."),
    405: ("METHOD_NOT_ALLOWED", "Method not allowed."),
    409: ("CONFLICT", "Request conflicts with current resource state."),
    413: ("PAYLOAD_TOO_LARGE", "Payload exceeds allowed limit."),
    415: ("UNSUPPORTED_MEDIA_TYPE", "Unsupported media type."),
    503: ("SERVICE_UNAVAILABLE", "Service temporarily unavailable."),
}

_LOCATION_PREFIXES = frozenset({"body", "query", "path", "header", "cookie"})


class AppError(Exception):
    """Domain or HTTP error serialized strictly as OpenAPI ErrorResponse."""

    def __init__(
        self,
        status_code: int,
        error_code: str,
        message: str,
        details: list[dict[str, str | None]] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message
        self.details = list(details) if details else []


def get_request_id(request: Request) -> str:
    """Read request_id populated by middleware, generating a fallback if absent."""
    existing = getattr(request.state, "request_id", None)
    if isinstance(existing, str) and existing.strip():
        return existing
    generated = uuid4().hex
    request.state.request_id = generated
    return generated


def apply_security_headers(headers: MutableHeaders, request_id: str) -> None:
    """Attach required STRIDE security headers and request correlation ID."""
    for name, value in SECURITY_HEADERS.items():
        headers[name] = value
    headers["X-Request-Id"] = request_id


def build_error_response(
    *,
    status_code: int,
    error_code: str,
    message: str,
    request_id: str,
    details: list[dict[str, str | None]] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Build a JSONResponse conforming strictly to ErrorResponse schema."""
    normalized_details = [
        {
            "field": item.get("field"),
            "reason": str(item.get("reason") or "Invalid value."),
        }
        for item in (details or [])
    ]
    payload: dict[str, Any] = {
        "error_code": error_code,
        "message": message,
        "details": normalized_details,
        "request_id": request_id,
    }
    response = JSONResponse(status_code=status_code, content=payload, headers=dict(headers or {}))
    apply_security_headers(response.headers, request_id)
    return response


def _format_validation_field(loc: tuple[Any, ...] | list[Any]) -> str | None:
    parts = [str(part) for part in loc]
    if parts and parts[0] in _LOCATION_PREFIXES:
        parts = parts[1:]
    if not parts:
        return None
    return ".".join(parts)


def register_exception_handlers(
    app: FastAPI,
    logger: logging.Logger,
    *,
    secrets_to_mask: tuple[str, ...] = (),
) -> None:
    """Register all four contract exception handlers on the FastAPI app."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        request_id = get_request_id(request)
        safe_details = [
            {
                "field": item.get("field"),
                "reason": mask_sensitive_text(
                    str(item.get("reason") or "Invalid value."),
                    secrets_to_mask,
                ),
            }
            for item in exc.details
        ]
        return build_error_response(
            status_code=exc.status_code,
            error_code=exc.error_code,
            message=mask_sensitive_text(exc.message, secrets_to_mask),
            details=safe_details,
            request_id=request_id,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        request_id = get_request_id(request)
        details: list[dict[str, str | None]] = []
        for err in exc.errors():
            loc = err.get("loc", ())
            reason = str(err.get("msg") or "Invalid value.").strip() or "Invalid value."
            details.append(
                {
                    "field": _format_validation_field(loc),
                    "reason": mask_sensitive_text(reason, secrets_to_mask),
                }
            )
        return build_error_response(
            status_code=422,
            error_code="VALIDATION_ERROR",
            message="Request validation failed.",
            details=details,
            request_id=request_id,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        request_id = get_request_id(request)
        error_code, default_message = _HTTP_ERROR_MAP.get(
            exc.status_code,
            ("HTTP_ERROR", "Request could not be completed."),
        )
        detail = exc.detail
        if isinstance(detail, str) and detail.strip():
            message = mask_sensitive_text(detail.strip(), secrets_to_mask)
        else:
            message = default_message
        return build_error_response(
            status_code=exc.status_code,
            error_code=error_code,
            message=message,
            request_id=request_id,
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def handle_unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        request_id = get_request_id(request)
        logger.error(
            "Unhandled exception request_id=%s type=%s",
            request_id,
            type(exc).__name__,
            exc_info=exc,
        )
        # Attach security headers here because ServerErrorMiddleware sits outside ASGI middleware.
        return build_error_response(
            status_code=500,
            error_code="INTERNAL_SERVER_ERROR",
            message="An internal server error occurred.",
            request_id=request_id,
        )
