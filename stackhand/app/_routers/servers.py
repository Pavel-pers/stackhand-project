"""Public server inventory, preflight, and deletion endpoints."""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Path, Response
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter, ValidationError

from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    ActiveRequestHandle,
    JournalStorageError,
    scrub_secret_text,
)
from stackhand.app.schemas import (
    DeleteServerResponse,
    ErrorDetailResponse,
    PreflightRequest,
    PreflightResponse,
    ServerDetailResponse,
    ServerListItem,
    ServerNotFoundErrorResponse,
    ServerReadErrorResponse,
    ValidationErrorResponse,
)
from stackhand.app.servers import (
    ServerFormInput,
    ServerNotFoundError,
    ServerReadError,
    ServerValidationError,
    StorageUnavailableError,
    form_to_transport_credentials,
    validate_server_form,
)

if TYPE_CHECKING:
    from stackhand.app.api import AppServices

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_SERVER_LIST_ADAPTER = TypeAdapter(list[ServerListItem])


def _resolve_validate_server_form() -> Callable[[Mapping[str, Any]], ServerFormInput]:
    """Resolve ``validate_server_form`` via ``stackhand.app.api`` so test monkeypatches apply."""
    api_mod = sys.modules.get("stackhand.app.api")
    fn = getattr(api_mod, "validate_server_form", None) if api_mod is not None else None
    if callable(fn):
        return fn
    return validate_server_form


def build_servers_router(services: AppServices) -> APIRouter:
    """Build the public ``/servers`` router bound to ``services``."""
    router = APIRouter()

    @router.get(
        "/servers",
        response_model=list[ServerListItem],
        responses={
            200: {"model": list[ServerListItem]},
            500: {"model": ServerReadErrorResponse},
        },
        tags=["servers"],
    )
    async def list_servers(response: Response) -> list[ServerListItem] | JSONResponse:
        try:
            raw_items = services.server_repo.list_servers_public()
            validated = _SERVER_LIST_ADAPTER.validate_python(raw_items)
        except (ServerReadError, ValidationError):
            err = ServerReadErrorResponse(code="server_read_failed")
            return JSONResponse(status_code=500, content=err.model_dump(), headers=_NO_STORE_HEADERS)

        response.headers["Cache-Control"] = "no-store"
        return validated

    @router.get(
        "/servers/{server_id}",
        response_model=ServerDetailResponse,
        responses={
            200: {"model": ServerDetailResponse},
            404: {"model": ServerNotFoundErrorResponse},
            500: {"model": ServerReadErrorResponse},
        },
        tags=["servers"],
    )
    async def get_server(
        server_id: Annotated[str, Path(min_length=1)],
        response: Response,
    ) -> ServerDetailResponse | JSONResponse:
        try:
            raw_detail = services.server_repo.get_server_public(server_id)
            validated = ServerDetailResponse.model_validate(raw_detail)
        except ServerNotFoundError:
            err_404 = ServerNotFoundErrorResponse(code="server_not_found")
            return JSONResponse(
                status_code=404,
                content=err_404.model_dump(),
                headers=_NO_STORE_HEADERS,
            )
        except (ServerReadError, ValidationError):
            err_500 = ServerReadErrorResponse(code="server_read_failed")
            return JSONResponse(
                status_code=500,
                content=err_500.model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        response.headers["Cache-Control"] = "no-store"
        return validated

    @router.post(
        "/servers/preflight",
        response_model=PreflightResponse,
        responses={
            200: {"model": PreflightResponse},
            409: {"model": ErrorDetailResponse},
            422: {"model": ErrorDetailResponse | ValidationErrorResponse},
            500: {"model": ErrorDetailResponse},
        },
        tags=["servers"],
    )
    async def preflight_server(req: PreflightRequest) -> PreflightResponse | JSONResponse:
        operation_id = f"op-{uuid4().hex}"
        raw_key = req.conn_ssh_key.get_secret_value()
        try:
            form: ServerFormInput = _resolve_validate_server_form()(
                {
                    "conn-ip": req.conn_ip,
                    "conn-user": req.conn_user,
                    "conn-ssh-key": req.conn_ssh_key,
                    "description": req.description,
                }
            )
        except ServerValidationError as exc:
            safe_msg = scrub_secret_text(exc.message, raw_secret=raw_key)
            err = ErrorDetailResponse(code=exc.code, message=safe_msg)
            return JSONResponse(status_code=422, content=err.model_dump())

        try:
            is_dup = services.server_repo.check_duplicate_ip(form.ip)
        except StorageUnavailableError:
            err_500 = ErrorDetailResponse(
                code="storage_unavailable",
                message=INTERNAL_ERROR_USER_MESSAGE,
            )
            return JSONResponse(status_code=500, content=err_500.model_dump())

        if is_dup:
            dup_msg = "Сервер с таким IP-адресом уже добавлен в список."
            dup_req: ActiveRequestHandle | None = None
            try:
                dup_req = services.journal.start_request(
                    scope_kind="operation",
                    scope_id=operation_id,
                    request_kind="preflight",
                    operation_id=operation_id,
                )
                services.journal.record_add_step(
                    scope_kind="operation",
                    scope_id=operation_id,
                    step="preflight",
                    outcome="rejected",
                    details={"code": "duplicate_ip", "ip": form.ip, "user": form.user},
                    operation_id=operation_id,
                    parent_context=dup_req.telemetry_parent,
                )
                services.journal.finish_request(dup_req.request_id, outcome="rejected")
            except JournalStorageError:
                if dup_req is not None:
                    services.journal.release_request_spans(
                        dup_req.request_id,
                        error_code="journal_storage_error",
                    )
            return JSONResponse(
                status_code=409,
                content=ErrorDetailResponse(code="duplicate_ip", message=dup_msg).model_dump(),
            )

        pf_start_mono = services.journal.now_monotonic_ns()
        pf_req: ActiveRequestHandle | None = None
        pf_start_storage_failed = False
        try:
            pf_req = services.journal.start_request(
                scope_kind="operation",
                scope_id=operation_id,
                request_kind="preflight",
                operation_id=operation_id,
                started_mono_ns=pf_start_mono,
            )
        except JournalStorageError:
            pf_start_storage_failed = True

        pf_parent = pf_req.telemetry_parent if pf_req is not None else None
        creds = form_to_transport_credentials(form, operation_id=operation_id)
        try:
            check_result = await services.preflight_checker.check(
                creds,
                description=form.description,
            )
        except Exception as exc:  # noqa: BLE001 — boundary isolates arbitrary H04 preflight failures
            safe_exc = scrub_secret_text(str(exc) or type(exc).__name__, raw_secret=raw_key)
            pf_dur = max(0, services.journal.now_monotonic_ns() - pf_start_mono)
            try:
                services.journal.record_add_step(
                    scope_kind="operation",
                    scope_id=operation_id,
                    step="preflight",
                    outcome="failed",
                    details={"code": "preflight_failed", "reason": safe_exc, "ip": form.ip, "user": form.user},
                    operation_id=operation_id,
                    duration_ns=pf_dur,
                    parent_context=pf_parent,
                )
                if pf_req is not None:
                    services.journal.finish_request(pf_req.request_id, outcome="failed")
            except JournalStorageError:
                if pf_req is not None:
                    services.journal.release_request_spans(
                        pf_req.request_id,
                        error_code="journal_storage_error",
                    )
            return JSONResponse(
                status_code=422,
                content=ErrorDetailResponse(
                    code="preflight_failed",
                    message="Не удалось проверить доступ и права установки на сервере.",
                ).model_dump(),
            )

        pf_dur = max(0, services.journal.now_monotonic_ns() - pf_start_mono)
        if not check_result.ok:
            safe_msg = scrub_secret_text(
                check_result.message or "Не удалось подтвердить доступ по SSH или права установки.",
                raw_secret=raw_key,
            )
            reason_code = check_result.code or "preflight_failed"
            try:
                services.journal.record_add_step(
                    scope_kind="operation",
                    scope_id=operation_id,
                    step="preflight",
                    outcome="failed",
                    details={
                        "code": reason_code,
                        "reason": safe_msg,
                        "ip": form.ip,
                        "user": form.user,
                    },
                    operation_id=operation_id,
                    duration_ns=pf_dur,
                    parent_context=pf_parent,
                )
                if pf_req is not None:
                    services.journal.finish_request(pf_req.request_id, outcome="failed")
            except JournalStorageError:
                if pf_req is not None:
                    services.journal.release_request_spans(
                        pf_req.request_id,
                        error_code="journal_storage_error",
                    )
            return JSONResponse(
                status_code=422,
                content=ErrorDetailResponse(code="preflight_failed", message=safe_msg).model_dump(),
            )

        if pf_start_storage_failed:
            err_500 = ErrorDetailResponse(
                code="storage_unavailable",
                message=INTERNAL_ERROR_USER_MESSAGE,
            )
            return JSONResponse(status_code=500, content=err_500.model_dump())

        try:
            services.journal.record_add_step(
                scope_kind="operation",
                scope_id=operation_id,
                step="preflight",
                outcome="passed",
                details={
                    "ip": form.ip,
                    "user": form.user,
                    "applicable_profiles": list(check_result.applicable_profiles),
                },
                operation_id=operation_id,
                duration_ns=pf_dur,
                parent_context=pf_parent,
            )
            if pf_req is not None:
                services.journal.finish_request(pf_req.request_id, outcome="passed")
        except JournalStorageError:
            if pf_req is not None:
                services.journal.release_request_spans(
                    pf_req.request_id,
                    error_code="journal_storage_error",
                )
            err_500 = ErrorDetailResponse(
                code="storage_unavailable",
                message=INTERNAL_ERROR_USER_MESSAGE,
            )
            return JSONResponse(status_code=500, content=err_500.model_dump())

        admission = await services.session_manager.register_admission(
            operation_id=operation_id,
            form=form,
            applicable_profiles=check_result.applicable_profiles,
        )
        return PreflightResponse(
            admission_id=admission.admission_id,
            operation_id=operation_id,
            ip=form.ip,
            user=form.user,
        )

    @router.delete(
        "/servers/{server_id}",
        response_model=DeleteServerResponse,
        responses={
            200: {"model": DeleteServerResponse},
            404: {"model": ServerNotFoundErrorResponse},
            500: {"model": ErrorDetailResponse},
        },
        tags=["servers"],
    )
    async def delete_server(
        server_id: Annotated[str, Path(min_length=1)],
    ) -> DeleteServerResponse | JSONResponse:
        try:
            outcome = await services.deletion.delete_server(server_id)
        except ServerNotFoundError:
            return JSONResponse(
                status_code=404,
                content=ServerNotFoundErrorResponse(code="server_not_found").model_dump(),
                headers=_NO_STORE_HEADERS,
            )
        except (ServerReadError, StorageUnavailableError):
            return JSONResponse(
                status_code=500,
                content=ErrorDetailResponse(
                    code="storage_unavailable",
                    message=INTERNAL_ERROR_USER_MESSAGE,
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        return DeleteServerResponse(
            server_id=outcome.server_id,
            server_name=outcome.server_name,
            ip=outcome.ip,
            host_reachable=outcome.host_reachable,
            cleanup_outcome=outcome.cleanup_outcome,
            residual=list(outcome.residual),
            warning=outcome.warning,
        )

    return router


__all__ = ["build_servers_router"]
