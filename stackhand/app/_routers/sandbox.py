"""Internal eval-only sandbox status and atomic reset endpoints (U-P10, hidden from OpenAPI)."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from fastapi import APIRouter, Body, Response
from fastapi.responses import JSONResponse
from pydantic import SecretStr
from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError

from stackhand.app._routers.errors import scrub_with_secrets
from stackhand.app.db import immediate_transaction, normalize_utc_timestamp, utc_now_iso
from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    FeedbackRecordRow,
    JournalEventRow,
    ModelDispatchValidationRow,
    RequestRecordRow,
    RequestWaitRow,
)
from stackhand.app.schemas import (
    ErrorDetailResponse,
    SandboxResetRequest,
    SandboxResetResponse,
    SandboxResetServerInput,
    SandboxStatusResponse,
)
from stackhand.app.servers import (
    AllocatedServerIdRow,
    InstallIntentRow,
    ServerRow,
    ServerValidationError,
    StorageUnavailableError,
)
from stackhand.observability.safe_log import SafeLogRecord, emit_safe_log

if TYPE_CHECKING:
    from stackhand.app.api import AppServices

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_SANDBOX_RESET_BODY: Any = Body(default_factory=SandboxResetRequest)

_SANDBOX_RESET_TABLES: tuple[type[Any], ...] = (
    RequestWaitRow,
    RequestRecordRow,
    FeedbackRecordRow,
    ModelDispatchValidationRow,
    JournalEventRow,
    ServerRow,
    InstallIntentRow,
    AllocatedServerIdRow,
)


def build_sandbox_router(services: AppServices) -> APIRouter:
    """Build the eval-only ``/internal/sandbox/*`` router (``include_in_schema=False``)."""
    router = APIRouter()

    @router.get(
        "/internal/sandbox/status",
        response_model=SandboxStatusResponse,
        include_in_schema=False,
    )
    async def sandbox_status(response: Response) -> SandboxStatusResponse:
        active_sid, protected = await services.session_manager.get_sandbox_status_state()
        server_count = services.server_repo.count_servers()
        response.headers["Cache-Control"] = "no-store"
        return SandboxStatusResponse(
            env="eval",
            active_session_id=active_sid,
            protected_install=protected,
            server_count=server_count,
        )

    @router.post(
        "/internal/sandbox/reset",
        response_model=SandboxResetResponse,
        include_in_schema=False,
    )
    async def sandbox_reset(
        response: Response,
        req: SandboxResetRequest = _SANDBOX_RESET_BODY,
    ) -> SandboxResetResponse | JSONResponse:
        # Pre-check protected installation guard BEFORE acquiring reset lock or mutating state.
        if services.session_manager.is_protected_install:
            return JSONResponse(
                status_code=409,
                content=ErrorDetailResponse(
                    code="protected_phase",
                    message="Сброс стенда недоступен во время защищённой фазы установки.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        raw_secrets: list[str] = []
        if req.ssh_key is not None:
            raw_secrets.append(req.ssh_key.get_secret_value())
        for srv in req.servers:
            if srv.ssh_key is not None:
                raw_secrets.append(srv.ssh_key.get_secret_value())

        prepared_seeds: list[
            tuple[SandboxResetServerInput, SecretStr, str, date, str, str]
        ] = []
        for srv in req.servers:
            effective_key = srv.ssh_key if srv.ssh_key is not None else req.ssh_key
            assert effective_key is not None
            inspected_dt = srv.inspected_at if srv.inspected_at is not None else datetime.now(UTC)
            inspected_iso = normalize_utc_timestamp(inspected_dt)
            op_id = srv.operation_id if srv.operation_id is not None else f"op-sandbox-{uuid4().hex}"
            seed_sid = f"sandbox-seed-{op_id}"
            prepared_seeds.append(
                (srv, effective_key, inspected_iso, inspected_dt.date(), op_id, seed_sid)
            )

        async with services.session_manager.reset_guard():
            # 1. Cancel active background tasks, terminate SSE queues, clear SessionManager & JournalStore state.
            await services.session_manager.reset_runtime_state()

            # 2. Reset runner, toolkit installer, and budget registry via PUBLIC methods ONLY.
            reset_runner = getattr(services.session_manager.runner, "reset_runtime_state", None)
            if callable(reset_runner):
                reset_runner()

            if services.toolkit_installer is not None:
                clear_installer = getattr(services.toolkit_installer, "clear_runtime_state", None)
                if callable(clear_installer):
                    clear_installer()

            if services.budget_registry is not None:
                services.budget_registry.clear()

            # 3. Single atomic immediate_transaction: wipe all 8 tables (FK-safe order) & seed.
            seeded_ids: list[str] = []
            try:
                with immediate_transaction(services.engine) as db_session:
                    for table_cls in _SANDBOX_RESET_TABLES:
                        db_session.execute(delete(table_cls))

                    for (
                        srv,
                        effective_key,
                        inspected_iso,
                        inspected_on,
                        op_id,
                        seed_sid,
                    ) in prepared_seeds:
                        intent = services.server_repo.create_install_intent_in_session(
                            db_session,
                            operation_id=op_id,
                            session_id=seed_sid,
                            card_revision=1,
                            manifest_version=srv.manifest_version,
                            conn_ip=srv.ip,
                            conn_user=srv.ssh_user,
                            ssh_key=effective_key,
                            server_name=srv.server_name,
                            short_desc=srv.short_desc,
                            full_desc=srv.full_desc,
                            tags=srv.tags,
                            tags_short_desc=srv.tags_short_desc,
                            tags_full_desc=srv.tags_full_desc,
                            inspected_on=inspected_on,
                            inspected_at=inspected_iso,
                            server_id=srv.server_id,
                        )
                        receipt = services.server_repo.commit_server_from_intent_in_session(
                            db_session,
                            intent.operation_id,
                            intent.server_id,
                            ready_verified=True,
                            created_at=inspected_iso,
                        )
                        seeded_ids.append(receipt.server_id)
            except ServerValidationError as exc:
                safe_msg = scrub_with_secrets(exc.message, raw_secrets)
                return JSONResponse(
                    status_code=422,
                    content=ErrorDetailResponse(code=exc.code, message=safe_msg).model_dump(),
                    headers=_NO_STORE_HEADERS,
                )
            except (SQLAlchemyError, OSError, StorageUnavailableError):
                if services.app_logger is not None:
                    emit_safe_log(
                        services.app_logger,
                        logging.ERROR,
                        SafeLogRecord(
                            observed_at_utc=utc_now_iso(),
                            level="ERROR",
                            env="eval",
                            logger=services.app_logger.name,
                            event="sandbox.reset.failed",
                            scope_kind="process",
                            unbound=True,
                            step="sandbox.reset",
                            outcome="failed",
                            reason_code="storage_unavailable",
                            seq=None,
                            fallback=True,
                        ),
                    )
                raise StorageUnavailableError() from None
            except Exception:  # noqa: BLE001 — never expose secrets in 500 response/logs
                if services.app_logger is not None:
                    emit_safe_log(
                        services.app_logger,
                        logging.ERROR,
                        SafeLogRecord(
                            observed_at_utc=utc_now_iso(),
                            level="ERROR",
                            env="eval",
                            logger=services.app_logger.name,
                            event="sandbox.reset.failed",
                            scope_kind="process",
                            unbound=True,
                            step="sandbox.reset",
                            outcome="failed",
                            reason_code="internal_error",
                            seq=None,
                            fallback=True,
                        ),
                    )
                return JSONResponse(
                    status_code=500,
                    content=ErrorDetailResponse(
                        code="sandbox_reset_failed",
                        message=INTERNAL_ERROR_USER_MESSAGE,
                    ).model_dump(),
                    headers=_NO_STORE_HEADERS,
                )

        if services.app_logger is not None:
            emit_safe_log(
                services.app_logger,
                logging.INFO,
                SafeLogRecord(
                    observed_at_utc=utc_now_iso(),
                    level="INFO",
                    env="eval",
                    logger=services.app_logger.name,
                    event="sandbox.reset",
                    scope_kind="process",
                    unbound=True,
                    step="sandbox.reset",
                    outcome="ok",
                ),
            )

        response.headers["Cache-Control"] = "no-store"
        return SandboxResetResponse(
            ok=True,
            env="eval",
            cleared_tables=len(_SANDBOX_RESET_TABLES),
            server_count=len(seeded_ids),
            server_ids=seeded_ids,
        )

    return router


__all__ = ["build_sandbox_router"]
