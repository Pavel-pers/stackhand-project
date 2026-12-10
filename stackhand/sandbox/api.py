"""S03. Standalone FastAPI application for Stackhand Sandbox Control Plane (127.0.0.1:8090)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path as FilePath
from typing import Annotated, Any

from fastapi import Body, FastAPI, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from stackhand.app.journal import scrub_secret_text
from stackhand.sandbox.engine import LiveApplyBackend
from stackhand.sandbox.jobs import (
    ApplyBackend,
    ApplyConflictError,
    DryRunApplyBackend,
    JobManager,
)
from stackhand.sandbox.matrix import build_handles_matrix
from stackhand.sandbox.models import (
    VALID_CAFE_COUNTS,
    AppliedStateSnapshot,
    ApplyJobState,
    ApplyStepEvent,
    ConnectionMode,
    ForbiddenHostError,
    HandlesMatrixResponse,
    PresetsCatalogResponse,
    RestoreStandIRequest,
    SandboxDesiredState,
    SandboxErrorResponse,
    SandboxStatusResponse,
    StandId,
    StandsListResponse,
    ValidationIssue,
    ValidationResponse,
    format_pydantic_loc,
    validate_desired_state,
)
from stackhand.sandbox.presets import (
    build_presets_catalog,
    build_stand_defaults,
    list_stands,
)
from stackhand.sandbox.stackhand_sync import StackhandClientModeError
from stackhand.sandbox.status import DEFAULT_OLLAMA_URL, DEFAULT_STACKHAND_URL, StatusChecker

REPO_ROOT = FilePath(__file__).resolve().parents[2]
DEFAULT_SANDBOX_STATIC_DIR = REPO_ROOT / "frontend-sandbox" / "dist"

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}

_SANDBOX_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 36 36" fill="none">'
    '<rect width="36" height="36" rx="8" fill="#1e293b"/>'
    '<path d="M8 12.5 18 7l10 5.5v11L18 29 8 23.5v-11Z" fill="#f59e0b" fill-opacity="0.2" '
    'stroke="#f59e0b" stroke-width="2"/>'
    '<path d="m14 15 4-2.2 4 2.2v4.4L18 21.6 14 19.4V15Z" fill="#f59e0b"/>'
    "</svg>"
)


_RESTORE_STAND_I_BODY: Any = Body(default_factory=RestoreStandIRequest)


@dataclass
class SandboxServices:
    """Service container attached to ``app.state.sandbox_services`` for wiring & S-P2/test access."""

    job_manager: JobManager
    status_checker: StatusChecker
    topology_path: FilePath | None = None
    stackhand_url: str = DEFAULT_STACKHAND_URL
    stackhand_db: FilePath | None = None
    ollama_url: str = DEFAULT_OLLAMA_URL
    static_dir: FilePath | None = None
    dry_run: bool = True
    sse_keepalive_seconds: float = 15.0


def resolve_default_sandbox_static_dir(static_dir: FilePath | str | None = None) -> FilePath | None:
    """Return built ``frontend-sandbox/dist`` directory when it exists with ``index.html``."""
    candidate = FilePath(static_dir) if static_dir is not None else DEFAULT_SANDBOX_STATIC_DIR
    if candidate.is_dir() and (candidate / "index.html").is_file():
        return candidate
    return None


def format_step_sse_event(event: ApplyStepEvent) -> str:
    """Format one ``ApplyStepEvent`` as an SSE frame."""
    payload = event.model_dump_json()
    return f"id: {event.seq}\nevent: step\ndata: {payload}\n\n"


def format_job_complete_sse_event(job: ApplyJobState) -> str:
    """Format terminal ``ApplyJobState`` snapshot as a closing SSE ``complete`` frame."""
    payload = job.model_dump_json()
    return f"event: complete\ndata: {payload}\n\n"


def _russian_pydantic_message(err: Mapping[str, Any]) -> str:
    err_type = str(err.get("type", "value_error"))
    raw_msg = str(err.get("msg", "Некорректное значение поля."))
    raw_ctx = err.get("ctx")
    ctx: Mapping[str, Any] = raw_ctx if isinstance(raw_ctx, Mapping) else {}

    if err_type == "json_invalid":
        return "Некорректный формат JSON в теле запроса."
    if err_type == "missing":
        return "Обязательное поле отсутствует."
    if err_type == "extra_forbidden":
        return "Передано неизвестное поле, не предусмотренное схемой песочницы."
    if err_type == "greater_than_equal" and "ge" in ctx:
        return f"Значение должно быть не меньше {ctx['ge']}."
    if err_type == "less_than_equal" and "le" in ctx:
        return f"Значение должно быть не больше {ctx['le']}."
    if err_type == "greater_than" and "gt" in ctx:
        return f"Значение должно быть строго больше {ctx['gt']}."
    if err_type == "less_than" and "lt" in ctx:
        return f"Значение должно быть строго меньше {ctx['lt']}."
    if err_type == "literal_error" and "expected" in ctx:
        return f"Недопустимое значение; ожидается одно из: {ctx['expected']}."
    if err_type == "string_too_short" and "min_length" in ctx:
        return f"Строка не может быть короче {ctx['min_length']} символов."
    if err_type in ("int_parsing", "int_type"):
        return "Ожидается целое число."
    if err_type in ("float_parsing", "float_type"):
        return "Ожидается число."
    raw_msg = raw_msg.removeprefix("Value error, ")
    return scrub_secret_text(raw_msg)


def _format_request_validation_issues(exc: RequestValidationError) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for err in exc.errors():
        raw_loc = err.get("loc", ())
        path = format_pydantic_loc(raw_loc)
        code = str(err.get("type", "value_error"))
        msg = _russian_pydantic_message(err)
        issues.append(ValidationIssue(path=path, code=code, message=msg))
    return issues


def create_sandbox_app(
    *,
    backend: ApplyBackend | None = None,
    status_checker: StatusChecker | None = None,
    topology_path: FilePath | str | None = None,
    static_dir: FilePath | str | None = None,
    stackhand_url: str = DEFAULT_STACKHAND_URL,
    stackhand_db: FilePath | str | None = None,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    dry_run: bool = True,
    sse_keepalive_seconds: float = 15.0,
) -> FastAPI:
    """Create the standalone FastAPI application for Stackhand Sandbox Control Plane."""
    effective_topo = FilePath(topology_path) if topology_path is not None else None
    effective_db = FilePath(stackhand_db) if stackhand_db is not None else None
    effective_backend: ApplyBackend
    if backend is not None:
        effective_backend = backend
    elif dry_run:
        effective_backend = DryRunApplyBackend()
    else:
        effective_backend = LiveApplyBackend(
            stackhand_url=stackhand_url,
            stackhand_db=effective_db,
            topology_path=effective_topo,
        )
    effective_dry_run = effective_backend.is_dry_run if backend is not None else dry_run
    effective_static = resolve_default_sandbox_static_dir(static_dir)

    effective_status = (
        status_checker
        if status_checker is not None
        else StatusChecker(
            stackhand_url=stackhand_url,
            ollama_url=ollama_url,
            dry_run=effective_dry_run,
        )
    )
    job_manager = JobManager(effective_backend)

    services = SandboxServices(
        job_manager=job_manager,
        status_checker=effective_status,
        topology_path=effective_topo,
        stackhand_url=stackhand_url,
        stackhand_db=effective_db,
        ollama_url=ollama_url,
        static_dir=effective_static,
        dry_run=effective_dry_run,
        sse_keepalive_seconds=sse_keepalive_seconds,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await services.job_manager.shutdown()

    app = FastAPI(
        title="Stackhand Sandbox Control Plane",
        version="0.1.0",
        description=(
            "Отдельный сервис управления тестовыми стендами Stackhand (M, I, K, K-20), "
            "матрицей 36 ручек H и декларативным состоянием серверов."
        ),
        lifespan=lifespan,
    )
    app.state.sandbox_services = services

    # ------------------------------------------------------------------
    # Exception Handlers (422 Russian paths, 403 ForbiddenHost, 409 Conflict)
    # ------------------------------------------------------------------

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        issues = _format_request_validation_issues(exc)
        payload = ValidationResponse(valid=False, issues=issues)
        return JSONResponse(status_code=422, content=payload.model_dump(), headers=_NO_STORE_HEADERS)

    @app.exception_handler(ForbiddenHostError)
    async def handle_forbidden_host_error(
        _request: Request,
        exc: ForbiddenHostError,
    ) -> JSONResponse:
        payload = SandboxErrorResponse(
            code="forbidden_host",
            message=scrub_secret_text(str(exc)),
        )
        return JSONResponse(status_code=403, content=payload.model_dump(), headers=_NO_STORE_HEADERS)

    @app.exception_handler(ApplyConflictError)
    async def handle_apply_conflict_error(
        _request: Request,
        exc: ApplyConflictError,
    ) -> JSONResponse:
        payload = SandboxErrorResponse(
            code="apply_conflict",
            message=scrub_secret_text(str(exc)),
        )
        return JSONResponse(status_code=409, content=payload.model_dump(), headers=_NO_STORE_HEADERS)

    @app.exception_handler(StackhandClientModeError)
    async def handle_stackhand_client_mode_error(
        _request: Request,
        exc: StackhandClientModeError,
    ) -> JSONResponse:
        payload = SandboxErrorResponse(
            code="stackhand_client_mode",
            message=scrub_secret_text(str(exc)),
        )
        return JSONResponse(status_code=409, content=payload.model_dump(), headers=_NO_STORE_HEADERS)

    # ------------------------------------------------------------------
    # Endpoints
    # ------------------------------------------------------------------

    @app.get(
        "/api/stands",
        response_model=StandsListResponse,
        tags=["stands"],
    )
    async def get_stands() -> StandsListResponse:
        return list_stands()

    @app.get(
        "/api/stands/{stand_id}/defaults",
        response_model=SandboxDesiredState,
        responses={
            200: {"model": SandboxDesiredState},
            422: {"model": ValidationResponse},
        },
        tags=["stands"],
    )
    async def get_stand_defaults(
        stand_id: StandId,
        connection_mode: Annotated[ConnectionMode, Query()] = "public",
        cafe_count: Annotated[int, Query()] = 20,
    ) -> SandboxDesiredState | JSONResponse:
        if stand_id == "K-20" and cafe_count not in VALID_CAFE_COUNTS:
            allowed = ", ".join(str(v) for v in VALID_CAFE_COUNTS)
            return JSONResponse(
                status_code=422,
                content=ValidationResponse(
                    valid=False,
                    issues=[
                        ValidationIssue(
                            path="cafe_count",
                            code="invalid_cafe_count",
                            message=(
                                f"Для стенда K-20 параметр cafe_count должен быть одним из "
                                f"{{{allowed}}}, получено {cafe_count}."
                            ),
                        )
                    ],
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )
        return build_stand_defaults(
            stand_id,
            connection_mode=connection_mode,
            cafe_count=cafe_count,
            topology_path=services.topology_path,
        )

    @app.get(
        "/api/handles-matrix",
        response_model=HandlesMatrixResponse,
        tags=["catalog"],
    )
    async def get_handles_matrix() -> HandlesMatrixResponse:
        return build_handles_matrix()

    @app.get(
        "/api/presets",
        response_model=PresetsCatalogResponse,
        tags=["presets"],
    )
    async def get_presets(
        connection_mode: Annotated[ConnectionMode, Query()] = "public",
    ) -> PresetsCatalogResponse:
        return build_presets_catalog(
            connection_mode=connection_mode,
            topology_path=services.topology_path,
        )

    @app.get(
        "/api/status",
        response_model=SandboxStatusResponse,
        tags=["status"],
    )
    async def get_status(response: Response) -> SandboxStatusResponse:
        response.headers["Cache-Control"] = "no-store"
        return await services.status_checker.check_all()

    @app.get(
        "/api/state",
        response_model=AppliedStateSnapshot,
        tags=["state"],
    )
    async def get_state(response: Response) -> AppliedStateSnapshot:
        response.headers["Cache-Control"] = "no-store"
        return services.job_manager.get_state_snapshot()

    @app.post(
        "/api/validate",
        response_model=ValidationResponse,
        responses={
            200: {"model": ValidationResponse},
            403: {"model": SandboxErrorResponse},
            422: {"model": ValidationResponse},
        },
        tags=["apply"],
    )
    async def validate_state(state: SandboxDesiredState) -> ValidationResponse | JSONResponse:
        issues = validate_desired_state(state, topology_path=services.topology_path)
        if issues:
            return JSONResponse(
                status_code=422,
                content=ValidationResponse(valid=False, issues=issues).model_dump(),
                headers=_NO_STORE_HEADERS,
            )
        return ValidationResponse(valid=True, issues=[])

    @app.post(
        "/api/apply",
        status_code=202,
        response_model=ApplyJobState,
        responses={
            202: {"model": ApplyJobState},
            403: {"model": SandboxErrorResponse},
            409: {"model": SandboxErrorResponse},
            422: {"model": ValidationResponse},
        },
        tags=["apply"],
    )
    async def apply_state(state: SandboxDesiredState) -> ApplyJobState | JSONResponse:
        issues = validate_desired_state(state, topology_path=services.topology_path)
        if issues:
            return JSONResponse(
                status_code=422,
                content=ValidationResponse(valid=False, issues=issues).model_dump(),
                headers=_NO_STORE_HEADERS,
            )
        return await services.job_manager.start_apply(state)

    @app.post(
        "/api/restore-stand-i",
        status_code=202,
        response_model=ApplyJobState,
        responses={
            202: {"model": ApplyJobState},
            409: {"model": SandboxErrorResponse},
            422: {"model": ValidationResponse},
        },
        tags=["apply"],
    )
    async def restore_stand_i(
        req: RestoreStandIRequest = _RESTORE_STAND_I_BODY,
    ) -> ApplyJobState:
        stand_i_state = build_stand_defaults(
            "I",
            connection_mode=req.connection_mode,
            topology_path=services.topology_path,
        )
        return await services.job_manager.start_restore_stand_i(stand_i_state)

    @app.get(
        "/api/jobs/{job_id}",
        response_model=ApplyJobState,
        responses={
            200: {"model": ApplyJobState},
            404: {"model": SandboxErrorResponse},
        },
        tags=["jobs"],
    )
    async def get_job(
        job_id: Annotated[str, Path(min_length=1)],
    ) -> ApplyJobState | JSONResponse:
        job = services.job_manager.get_job(job_id)
        if job is None:
            return JSONResponse(
                status_code=404,
                content=SandboxErrorResponse(
                    code="job_not_found",
                    message=f"Задача применения {job_id!r} не найдена.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )
        return job

    @app.get(
        "/api/jobs/{job_id}/events",
        responses={
            200: {"content": {"text/event-stream": {}}},
            404: {"model": SandboxErrorResponse},
        },
        tags=["jobs"],
    )
    async def stream_job_events(
        request: Request,
        job_id: Annotated[str, Path(min_length=1)],
    ) -> Response:
        try:
            backlog, queue = services.job_manager.subscribe(job_id)
        except KeyError:
            return JSONResponse(
                status_code=404,
                content=SandboxErrorResponse(
                    code="job_not_found",
                    message=f"Задача применения {job_id!r} не найдена.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        async def event_stream() -> AsyncIterator[str]:
            last_seq = 0
            try:
                for ev in backlog:
                    if ev.seq <= last_seq:
                        continue
                    last_seq = ev.seq
                    yield format_step_sse_event(ev)

                if queue is not None:
                    while True:
                        if await request.is_disconnected():
                            return
                        try:
                            next_ev = await asyncio.wait_for(
                                queue.get(),
                                timeout=services.sse_keepalive_seconds,
                            )
                        except TimeoutError:
                            if await request.is_disconnected():
                                return
                            yield ": keepalive\n\n"
                            continue

                        if next_ev is None:
                            break
                        if next_ev.seq <= last_seq:
                            continue
                        last_seq = next_ev.seq
                        yield format_step_sse_event(next_ev)

                final_job = services.job_manager.get_job(job_id)
                if final_job is not None:
                    yield format_job_complete_sse_event(final_job)
            finally:
                if queue is not None:
                    services.job_manager.unsubscribe(job_id, queue)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers=_SSE_HEADERS,
        )

    @app.get("/favicon.ico", include_in_schema=False)
    async def sandbox_favicon() -> Response:
        return Response(
            content=_SANDBOX_FAVICON_SVG,
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    if effective_static is not None:
        app.mount(
            "/",
            StaticFiles(directory=str(effective_static), html=True),
            name="sandbox-static",
        )

    return app


__all__ = [
    "DEFAULT_SANDBOX_STATIC_DIR",
    "SandboxServices",
    "create_sandbox_app",
    "format_job_complete_sse_event",
    "format_step_sse_event",
    "resolve_default_sandbox_static_dir",
]
