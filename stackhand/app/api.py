"""U03: FastAPI public REST & SSE API for Stackhand servers, sessions, history, and feedback."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path as FilePath
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

from fastapi import FastAPI, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine

from stackhand.app._routers.errors import register_exception_handlers
from stackhand.app._routers.openapi import attach_custom_openapi
from stackhand.app._routers.sandbox import build_sandbox_router
from stackhand.app._routers.servers import build_servers_router
from stackhand.app._routers.sessions import build_sessions_router
from stackhand.app.config import (
    AppRuntimeConfig,
    close_logger_handlers,
    configure_json_file_logger,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    AllowAllPreflightChecker,
    CleanServerRemover,
    LangGraphSessionRunner,
    PreflightChecker,
    ServerRemover,
    SessionGraphRunner,
    SuccessToolkitInstaller,
    ToolkitInstaller,
)
from stackhand.app.install import DEFAULT_UNINSTALL_TIMEOUT_S
from stackhand.app.journal import JournalStore, PublicStreamEvent
from stackhand.app.operator_api import build_operator_router
from stackhand.app.removal import ServerDeletionService
from stackhand.app.servers import ServerRepository, validate_server_form
from stackhand.app.sessions import SessionManager
from stackhand.app.telemetry import TelemetryRecorder

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}

_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 36 36" fill="none">'
    '<path d="M2 10.5 18 2l16 8.5L18 19Z" fill="#215fd0"/>'
    '<path d="M2 15.2 18 23l16-7.8v5L18 28 2 20.2Z" fill="#376fde"/>'
    '<path d="M2 24 18 31.6 34 24v3.8L18 35 2 27.8Z" fill="#183959"/>'
    '<path d="m12 10.6 6-3.1 6 3.1-6 3.2Z" fill="white"/>'
    "</svg>"
)

# Keep imported at module level so tests monkeypatching ``stackhand.app.api.validate_server_form`` work.
_ = validate_server_form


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
    close_telemetry_on_shutdown: bool = False,
    dispose_engine_on_shutdown: bool = False,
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
        if (owns_telemetry or close_telemetry_on_shutdown) and services.telemetry is not None:
            services.telemetry.shutdown()
        elif services.telemetry is not None:
            services.telemetry.force_flush()
        if (owns_logger or close_logger_on_shutdown) and services.app_logger is not None:
            close_logger_handlers(services.app_logger)
        if dispose_engine_on_shutdown:
            services.engine.dispose()

    app = FastAPI(
        title="Stackhand Public API",
        version="0.4.0",
        description="Public REST and SSE API for Stackhand server inventory and background agent sessions.",
        lifespan=lifespan,
    )
    app.state.services = services

    register_exception_handlers(app)
    app.include_router(build_servers_router(services))
    app.include_router(build_sessions_router(services, format_event=format_sse_event))

    if effective_env == "eval":
        app.include_router(build_sandbox_router(services))

    # Read-Only Operator Dashboard API (O-05 / RD-008 item 4, hidden from OpenAPI)
    app.include_router(
        build_operator_router(
            services,
            effective_env="eval" if effective_env == "eval" else "client",
        )
    )

    attach_custom_openapi(app)

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        return Response(
            content=_FAVICON_SVG,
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
