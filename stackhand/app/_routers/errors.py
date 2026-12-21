"""Secret-safe FastAPI exception handlers and request validation scrubbing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import SecretStr

from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    JournalStorageError,
    scrub_secret_text,
)
from stackhand.app.schemas import (
    ErrorDetailResponse,
    ValidationErrorResponse,
    ValidationFieldError,
)
from stackhand.app.servers import StorageUnavailableError
from stackhand.app.sessions import SessionConflictError, SessionNotFoundError

_SECRET_BODY_KEY_SUBSTRINGS: tuple[str, ...] = (
    "ssh",
    "secret",
    "private_key",
    "private-key",
    "api_key",
    "api-key",
)


def extract_raw_secrets_from_body(value: Any) -> list[str]:
    """Recursively collect raw SSH/secret strings from a parsed request body for error scrubbing."""
    collected: list[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, Mapping):
            for k, v in node.items():
                key_lower = str(k).strip().lower()
                is_secret_key = any(sub in key_lower for sub in _SECRET_BODY_KEY_SUBSTRINGS)
                if is_secret_key:
                    if isinstance(v, SecretStr):
                        raw = v.get_secret_value()
                        if raw:
                            collected.append(raw)
                    elif isinstance(v, str) and v:
                        collected.append(v)
                else:
                    _walk(v)
        elif isinstance(node, (list, tuple)):
            for item in node:
                _walk(item)

    _walk(value)
    return collected


def scrub_with_secrets(text: str, raw_secrets: Sequence[str]) -> str:
    """Scrub PEM/OpenSSH key markers and any explicit raw secret strings from ``text``."""
    cleaned = scrub_secret_text(text)
    for secret in raw_secrets:
        if secret:
            cleaned = scrub_secret_text(cleaned, raw_secret=secret)
    return cleaned


def sanitize_request_validation_errors(exc: RequestValidationError) -> list[ValidationFieldError]:
    """Build sanitized 422 error entries stripping raw ``input``, ``ctx``, and any SSH key material."""
    raw_secrets = extract_raw_secrets_from_body(exc.body)
    items: list[ValidationFieldError] = []
    for err in exc.errors():
        raw_loc = err.get("loc", ())
        loc = [scrub_with_secrets(str(part), raw_secrets) for part in raw_loc]
        err_type = str(err.get("type", "value_error"))
        loc_lower = ".".join(loc).lower()
        if err_type == "json_invalid":
            msg = "Некорректный формат JSON."
        elif "ssh" in loc_lower or "secret" in loc_lower or "key" in loc_lower:
            msg = "Проверьте поле SSH-ключа."
        else:
            raw_msg = str(err.get("msg", "Некорректное значение поля."))
            msg = scrub_with_secrets(raw_msg, raw_secrets)
        items.append(ValidationFieldError(loc=loc, type=err_type, msg=msg))
    return items


def register_exception_handlers(app: FastAPI) -> None:
    """Attach global secret-safe FastAPI exception handlers to ``app``."""

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        # Map malformed `after` query cursor on SSE endpoint strictly to HTTP 409 (U-P2-T10).
        if request.url.path.startswith("/sessions/") and request.url.path.endswith("/events"):
            for err in exc.errors():
                loc = tuple(str(p) for p in err.get("loc", ()))
                if loc[:2] == ("query", "after"):
                    body = ErrorDetailResponse(
                        code="invalid_cursor",
                        message="Параметр after должен быть неотрицательным целым числом.",
                    )
                    return JSONResponse(status_code=409, content=body.model_dump())

        sanitized = sanitize_request_validation_errors(exc)
        body_422 = ValidationErrorResponse(
            code="validation_error",
            message="Проверьте корректность переданных полей.",
            errors=sanitized,
        )
        return JSONResponse(status_code=422, content=body_422.model_dump())

    @app.exception_handler(SessionNotFoundError)
    async def _handle_session_not_found(
        _request: Request,
        exc: SessionNotFoundError,
    ) -> JSONResponse:
        body = ErrorDetailResponse(code=exc.code, message=exc.message)
        return JSONResponse(status_code=404, content=body.model_dump())

    @app.exception_handler(SessionConflictError)
    async def _handle_session_conflict(
        _request: Request,
        exc: SessionConflictError,
    ) -> JSONResponse:
        body = ErrorDetailResponse(code=exc.code, message=exc.message)
        return JSONResponse(status_code=409, content=body.model_dump())

    @app.exception_handler(JournalStorageError)
    async def _handle_journal_storage_error(
        _request: Request,
        _exc: JournalStorageError,
    ) -> JSONResponse:
        body = ErrorDetailResponse(
            code="storage_unavailable",
            message=INTERNAL_ERROR_USER_MESSAGE,
        )
        return JSONResponse(status_code=500, content=body.model_dump())

    @app.exception_handler(StorageUnavailableError)
    async def _handle_storage_unavailable_error(
        _request: Request,
        _exc: StorageUnavailableError,
    ) -> JSONResponse:
        body = ErrorDetailResponse(
            code="storage_unavailable",
            message=INTERNAL_ERROR_USER_MESSAGE,
        )
        return JSONResponse(status_code=500, content=body.model_dump())


__all__ = [
    "extract_raw_secrets_from_body",
    "register_exception_handlers",
    "sanitize_request_validation_errors",
    "scrub_with_secrets",
]
