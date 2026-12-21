"""Public session commands, registry, snapshots, SSE event stream, and feedback routes."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Header, Path, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    FeedbackConflictError,
    JournalNotFoundError,
    JournalStorageError,
    JournalValidationError,
    PublicStreamEvent,
)
from stackhand.app.schemas import (
    ChatRegistryResponse,
    CommandReceipt,
    CreateSessionRequest,
    ErrorDetailResponse,
    FeedbackRequest,
    FeedbackResponse,
    SessionInputRequest,
    SessionSnapshotResponse,
    ValidationErrorResponse,
)
from stackhand.app.sessions import SessionConflictError

if TYPE_CHECKING:
    from stackhand.app.api import AppServices

_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}
_STRICT_NON_NEGATIVE_INT_RE = re.compile(r"^\d+$")


def parse_effective_sse_cursor(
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


def build_sessions_router(
    services: AppServices,
    *,
    format_event: Callable[[PublicStreamEvent], str],
) -> APIRouter:
    """Build the public ``/sessions`` router bound to ``services``."""
    router = APIRouter()

    @router.post(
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

    @router.post(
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

    @router.get(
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

    @router.get(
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

    @router.get(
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
        effective_after = parse_effective_sse_cursor(last_event_id=last_event_id, after=after)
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
                    yield format_event(ev)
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
                    yield format_event(ev_next)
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

    @router.post(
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

    return router


__all__ = ["build_sessions_router", "parse_effective_sse_cursor"]
