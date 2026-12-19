"""U03: FastAPI public REST & SSE API for Stackhand servers, sessions, history, and feedback."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path as FilePath
from typing import Annotated, Any, Protocol, runtime_checkable
from uuid import uuid4

from fastapi import Body, FastAPI, Header, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import SecretStr, TypeAdapter, ValidationError
from sqlalchemy import Engine, delete
from sqlalchemy.exc import SQLAlchemyError

from stackhand.app.config import (
    AppRuntimeConfig,
    close_logger_handlers,
    configure_json_file_logger,
)
from stackhand.app.db import (
    create_schema,
    create_sqlite_engine,
    immediate_transaction,
    normalize_utc_timestamp,
    utc_now_iso,
)
from stackhand.app.graph_adapter import (
    AllowAllPreflightChecker,
    BaselineAdmission,
    CleanServerRemover,
    LangGraphSessionRunner,
    PreflightChecker,
    PreflightCheckResult,
    ServerRemover,
    SessionGraphRunner,
    SuccessToolkitInstaller,
    ToolkitInstaller,
)
from stackhand.app.install import DEFAULT_UNINSTALL_TIMEOUT_S
from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    ActiveRequestHandle,
    FeedbackConflictError,
    FeedbackRecordRow,
    JournalEventRow,
    JournalNotFoundError,
    JournalStorageError,
    JournalStore,
    JournalValidationError,
    ModelDispatchValidationRow,
    PublicStreamEvent,
    RequestRecordRow,
    RequestWaitRow,
    scrub_secret_text,
)
from stackhand.app.operator_api import build_operator_router
from stackhand.app.removal import ServerDeletionService
from stackhand.app.schemas import (
    CardEventData,
    ChatRegistryResponse,
    ClosedEventData,
    CommandReceipt,
    CreateSessionRequest,
    DeleteServerResponse,
    ErrorDetailResponse,
    FeedbackRequest,
    FeedbackResponse,
    MessageEventData,
    PreflightRequest,
    PreflightResponse,
    QuestionEventData,
    SandboxResetRequest,
    SandboxResetResponse,
    SandboxResetServerInput,
    SandboxStatusResponse,
    ServerDetailResponse,
    ServerListItem,
    ServerNotFoundErrorResponse,
    ServerReadErrorResponse,
    SessionInputRequest,
    SessionSnapshotResponse,
    StatusEventData,
    ValidationErrorResponse,
    ValidationFieldError,
)
from stackhand.app.servers import (
    AllocatedServerIdRow,
    InstallIntentRow,
    ServerFormInput,
    ServerNotFoundError,
    ServerReadError,
    ServerRepository,
    ServerRow,
    ServerValidationError,
    StorageUnavailableError,
    form_to_transport_credentials,
    validate_server_form,
)
from stackhand.app.sessions import (
    SessionConflictError,
    SessionManager,
    SessionNotFoundError,
)
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.observability.safe_log import SafeLogRecord, emit_safe_log

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}
_STRICT_NON_NEGATIVE_INT_RE = re.compile(r"^\d+$")

_SERVER_LIST_ADAPTER = TypeAdapter(list[ServerListItem])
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

_SECRET_BODY_KEY_SUBSTRINGS: tuple[str, ...] = (
    "ssh",
    "secret",
    "private_key",
    "private-key",
    "api_key",
    "api-key",
)


@runtime_checkable
class ResettableBudgetRegistry(Protocol):
    """Public reset protocol satisfied by ``stackhand.agents.runtime.SessionBudgetRegistry``."""

    def clear(self) -> None: ...


@dataclass
class AppServices:
    """Container attached to ``app.state.services`` for clean wiring and test inspection."""

    engine: Engine
    server_repo: ServerRepository
    journal: JournalStore
    session_manager: SessionManager
    preflight_checker: PreflightChecker
    server_remover: ServerRemover
    deletion: ServerDeletionService
    sse_keepalive_seconds: float = 15.0
    config: AppRuntimeConfig | None = None
    telemetry: TelemetryRecorder | None = None
    static_dir: FilePath | None = None
    app_logger: logging.Logger | None = None
    toolkit_installer: ToolkitInstaller | None = None
    budget_registry: ResettableBudgetRegistry | None = None
    phoenix_base_url: str | None = None
    phoenix_transport: Any | None = None


def format_sse_event(ev: PublicStreamEvent) -> str:
    """Format one public event as an SSE frame (`id=seq`, `event=data.kind`, JSON `data`)."""
    payload = json.dumps(ev.data, ensure_ascii=False, separators=(",", ":"))
    return f"id: {ev.seq}\nevent: {ev.event_type}\ndata: {payload}\n\n"


def _extract_raw_secrets_from_body(value: Any) -> list[str]:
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


def _scrub_with_secrets(text: str, raw_secrets: Sequence[str]) -> str:
    cleaned = scrub_secret_text(text)
    for secret in raw_secrets:
        if secret:
            cleaned = scrub_secret_text(cleaned, raw_secret=secret)
    return cleaned


def _sanitize_request_validation_errors(exc: RequestValidationError) -> list[ValidationFieldError]:
    """Build sanitized 422 error entries stripping raw ``input``, ``ctx``, and any SSH key material."""
    raw_secrets = _extract_raw_secrets_from_body(exc.body)
    items: list[ValidationFieldError] = []
    for err in exc.errors():
        raw_loc = err.get("loc", ())
        loc = [_scrub_with_secrets(str(part), raw_secrets) for part in raw_loc]
        err_type = str(err.get("type", "value_error"))
        loc_lower = ".".join(loc).lower()
        if err_type == "json_invalid":
            msg = "Некорректный формат JSON."
        elif "ssh" in loc_lower or "secret" in loc_lower or "key" in loc_lower:
            msg = "Проверьте поле SSH-ключа."
        else:
            raw_msg = str(err.get("msg", "Некорректное значение поля."))
            msg = _scrub_with_secrets(raw_msg, raw_secrets)
        items.append(ValidationFieldError(loc=loc, type=err_type, msg=msg))
    return items


def _parse_effective_sse_cursor(
    *,
    last_event_id: str | None,
    after: int | None,
) -> int:
    """Resolve SSE start cursor with strict ``Last-Event-ID`` priority over ``after``."""
    if last_event_id is not None:
        stripped = last_event_id.strip()
        if not _STRICT_NON_NEGATIVE_INT_RE.match(stripped):
            raise SessionConflictError(
                "invalid_cursor",
                "Заголовок Last-Event-ID содержит недопустимую позицию курсора.",
            )
        return int(stripped)

    if after is not None:
        if after < 0:
            raise SessionConflictError(
                "invalid_cursor",
                "Параметр after должен быть неотрицательным целым числом.",
            )
        return after

    return 0


def _attach_custom_openapi(app: FastAPI) -> None:
    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        components = schema.setdefault("components", {})
        schemas = components.setdefault("schemas", {})

        # Ensure all 5 shared SSE/snapshot event schemas and their named union are exported.
        for model_cls in (
            StatusEventData,
            QuestionEventData,
            CardEventData,
            MessageEventData,
            ClosedEventData,
        ):
            name = model_cls.__name__
            if name not in schemas:
                schemas[name] = model_cls.model_json_schema(ref_template="#/components/schemas/{model}")

        schemas["PublicEventData"] = {
            "title": "PublicEventData",
            "oneOf": [
                {"$ref": "#/components/schemas/StatusEventData"},
                {"$ref": "#/components/schemas/QuestionEventData"},
                {"$ref": "#/components/schemas/CardEventData"},
                {"$ref": "#/components/schemas/MessageEventData"},
                {"$ref": "#/components/schemas/ClosedEventData"},
            ],
            "discriminator": {
                "propertyName": "kind",
                "mapping": {
                    "status": "#/components/schemas/StatusEventData",
                    "question": "#/components/schemas/QuestionEventData",
                    "card": "#/components/schemas/CardEventData",
                    "message": "#/components/schemas/MessageEventData",
                    "closed": "#/components/schemas/ClosedEventData",
                },
            },
        }

        # Reuse the named PublicEventData schema directly inside PublicEventEnvelope.
        if "PublicEventEnvelope" in schemas:
            schemas["PublicEventEnvelope"]["properties"]["data"] = {
                "$ref": "#/components/schemas/PublicEventData"
            }

        # Ensure standard 422 responses reference our sanitized ValidationErrorResponse schema.
        val_schema = ValidationErrorResponse.model_json_schema(
            ref_template="#/components/schemas/{model}"
        )
        for def_name, def_val in val_schema.pop("$defs", {}).items():
            schemas.setdefault(def_name, def_val)
        schemas["ValidationErrorResponse"] = val_schema

        for path_item in schema.get("paths", {}).values():
            for op in path_item.values():
                if not isinstance(op, dict):
                    continue
                responses = op.get("responses", {})
                if "422" in responses:
                    content = responses["422"].get("content", {})
                    app_json = content.get("application/json", {})
                    if app_json.get("schema", {}).get("$ref") == "#/components/schemas/HTTPValidationError":
                        app_json["schema"] = {"$ref": "#/components/schemas/ValidationErrorResponse"}

        # Remove unused default FastAPI HTTPValidationError/ValidationError schemas.
        paths_json = json.dumps(schema.get("paths", {}))
        if '"#/components/schemas/HTTPValidationError"' not in paths_json:
            schemas.pop("HTTPValidationError", None)
        if '"#/components/schemas/ValidationError"' not in paths_json:
            schemas.pop("ValidationError", None)

        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]


def create_app(
    *,
    engine: Engine | None = None,
    server_repo: ServerRepository | None = None,
    journal: JournalStore | None = None,
    session_manager: SessionManager | None = None,
    runner: SessionGraphRunner | None = None,
    preflight_checker: PreflightChecker | None = None,
    installer: ToolkitInstaller | None = None,
    toolkit_installer: ToolkitInstaller | None = None,
    budget_registry: ResettableBudgetRegistry | None = None,
    server_remover: ServerRemover | None = None,
    remover: ServerRemover | None = None,
    deletion_service: ServerDeletionService | None = None,
    uninstall_timeout_s: float = DEFAULT_UNINSTALL_TIMEOUT_S,
    env: str | None = None,
    sse_keepalive_seconds: float = 15.0,
    config: AppRuntimeConfig | None = None,
    static_dir: str | FilePath | None = None,
    telemetry: TelemetryRecorder | None = None,
    app_logger: logging.Logger | None = None,
    close_logger_on_shutdown: bool = False,
    phoenix_base_url: str | None = None,
    phoenix_transport: Any | None = None,
) -> FastAPI:
    """Create and wire the Stackhand U03/U04/U12 FastAPI application."""
    if config is not None and env is not None and env != config.env:
        raise ValueError(f"Conflicting env={env!r} and config.env={config.env!r}.")
    effective_env = config.env if config is not None else (env if env is not None else "client")

    effective_static_dir: FilePath | None = None
    if static_dir is not None:
        effective_static_dir = FilePath(static_dir)
    elif config is not None and config.static_dir is not None:
        effective_static_dir = FilePath(config.static_dir)
    if effective_static_dir is not None and not effective_static_dir.is_dir():
        raise ValueError(f"Static directory does not exist or is not a directory: {effective_static_dir}")

    owns_telemetry = telemetry is None
    if telemetry is not None:
        if effective_env == "client" and (telemetry.is_enabled or telemetry.exporter_count > 0):
            raise ValueError("Client environment forbids an enabled TelemetryRecorder or external exporters.")
        effective_telemetry = telemetry
    elif config is not None:
        effective_telemetry = TelemetryRecorder.from_config(config)
    else:
        effective_telemetry = TelemetryRecorder.disabled(
            env="eval" if effective_env == "eval" else "client"
        )

    if effective_env == "client":
        explicit_client = env == "client" or (config is not None and config.env == "client")
        injected_journals: list[JournalStore] = []
        if journal is not None:
            injected_journals.append(journal)
        if session_manager is not None:
            mgr_journal = getattr(session_manager, "_journal", None)
            if isinstance(mgr_journal, JournalStore) and mgr_journal not in injected_journals:
                injected_journals.append(mgr_journal)
        for inj_j in injected_journals:
            inj_tel = inj_j.telemetry
            if inj_tel is not None and (inj_tel.is_enabled or inj_tel.exporter_count > 0):
                raise ValueError(
                    "Client environment forbids an injected JournalStore with an enabled TelemetryRecorder or exporters."
                )
            if explicit_client and inj_j.env != "client":
                raise ValueError(
                    "Client environment forbids an injected JournalStore configured for a non-client env."
                )

    owns_logger = False
    resolved_logger: logging.Logger | None = app_logger
    if resolved_logger is None and config is not None and config.log_file is not None:
        resolved_logger = configure_json_file_logger(
            config.log_file,
            logger_name=f"stackhand.app.runtime.{uuid4().hex}",
            env="eval" if effective_env == "eval" else "client",
        )
        owns_logger = True

    if engine is None:
        if server_repo is not None:
            engine = server_repo.engine
        elif journal is not None:
            engine = journal.engine
        elif config is not None:
            engine = create_sqlite_engine(config.db_url)
            create_schema(engine)
        else:
            engine = create_sqlite_engine("sqlite://")
            create_schema(engine)

    repo = server_repo or ServerRepository(engine)
    store = journal or JournalStore(
        engine,
        env=effective_env,
        fallback_logger=resolved_logger,
        event_logger=resolved_logger,
        telemetry=effective_telemetry if effective_telemetry.is_enabled else None,
    )
    checker: PreflightChecker = preflight_checker or AllowAllPreflightChecker()
    if server_remover is not None and remover is not None and server_remover is not remover:
        raise ValueError("Pass only one of 'server_remover' or 'remover' to create_app.")
    effective_remover: ServerRemover = (
        deletion_service.remover
        if deletion_service is not None
        else (server_remover or remover or CleanServerRemover())
    )
    deletion = deletion_service or ServerDeletionService(
        servers=repo,
        journal=store,
        remover=effective_remover,
        uninstall_timeout_s=uninstall_timeout_s,
    )
    if installer is not None and toolkit_installer is not None and installer is not toolkit_installer:
        raise ValueError("Pass only one of 'installer' or 'toolkit_installer' to create_app.")
    explicit_installer = installer if installer is not None else toolkit_installer
    effective_installer: ToolkitInstaller = (
        explicit_installer
        if explicit_installer is not None
        else (session_manager.installer if session_manager is not None else SuccessToolkitInstaller())
    )
    mgr = session_manager or SessionManager(
        server_repo=repo,
        journal=store,
        runner=runner or LangGraphSessionRunner(),
        installer=effective_installer,
    )

    services = AppServices(
        engine=engine,
        server_repo=repo,
        journal=store,
        session_manager=mgr,
        preflight_checker=checker,
        server_remover=effective_remover,
        deletion=deletion,
        sse_keepalive_seconds=sse_keepalive_seconds,
        config=config,
        telemetry=effective_telemetry,
        static_dir=effective_static_dir,
        app_logger=resolved_logger,
        toolkit_installer=effective_installer,
        budget_registry=budget_registry,
        phoenix_base_url=phoenix_base_url if effective_env == "eval" else None,
        phoenix_transport=phoenix_transport if effective_env == "eval" else None,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await services.session_manager.shutdown()
        if owns_telemetry and services.telemetry is not None:
            services.telemetry.shutdown()
        elif services.telemetry is not None:
            services.telemetry.force_flush()
        if (owns_logger or close_logger_on_shutdown) and services.app_logger is not None:
            close_logger_handlers(services.app_logger)

    app = FastAPI(
        title="Stackhand Public API",
        version="0.4.0",
        description="Public REST and SSE API for Stackhand server inventory and background agent sessions.",
        lifespan=lifespan,
    )
    app.state.services = services

    # ------------------------------------------------------------------
    # Global Secret-Safe Exception Handlers
    # ------------------------------------------------------------------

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

        sanitized = _sanitize_request_validation_errors(exc)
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

    # ------------------------------------------------------------------
    # Server Endpoints (independent of any chat session)
    # ------------------------------------------------------------------

    @app.get("/runtime", include_in_schema=False)
    async def get_runtime() -> dict[str, str]:
        return {"architecture": config.architecture if config is not None else "agentic"}

    @app.get(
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

    @app.get(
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

    @app.post(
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
            form: ServerFormInput = validate_server_form(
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

        baseline_mode = services.config is not None and services.config.architecture == "baseline"
        if baseline_mode and req.server_name is None:
            err = ErrorDetailResponse(code="missing_server_name", message="Укажите имя сервера.")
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

        if check_result.ok and baseline_mode and check_result.baseline_manifest is None:
            check_result = PreflightCheckResult(
                ok=False, code="missing_baseline_manifest",
                message="Не удалось подтвердить манифест установки Baseline.",
            )
        if check_result.ok and check_result.baseline_manifest is not None:
            if req.server_name is None:
                check_result = PreflightCheckResult(
                    ok=False, code="missing_server_name", message="Укажите имя сервера.",
                )
            elif any(
                scrub_secret_text(value, raw_secret=raw_key) != value
                for value in (req.server_name, form.description)
            ):
                check_result = PreflightCheckResult(
                    ok=False, code="secret_in_description",
                    message="Уберите секреты из имени и описания сервера.",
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

        baseline_admission = None
        if check_result.baseline_manifest is not None:
            assert req.server_name is not None
            baseline_admission = BaselineAdmission(
                server_name=req.server_name,
                description=form.description,
                manifest=check_result.baseline_manifest,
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
            baseline=baseline_admission,
        )
        return PreflightResponse(
            admission_id=admission.admission_id,
            operation_id=operation_id,
            ip=form.ip,
            user=form.user,
        )

    @app.delete(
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

    # ------------------------------------------------------------------
    # Session Commands, Registry, Snapshot, SSE Stream, and Feedback
    # ------------------------------------------------------------------

    @app.post(
        "/sessions",
        response_model=CommandReceipt,
        responses={
            200: {"model": CommandReceipt},
            409: {"model": ErrorDetailResponse},
            422: {"model": ValidationErrorResponse},
        },
        tags=["sessions"],
    )
    async def create_session(req: CreateSessionRequest) -> CommandReceipt:
        return await services.session_manager.create_session(req)

    @app.post(
        "/sessions/{sid}/input",
        response_model=CommandReceipt,
        responses={
            200: {"model": CommandReceipt},
            404: {"model": ErrorDetailResponse},
            409: {"model": ErrorDetailResponse},
            422: {"model": ValidationErrorResponse},
        },
        tags=["sessions"],
    )
    async def submit_session_input(
        sid: Annotated[str, Path(min_length=1)],
        req: SessionInputRequest,
    ) -> CommandReceipt:
        return await services.session_manager.submit_input(sid, req)

    @app.get(
        "/sessions",
        response_model=ChatRegistryResponse,
        responses={
            200: {"model": ChatRegistryResponse},
            500: {"model": ErrorDetailResponse},
        },
        tags=["sessions"],
    )
    async def list_sessions() -> ChatRegistryResponse | JSONResponse:
        try:
            return await services.session_manager.get_chat_registry()
        except JournalStorageError:
            return JSONResponse(
                status_code=500,
                content=ErrorDetailResponse(
                    code="storage_unavailable",
                    message=INTERNAL_ERROR_USER_MESSAGE,
                ).model_dump(),
            )

    @app.get(
        "/sessions/{sid}",
        response_model=SessionSnapshotResponse,
        responses={
            200: {"model": SessionSnapshotResponse},
            404: {"model": ErrorDetailResponse},
            500: {"model": ErrorDetailResponse},
        },
        tags=["sessions"],
    )
    async def get_session_snapshot(
        sid: Annotated[str, Path(min_length=1)],
    ) -> SessionSnapshotResponse | JSONResponse:
        try:
            return await services.session_manager.get_snapshot(sid)
        except JournalStorageError:
            return JSONResponse(
                status_code=500,
                content=ErrorDetailResponse(
                    code="storage_unavailable",
                    message=INTERNAL_ERROR_USER_MESSAGE,
                ).model_dump(),
            )

    @app.get(
        "/sessions/{sid}/events",
        response_class=StreamingResponse,
        responses={
            200: {
                "description": "Unidirectional text/event-stream of public session events.",
                "content": {
                    "text/event-stream": {
                        "schema": {"$ref": "#/components/schemas/PublicEventData"}
                    }
                },
            },
            404: {"model": ErrorDetailResponse},
            409: {"model": ErrorDetailResponse},
        },
        tags=["sessions"],
    )
    async def stream_session_events(
        request: Request,
        sid: Annotated[str, Path(min_length=1)],
        after: int | None = Query(default=None),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        effective_after = _parse_effective_sse_cursor(last_event_id=last_event_id, after=after)
        backlog, queue = await services.session_manager.subscribe_events(
            sid,
            after_cursor=effective_after,
        )

        async def event_stream() -> AsyncIterator[str]:
            last_sent_seq = effective_after
            try:
                for ev in backlog:
                    if ev.seq <= last_sent_seq:
                        continue
                    last_sent_seq = ev.seq
                    yield format_sse_event(ev)
                    if ev.event_type == "closed":
                        return

                if queue is None:
                    return

                while True:
                    if await request.is_disconnected():
                        return
                    try:
                        ev_next = await asyncio.wait_for(
                            queue.get(),
                            timeout=services.sse_keepalive_seconds,
                        )
                    except TimeoutError:
                        if await request.is_disconnected():
                            return
                        yield ": keepalive\n\n"
                        continue

                    if ev_next is None:
                        return
                    if ev_next.seq <= last_sent_seq:
                        continue
                    last_sent_seq = ev_next.seq
                    yield format_sse_event(ev_next)
                    if ev_next.event_type == "closed":
                        return
            finally:
                if queue is not None:
                    await services.session_manager.unsubscribe_events(sid, queue)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers=_SSE_HEADERS,
        )

    @app.post(
        "/sessions/{sid}/feedback",
        response_model=FeedbackResponse,
        responses={
            200: {"model": FeedbackResponse},
            404: {"model": ErrorDetailResponse},
            409: {"model": ErrorDetailResponse},
            422: {"model": ErrorDetailResponse | ValidationErrorResponse},
            500: {"model": ErrorDetailResponse},
        },
        tags=["sessions"],
    )
    async def submit_feedback(
        sid: Annotated[str, Path(min_length=1)],
        req: FeedbackRequest,
    ) -> FeedbackResponse | JSONResponse:
        try:
            receipt = services.journal.record_feedback(
                sid,
                command_id=req.command_id,
                message_id=req.message_id,
                rating=req.rating,
                comment=req.comment,
            )
        except FeedbackConflictError:
            return JSONResponse(
                status_code=409,
                content=ErrorDetailResponse(
                    code="feedback_conflict",
                    message="Отзыв с этим command_id уже сохранён с другим содержимым.",
                ).model_dump(),
            )
        except JournalNotFoundError as exc:
            err_msg = str(exc)
            code = "message_not_found" if "message" in err_msg.lower() else "session_not_found"
            return JSONResponse(
                status_code=404,
                content=ErrorDetailResponse(
                    code=code,
                    message="Указанная сессия или ответ ассистента не найдены.",
                ).model_dump(),
            )
        except JournalValidationError:
            return JSONResponse(
                status_code=422,
                content=ErrorDetailResponse(
                    code="invalid_feedback",
                    message="Оценить можно только выданный ответ ассистента этой сессии.",
                ).model_dump(),
            )
        except JournalStorageError:
            return JSONResponse(
                status_code=500,
                content=ErrorDetailResponse(
                    code="storage_unavailable",
                    message=INTERNAL_ERROR_USER_MESSAGE,
                ).model_dump(),
            )

        rec = receipt.record
        return FeedbackResponse(
            session_id=rec.session_id,
            command_id=rec.command_id,
            message_id=rec.message_id,
            rating=rec.rating,  # type: ignore[arg-type]
            comment=rec.comment,
            ts=rec.ts,
        )

    # ------------------------------------------------------------------
    # Internal Eval-Only Sandbox Control Routes (U-P10, hidden from OpenAPI)
    # ------------------------------------------------------------------

    if effective_env == "eval":

        @app.get(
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

        @app.post(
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
                services.journal.reset_runtime_state()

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

                # 3. Single atomic immediate_transaction: wipe all 6 tables (FK-safe order) & seed.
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
                    safe_msg = _scrub_with_secrets(exc.message, raw_secrets)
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

    # Read-Only Operator Dashboard API (O-05 / RD-008 item 4, hidden from OpenAPI)
    app.include_router(
        build_operator_router(
            services,
            effective_env="eval" if effective_env == "eval" else "client",
        )
    )

    _attach_custom_openapi(app)

    _favicon_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 36 36" fill="none">'
        '<path d="M2 10.5 18 2l16 8.5L18 19Z" fill="#215fd0"/>'
        '<path d="M2 15.2 18 23l16-7.8v5L18 28 2 20.2Z" fill="#376fde"/>'
        '<path d="M2 24 18 31.6 34 24v3.8L18 35 2 27.8Z" fill="#183959"/>'
        '<path d="m12 10.6 6-3.1 6 3.1-6 3.2Z" fill="white"/>'
        "</svg>"
    )

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        return Response(
            content=_favicon_svg,
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    if effective_static_dir is not None:
        index_html = effective_static_dir / "index.html"
        if index_html.is_file():

            @app.get("/operator", include_in_schema=False)
            @app.get("/operator/{subpath:path}", include_in_schema=False)
            async def operator_spa(subpath: str = "") -> FileResponse:
                _ = subpath
                return FileResponse(index_html, headers=_NO_STORE_HEADERS)

        app.mount(
            "/",
            StaticFiles(directory=str(effective_static_dir), html=True),
            name="static",
        )
    return app


__all__ = [
    "AppServices",
    "ResettableBudgetRegistry",
    "create_app",
    "format_sse_event",
]
