"""U04: Single-active-session in-process manager, idempotent receipts, and SSE fan-out."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import uuid4

from stackhand.agents.roles import allowed_inputs_for_wait
from stackhand.agents.types import CloseReason, GraphMode
from stackhand.app.graph_adapter import (
    BaselineAdmission,
    GraphCompletedResult,
    GraphInterruptResult,
    LangGraphSessionRunner,
    SessionGraphRunner,
    SessionRuntimeContext,
    SuccessToolkitInstaller,
    ToolkitInstaller,
    make_default_add_initial_state,
    make_default_work_initial_state,
    make_wait_id,
)
from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    ActiveRequestHandle,
    JournalNotFoundError,
    JournalStorageError,
    JournalStore,
    PublicStreamEvent,
)
from stackhand.app.schemas import (
    ChatRegistryEntryResponse,
    ChatRegistryResponse,
    ClosedEventData,
    CommandReceipt,
    ConfirmInput,
    CreateSessionRequest,
    DeclineInput,
    PendingWait,
    PromptInput,
    PublicEventData,
    PublicEventEnvelope,
    RemarkInput,
    ReplyInput,
    SessionInputRequest,
    SessionSnapshotResponse,
    StatusEventData,
    StopInput,
)
from stackhand.app.servers import (
    ServerFormInput,
    ServerReadError,
    ServerRepository,
    TransportCredentials,
    form_to_transport_credentials,
    validate_card_draft,
)

# ---------------------------------------------------------------------------
# Manager Exceptions (mapped to HTTP 404 / 409 in api.py)
# ---------------------------------------------------------------------------


class SessionManagerError(Exception):
    """Base error raised by ``SessionManager``."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


class SessionNotFoundError(SessionManagerError, LookupError):
    """Raised when a session ID does not exist in memory or SQLite journal (HTTP 404)."""

    def __init__(self, session_id: str) -> None:
        super().__init__("session_not_found", f"Сессия {session_id!r} не найдена.")


class SessionConflictError(SessionManagerError):
    """Raised on admission, replacement, wait, command, or cursor conflicts (HTTP 409)."""


# ---------------------------------------------------------------------------
# Internal In-Process Records (lost cleanly on process restart)
# ---------------------------------------------------------------------------

INSTALL_STATUS_TEXT = "Устанавливаю компоненты мониторинга…"
STOPPED_USER_MESSAGE = "Работа остановлена инженером."
REPLACED_USER_MESSAGE = "Чат закрыт в связи с переходом к новому чату."
DECLINED_USER_MESSAGE = "Добавление сервера отменено инженером."


@dataclass
class AdmissionRecord:
    """One-time onboarding admission linking ``admission_id`` to validated form snapshot."""

    admission_id: str
    operation_id: str
    form: ServerFormInput
    applicable_profiles: tuple[str, ...] = ("host",)
    consumed: bool = False
    baseline: BaselineAdmission | None = None


@dataclass(frozen=True)
class _CreateReceiptEntry:
    fingerprint: tuple[str, str | None, str | None]
    receipt: CommandReceipt


@dataclass(frozen=True)
class _InputReceiptEntry:
    fingerprint: dict[str, Any]
    receipt: CommandReceipt


@dataclass
class _LiveSession:
    session_id: str
    mode: GraphMode
    operation_id: str | None = None
    preflight_operation_id: str | None = None
    transport_credentials: TransportCredentials | None = None
    form_description: str | None = None
    baseline_admission: BaselineAdmission | None = None
    cursor: int = 0
    pending: PendingWait | None = None
    can_stop: bool = True
    protected_install: bool = False
    last_card_revision: int | None = None
    current_status: StatusEventData | None = None
    closed_reason: CloseReason | None = None
    cancel_reason: CloseReason | None = None
    shutting_down: bool = False
    graph_started: bool = False
    task: asyncio.Task[None] | None = None
    active_request: ActiveRequestHandle | None = None
    last_assistant_message_id: str | None = None
    all_public_events: list[PublicStreamEvent] = field(default_factory=list)
    history_events: list[PublicStreamEvent] = field(default_factory=list)
    input_receipts: dict[str, _InputReceiptEntry] = field(default_factory=dict)
    subscribers: set[asyncio.Queue[PublicStreamEvent | None]] = field(default_factory=set)

    @property
    def is_closed(self) -> bool:
        return self.closed_reason is not None


def _public_event_to_envelope(ev: PublicStreamEvent) -> PublicEventEnvelope:
    return PublicEventEnvelope.model_validate({"seq": ev.seq, "data": ev.data})


# ---------------------------------------------------------------------------
# SessionManager (U04)
# ---------------------------------------------------------------------------


class SessionManager:
    """Manages at most one active session in-process with detached LangGraph background tasks.

    Atomic in-process critical sections cover command idempotency lookup, admission checks,
    replacement transitions, wait consumption, receipt persistence, and protected-install
    locking. Slow host I/O, LLM/graph execution, and SSE streaming execute strictly outside
    ``self._lock``.
    """

    def __init__(
        self,
        *,
        server_repo: ServerRepository,
        journal: JournalStore,
        runner: SessionGraphRunner | None = None,
        installer: ToolkitInstaller | None = None,
        clock_fn: Callable[[], datetime | str] | None = None,
        clock_source: str | None = None,
    ) -> None:
        self._server_repo = server_repo
        self._journal = journal
        self._runner: SessionGraphRunner = runner or LangGraphSessionRunner()
        self._installer: ToolkitInstaller = installer or SuccessToolkitInstaller()
        self._clock_fn = clock_fn
        self._clock_source = clock_source
        self._lock = asyncio.Lock()
        self._reset_lock = asyncio.Lock()
        self._resetting: bool = False
        self._admissions: dict[str, AdmissionRecord] = {}
        self._create_receipts: dict[str, _CreateReceiptEntry] = {}
        self._sessions: dict[str, _LiveSession] = {}
        self._active_session: _LiveSession | None = None

    def _next_event_ts(self) -> tuple[datetime | str | None, str | None]:
        if self._clock_fn is not None:
            return self._clock_fn(), self._clock_source or "scenario_clock"
        return None, self._clock_source

    @property
    def runner(self) -> SessionGraphRunner:
        return self._runner

    @property
    def installer(self) -> ToolkitInstaller:
        return self._installer

    @property
    def active_session_id(self) -> str | None:
        if self._active_session is not None and not self._active_session.is_closed:
            return self._active_session.session_id
        return None

    def _is_protected_install_locked(self) -> bool:
        active = self._active_session
        if active is None or active.is_closed:
            return False
        return bool(active.protected_install or not active.can_stop)

    @property
    def is_protected_install(self) -> bool:
        return self._is_protected_install_locked()

    async def get_sandbox_status_state(self) -> tuple[str | None, bool]:
        """Atomically snapshot ``(active_session_id, protected_install)`` under ``self._lock``."""
        async with self._lock:
            return self.active_session_id, self._is_protected_install_locked()

    # ------------------------------------------------------------------
    # Preflight Admission Registry
    # ------------------------------------------------------------------

    async def register_admission(
        self,
        *,
        operation_id: str,
        form: ServerFormInput,
        applicable_profiles: tuple[str, ...] = ("host",),
        baseline: BaselineAdmission | None = None,
    ) -> AdmissionRecord:
        """Store a one-time onboarding admission bound to a verified form snapshot."""
        admission_id = f"adm-{uuid4().hex}"
        record = AdmissionRecord(
            admission_id=admission_id,
            operation_id=operation_id,
            form=form,
            applicable_profiles=applicable_profiles,
            consumed=False,
            baseline=baseline,
        )
        async with self._lock:
            if self._resetting:
                raise SessionConflictError(
                    "sandbox_reset_in_progress",
                    "Выполняется сброс стенда; повторите запрос после завершения.",
                )
            self._admissions[admission_id] = record
        return record

    async def is_admission_available(self, admission_id: str) -> bool:
        """Return True iff ``admission_id`` exists and has not been consumed."""
        async with self._lock:
            rec = self._admissions.get(admission_id)
            return rec is not None and not rec.consumed

    # ------------------------------------------------------------------
    # POST /sessions (atomic create / replace with process-wide command_id)
    # ------------------------------------------------------------------

    async def create_session(self, req: CreateSessionRequest) -> CommandReceipt:
        """Create a ``work`` or ``add`` session, optionally replacing the active session."""
        fingerprint = (req.mode, req.admission_id, req.replace_session_id)
        async with self._lock:
            if self._resetting:
                raise SessionConflictError(
                    "sandbox_reset_in_progress",
                    "Выполняется сброс стенда; повторите запрос после завершения.",
                )
            # 1. Process-wide command_id lookup FIRST (even after close or consumed admission!).
            existing = self._create_receipts.get(req.command_id)
            if existing is not None:
                if existing.fingerprint == fingerprint:
                    return existing.receipt
                raise SessionConflictError(
                    "command_conflict",
                    "Команда создания с этим command_id уже принята с другим содержимым.",
                )

            # 2. Validate admission_id applicability before touching active session.
            admission: AdmissionRecord | None = None
            if req.mode == "work":
                if req.admission_id is not None:
                    raise SessionConflictError(
                        "admission_not_allowed",
                        "Допуск admission_id применим только к сессии добавления сервера.",
                    )
            else:
                if req.admission_id is None:
                    raise SessionConflictError(
                        "invalid_admission",
                        "Для добавления сервера требуется действующий admission_id.",
                    )
                admission = self._admissions.get(req.admission_id)
                if admission is None:
                    raise SessionConflictError(
                        "invalid_admission",
                        "Указанный admission_id не найден.",
                    )
                if admission.consumed:
                    raise SessionConflictError(
                        "admission_consumed",
                        "Указанный admission_id уже использован.",
                    )

            # 3. Validate active session replacement and protected installation guard.
            active = self._active_session
            if active is not None and not active.is_closed:
                if active.protected_install:
                    raise SessionConflictError(
                        "protected_phase",
                        "Нельзя заменить чат во время защищённой фазы установки.",
                    )
                if req.replace_session_id != active.session_id:
                    raise SessionConflictError(
                        "replace_session_mismatch",
                        "Для замены активного чата требуется подтверждённый replace_session_id текущей сессии.",
                    )
            elif req.replace_session_id is not None:
                raise SessionConflictError(
                    "replace_session_mismatch",
                    "Активный чат отсутствует; replace_session_id не совпадает с текущим состоянием.",
                )

            # 4. Atomic commit of replacement + admission consumption + new session open.
            if active is not None and not active.is_closed:
                try:
                    self._close_session_immediately_locked(
                        active,
                        reason="new_chat",
                        system_message=REPLACED_USER_MESSAGE,
                        step="replace_session",
                    )
                except JournalStorageError as exc:
                    self._close_session_internal_error_locked(
                        active,
                        step="replace_session",
                        exc=exc,
                    )
                    raise

            new_session_id = f"sess-{uuid4().hex}"
            preflight_operation_id = admission.operation_id if admission is not None else None
            install_operation_id: str | None = None
            if req.mode == "add":
                assert preflight_operation_id is not None
                install_operation_id = f"op-install-{uuid4().hex}"
                while install_operation_id == preflight_operation_id:
                    install_operation_id = f"op-install-{uuid4().hex}"
            transport_creds: TransportCredentials | None = None
            form_description: str | None = None
            if admission is not None:
                transport_creds = form_to_transport_credentials(
                    admission.form,
                    operation_id=install_operation_id,
                )
                form_description = admission.form.description

            add_request_handle: ActiveRequestHandle | None = None
            try:
                if req.mode == "add":
                    assert admission is not None
                    assert install_operation_id is not None
                    req_ts, req_cs = self._next_event_ts()
                    add_request_handle = self._journal.start_request(
                        scope_kind="session",
                        scope_id=new_session_id,
                        request_kind="add_session",
                        session_id=new_session_id,
                        operation_id=install_operation_id,
                        preflight_operation_id=admission.operation_id,
                        command_id=req.command_id,
                        ts=req_ts,
                        clock_source=req_cs,
                    )
                open_ts, open_cs = self._next_event_ts()
                self._journal.open_session(
                    new_session_id,
                    mode=req.mode,
                    operation_id=preflight_operation_id,
                    parent_context=(
                        add_request_handle.telemetry_parent
                        if add_request_handle is not None
                        else None
                    ),
                    ts=open_ts,
                    clock_source=open_cs,
                )
            except JournalStorageError as exc:
                if add_request_handle is not None:
                    self._journal.release_request_spans(
                        add_request_handle.request_id,
                        error_code="journal_storage_error",
                    )
                self._journal.record_system_error_safe(
                    scope_kind="operation",
                    scope_id=install_operation_id or preflight_operation_id or f"op-create-{uuid4().hex}",
                    step="create_session",
                    detail=str(exc) or type(exc).__name__,
                    exception_type=type(exc).__name__,
                    context={"mode": req.mode},
                    close_session=False,
                    request_id=add_request_handle.request_id if add_request_handle is not None else None,
                    parent_context=(
                        add_request_handle.telemetry_parent
                        if add_request_handle is not None
                        else None
                    ),
                )
                raise

            if admission is not None:
                admission.consumed = True

            new_session = _LiveSession(
                session_id=new_session_id,
                mode=req.mode,
                operation_id=install_operation_id,
                preflight_operation_id=preflight_operation_id,
                transport_credentials=transport_creds,
                form_description=form_description,
                baseline_admission=admission.baseline if admission is not None else None,
                cursor=0,
                can_stop=True,
                active_request=add_request_handle,
            )

            if req.mode == "work":
                # Work sessions wait for an explicit addressed `prompt` input before starting graph.
                new_session.pending = PendingWait(id=make_wait_id("wait-prompt"), kind="prompt")
            else:
                assert admission is not None
                assert install_operation_id is not None
                new_session.graph_started = True
                initial_state = make_default_add_initial_state(
                    session_id=new_session_id,
                    operation_id=install_operation_id,
                    preflight_operation_id=admission.operation_id,
                    form_ip=admission.form.ip,
                    form_user=admission.form.user,
                    form_description=admission.form.description,
                )
                new_session.task = asyncio.create_task(
                    self._run_graph_step(new_session, is_start=True, payload=initial_state),
                    name=f"stackhand-add-{new_session_id}",
                )

            self._sessions[new_session_id] = new_session
            self._active_session = new_session
            receipt = CommandReceipt(session_id=new_session_id, cursor=new_session.cursor)
            self._create_receipts[req.command_id] = _CreateReceiptEntry(
                fingerprint=fingerprint,
                receipt=receipt,
            )
            return receipt

    # ------------------------------------------------------------------
    # POST /sessions/{sid}/input (atomic wait consumption & idempotency)
    # ------------------------------------------------------------------

    async def submit_input(self, session_id: str, req: SessionInputRequest) -> CommandReceipt:
        """Accept an addressed or Stop input command for ``session_id`` atomically."""
        input_payload = req.input
        fingerprint = input_payload.model_dump()

        async with self._lock:
            if self._resetting:
                raise SessionConflictError(
                    "sandbox_reset_in_progress",
                    "Выполняется сброс стенда; повторите запрос после завершения.",
                )
            session = self._sessions.get(session_id)
            if session is None:
                # Distinguish post-restart SQLite archive (409) from unknown session (404).
                try:
                    self._journal.get_session_archive(session_id)
                except JournalNotFoundError:
                    raise SessionNotFoundError(session_id) from None
                raise SessionConflictError(
                    "session_not_active",
                    "Архивная сессия доступна только для чтения.",
                )

            # 1. Session-scoped command_id check FIRST (even during install or after close!).
            existing = session.input_receipts.get(req.command_id)
            if existing is not None:
                if existing.fingerprint == fingerprint:
                    return existing.receipt
                raise SessionConflictError(
                    "command_conflict",
                    "Команда ввода с этим command_id уже принята с другим содержимым.",
                )

            # 2. Reject new commands once session is closed or inactive.
            if session.is_closed or self._active_session is not session:
                raise SessionConflictError(
                    "session_closed",
                    "Сессия уже завершена; новый ввод не принимается.",
                )

            # 3. Validate input.kind against Group A's canonical transition table (A01).
            current_wait_kind = session.pending.kind if session.pending is not None else None
            allowed_kinds = allowed_inputs_for_wait(current_wait_kind, can_stop=session.can_stop)
            if input_payload.kind not in allowed_kinds:
                if input_payload.kind == "stop" and session.protected_install:
                    raise SessionConflictError(
                        "protected_phase",
                        "Остановка недоступна во время защищённой фазы установки.",
                    )
                raise SessionConflictError(
                    "input_not_allowed",
                    f"Ввод вида {input_payload.kind!r} недопустим в текущем состоянии сессии.",
                )

            # 4. Handle Stop (no wait_id).
            if isinstance(input_payload, StopInput):
                try:
                    self._close_session_immediately_locked(
                        session,
                        reason="stopped",
                        system_message=STOPPED_USER_MESSAGE,
                        step="user_stop",
                    )
                except JournalStorageError as exc:
                    self._close_session_internal_error_locked(
                        session,
                        step="user_stop",
                        exc=exc,
                    )
                receipt = CommandReceipt(session_id=session_id, cursor=session.cursor)
                session.input_receipts[req.command_id] = _InputReceiptEntry(
                    fingerprint=fingerprint,
                    receipt=receipt,
                )
                return receipt

            # 5. All remaining inputs are addressed and MUST match open pending.id.
            if session.pending is None or input_payload.wait_id != session.pending.id:
                raise SessionConflictError(
                    "stale_wait_id",
                    "Ожидание не совпадает с актуальным wait_id текущей сессии.",
                )

            # Atomically consume the wait before any side effect or task dispatch.
            consumed_wait_id = session.pending.id
            consumed_wait_kind = session.pending.kind
            session.pending = None

            if isinstance(input_payload, ConfirmInput):
                # Atomic transition into protected install phase (can_stop=false, status emitted).
                session.protected_install = True
                session.can_stop = False
                req_parent = (
                    session.active_request.telemetry_parent
                    if session.active_request is not None
                    else None
                )
                try:
                    if consumed_wait_kind in ("question", "card") and session.active_request is not None:
                        self._journal.record_wait_resolved(
                            session.active_request.request_id,
                            wait_id=consumed_wait_id,
                            close_kind="confirm",
                        )
                    step_ts, step_cs = self._next_event_ts()
                    self._journal.record_add_step(
                        scope_kind="session",
                        scope_id=session_id,
                        step="card_decision",
                        outcome="confirm",
                        details={
                            "wait_id": consumed_wait_id,
                            "card_revision": session.last_card_revision,
                        },
                        operation_id=session.operation_id,
                        parent_context=req_parent,
                        ts=step_ts,
                        clock_source=step_cs,
                    )
                    st_ts, st_cs = self._next_event_ts()
                    pos = self._journal.record_status(
                        session_id,
                        text=INSTALL_STATUS_TEXT,
                        can_stop=False,
                        code="installing",
                        parent_context=req_parent,
                        ts=st_ts,
                        clock_source=st_cs,
                    )
                except JournalStorageError as exc:
                    # Storage unavailable BEFORE install started: NEVER invoke installer!
                    session.protected_install = False
                    self._close_session_internal_error_locked(
                        session,
                        step="confirm_card_storage",
                        exc=exc,
                    )
                    receipt = CommandReceipt(session_id=session_id, cursor=session.cursor)
                    session.input_receipts[req.command_id] = _InputReceiptEntry(
                        fingerprint=fingerprint,
                        receipt=receipt,
                    )
                    return receipt

                assert pos.public_seq is not None
                self._append_public_event_locked(
                    session,
                    PublicStreamEvent(
                        seq=pos.public_seq,
                        event_type="status",
                        data={
                            "kind": "status",
                            "text": INSTALL_STATUS_TEXT,
                            "can_stop": False,
                        },
                    ),
                )
                receipt = CommandReceipt(session_id=session_id, cursor=session.cursor)
                session.input_receipts[req.command_id] = _InputReceiptEntry(
                    fingerprint=fingerprint,
                    receipt=receipt,
                )
                graph_input: dict[str, Any] = {
                    "type": "confirm",
                    "command_id": req.command_id,
                    "wait_id": consumed_wait_id,
                }
                session.task = asyncio.create_task(
                    self._run_graph_step(session, is_start=False, payload=graph_input),
                    name=f"stackhand-install-{session_id}",
                )
                return receipt

            if isinstance(input_payload, DeclineInput):
                # Decline closes directly by code with `deny` (zero install, zero extra model calls).
                req_parent = (
                    session.active_request.telemetry_parent
                    if session.active_request is not None
                    else None
                )
                try:
                    if consumed_wait_kind in ("question", "card") and session.active_request is not None:
                        self._journal.record_wait_resolved(
                            session.active_request.request_id,
                            wait_id=consumed_wait_id,
                            close_kind="decline",
                        )
                    step_ts, step_cs = self._next_event_ts()
                    self._journal.record_add_step(
                        scope_kind="session",
                        scope_id=session_id,
                        step="card_decision",
                        outcome="decline",
                        details={
                            "wait_id": consumed_wait_id,
                            "card_revision": session.last_card_revision,
                        },
                        operation_id=session.operation_id,
                        parent_context=req_parent,
                        ts=step_ts,
                        clock_source=step_cs,
                    )
                    self._close_session_immediately_locked(
                        session,
                        reason="deny",
                        system_message=DECLINED_USER_MESSAGE,
                        step="user_decline",
                    )
                except JournalStorageError as exc:
                    self._close_session_internal_error_locked(
                        session,
                        step="user_decline",
                        exc=exc,
                    )
                receipt = CommandReceipt(session_id=session_id, cursor=session.cursor)
                session.input_receipts[req.command_id] = _InputReceiptEntry(
                    fingerprint=fingerprint,
                    receipt=receipt,
                )
                return receipt

            # PromptInput / ReplyInput / RemarkInput: record public user message & launch graph step.
            assert isinstance(input_payload, (PromptInput, ReplyInput, RemarkInput))
            storage_step = "record_user_input"
            try:
                if isinstance(input_payload, PromptInput):
                    storage_step = "start_work_request"
                    req_ts, req_cs = self._next_event_ts()
                    prompt_handle = self._journal.start_request(
                        scope_kind="session",
                        scope_id=session_id,
                        request_kind="work_prompt",
                        session_id=session_id,
                        command_id=req.command_id,
                        ts=req_ts,
                        clock_source=req_cs,
                    )
                    session.active_request = prompt_handle
                    session.last_assistant_message_id = None
                elif consumed_wait_kind in ("question", "card") and session.active_request is not None:
                    storage_step = "resolve_request_wait"
                    self._journal.record_wait_resolved(
                        session.active_request.request_id,
                        wait_id=consumed_wait_id,
                        close_kind=input_payload.kind,
                    )

                req_parent = (
                    session.active_request.telemetry_parent
                    if session.active_request is not None
                    else None
                )
                if isinstance(input_payload, RemarkInput):
                    storage_step = "record_remark_step"
                    step_ts, step_cs = self._next_event_ts()
                    self._journal.record_add_step(
                        scope_kind="session",
                        scope_id=session_id,
                        step="card_decision",
                        outcome="remark",
                        details={
                            "wait_id": consumed_wait_id,
                            "card_revision": session.last_card_revision,
                        },
                        operation_id=session.operation_id,
                        parent_context=req_parent,
                        ts=step_ts,
                        clock_source=step_cs,
                    )
                storage_step = "record_user_input"
                msg_ts, msg_cs = self._next_event_ts()
                msg_id, pos = self._journal.record_message(
                    session_id,
                    speaker="user",
                    text=input_payload.text,
                    parent_context=req_parent,
                    ts=msg_ts,
                    clock_source=msg_cs,
                )
                assert pos.public_seq is not None
                self._append_public_event_locked(
                    session,
                    PublicStreamEvent(
                        seq=pos.public_seq,
                        event_type="message",
                        data={
                            "kind": "message",
                            "message_id": msg_id,
                            "speaker": "user",
                            "text": input_payload.text,
                        },
                    ),
                )

                servers_snapshot: list[dict[str, Any]] | None = None
                if isinstance(input_payload, PromptInput):
                    storage_step = "load_server_projections"
                    servers_snapshot = self._server_repo.list_orchestrator_projections()
            except (JournalStorageError, ServerReadError) as exc:
                # SQLite outage BEFORE request processing: ZERO model calls, ZERO delegations!
                self._close_session_internal_error_locked(
                    session,
                    step=storage_step,
                    exc=exc,
                )
                receipt = CommandReceipt(session_id=session_id, cursor=session.cursor)
                session.input_receipts[req.command_id] = _InputReceiptEntry(
                    fingerprint=fingerprint,
                    receipt=receipt,
                )
                return receipt

            session.can_stop = True
            receipt = CommandReceipt(session_id=session_id, cursor=session.cursor)
            session.input_receipts[req.command_id] = _InputReceiptEntry(
                fingerprint=fingerprint,
                receipt=receipt,
            )

            if isinstance(input_payload, PromptInput) and not session.graph_started:
                # Fresh work session start: inject current committed orchestrator projections!
                assert servers_snapshot is not None
                session.graph_started = True
                initial_state = make_default_work_initial_state(
                    session_id=session_id,
                    prompt_text=input_payload.text,
                    servers=servers_snapshot,
                )
                session.task = asyncio.create_task(
                    self._run_graph_step(session, is_start=True, payload=initial_state),
                    name=f"stackhand-work-{session_id}",
                )
                return receipt

            # Translate public `input.kind` -> graph `input.type`, preserving IDs & text.
            resume_payload: dict[str, Any] = {
                "type": input_payload.kind,
                "command_id": req.command_id,
                "wait_id": consumed_wait_id,
                "text": input_payload.text,
            }
            if isinstance(input_payload, PromptInput):
                assert servers_snapshot is not None
                resume_payload["servers"] = servers_snapshot

            session.task = asyncio.create_task(
                self._run_graph_step(session, is_start=False, payload=resume_payload),
                name=f"stackhand-resume-{session_id}",
            )
            return receipt

    # ------------------------------------------------------------------
    # GET /sessions, GET /sessions/{sid}, GET /sessions/{sid}/events
    # ------------------------------------------------------------------

    async def get_chat_registry(self) -> ChatRegistryResponse:
        """Build the ``GET /sessions`` chat registry with current ``active_session_id``."""
        async with self._lock:
            active_id = self.active_session_id
        registry = self._journal.list_chat_registry(active_session_id=active_id)
        return ChatRegistryResponse(
            active_session_id=registry.active_session_id,
            sessions=[
                ChatRegistryEntryResponse(
                    session_id=entry.session_id,
                    mode=entry.mode,  # type: ignore[arg-type]
                    title=entry.title,
                )
                for entry in registry.sessions
            ],
        )

    async def get_snapshot(self, session_id: str) -> SessionSnapshotResponse:
        """Return an atomic session snapshot at one consistent cursor position."""
        async with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                is_live_open = not session.is_closed
                return SessionSnapshotResponse(
                    session_id=session.session_id,
                    mode=session.mode,
                    cursor=session.cursor,
                    pending=session.pending if is_live_open else None,
                    can_stop=session.can_stop if is_live_open else False,
                    current_status=session.current_status if is_live_open else None,
                    events=[_public_event_to_envelope(ev) for ev in session.history_events],
                    closed=(
                        ClosedEventData(kind="closed", reason=session.closed_reason)
                        if session.closed_reason is not None
                        else None
                    ),
                )

        # Fallback to read-only archive persisted in SQLite (post-restart recovery).
        try:
            archive = self._journal.get_session_archive(session_id)
        except JournalNotFoundError:
            raise SessionNotFoundError(session_id) from None

        return SessionSnapshotResponse(
            session_id=archive.session_id,
            mode=archive.mode,  # type: ignore[arg-type]
            cursor=archive.cursor,
            pending=None,
            can_stop=False,
            current_status=None,
            events=[_public_event_to_envelope(ev) for ev in archive.events],
            closed=(
                ClosedEventData(kind="closed", reason=archive.closed["reason"])  # type: ignore[arg-type]
                if archive.closed is not None
                else None
            ),
        )

    async def subscribe_events(
        self,
        session_id: str,
        *,
        after_cursor: int,
    ) -> tuple[list[PublicStreamEvent], asyncio.Queue[PublicStreamEvent | None] | None]:
        """Atomically validate cursor, snapshot missed events, and attach an SSE queue."""
        if after_cursor < 0:
            raise SessionConflictError(
                "invalid_cursor",
                "Недопустимая позиция курсора потока событий.",
            )

        async with self._lock:
            if self._resetting:
                raise SessionConflictError(
                    "sandbox_reset_in_progress",
                    "Выполняется сброс стенда; повторите запрос после завершения.",
                )
            session = self._sessions.get(session_id)
            if session is not None:
                if after_cursor > session.cursor:
                    raise SessionConflictError(
                        "invalid_cursor",
                        "Запрошенный курсор превышает текущую позицию сессии.",
                    )
                backlog = [ev for ev in session.all_public_events if ev.seq > after_cursor]
                if session.is_closed:
                    return backlog, None
                queue: asyncio.Queue[PublicStreamEvent | None] = asyncio.Queue()
                session.subscribers.add(queue)
                return backlog, queue

        # Archive-only session (e.g., after process restart).
        try:
            archive = self._journal.get_session_archive(session_id)
        except JournalNotFoundError:
            raise SessionNotFoundError(session_id) from None

        if after_cursor > archive.cursor:
            raise SessionConflictError(
                "invalid_cursor",
                "Запрошенный курсор превышает текущую позицию сессии.",
            )
        backlog = self._journal.list_public_events(
            session_id,
            after_seq=after_cursor,
            include_status=True,
        )
        return backlog, None

    async def unsubscribe_events(
        self,
        session_id: str,
        queue: asyncio.Queue[PublicStreamEvent | None],
    ) -> None:
        """Detach an SSE subscriber queue WITHOUT cancelling the background session task."""
        async with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                session.subscribers.discard(queue)

    # ------------------------------------------------------------------
    # Lifecycle Helpers & Clean Shutdown
    # ------------------------------------------------------------------

    async def wait_for_background_step(self, session_id: str, *, timeout: float = 5.0) -> None:
        """Await completion of the current background LangGraph step (test synchronization helper)."""
        async with self._lock:
            session = self._sessions.get(session_id)
            task = session.task if session is not None else None
        if task is not None and not task.done():
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)

    async def shutdown(self) -> None:
        """Cancel in-flight background tasks on process exit WITHOUT fabricating close events."""
        tasks: list[asyncio.Task[None]] = []
        active_req_ids: list[str] = []
        async with self._lock:
            for session in self._sessions.values():
                session.shutting_down = True
                self._release_runner_session(session.session_id)
                if session.active_request is not None:
                    active_req_ids.append(session.active_request.request_id)
                for queue in list(session.subscribers):
                    queue.put_nowait(None)
                session.subscribers.clear()
                if session.task is not None and not session.task.done():
                    session.task.cancel()
                    tasks.append(session.task)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for req_id in active_req_ids:
            self._journal.release_request_spans(req_id, error_code="process_shutdown")

    @asynccontextmanager
    async def reset_guard(self) -> AsyncIterator[None]:
        """Serialize eval sandbox reset against concurrent session starts or install confirms."""
        async with self._reset_lock:
            async with self._lock:
                if self._is_protected_install_locked():
                    raise SessionConflictError(
                        "protected_phase",
                        "Сброс стенда недоступен во время защищённой фазы установки.",
                    )
                self._resetting = True
            try:
                yield
            finally:
                async with self._lock:
                    self._resetting = False

    async def reset_runtime_state(self) -> None:
        """Cancel active tasks, close SSE subscriber queues, and clear all in-memory session state.

        Raises ``SessionConflictError('protected_phase', ...)`` without mutating state when an
        active session is currently inside a protected installation phase.
        """
        tasks: list[asyncio.Task[None]] = []
        async with self._lock:
            if self._is_protected_install_locked():
                raise SessionConflictError(
                    "protected_phase",
                    "Сброс стенда недоступен во время защищённой фазы установки.",
                )
            prev_resetting = self._resetting
            self._resetting = True
            for session in self._sessions.values():
                session.shutting_down = True
                self._release_runner_session(session.session_id)
                for queue in list(session.subscribers):
                    queue.put_nowait(None)
                session.subscribers.clear()
                if session.task is not None and not session.task.done():
                    session.task.cancel()
                    tasks.append(session.task)

        try:
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            async with self._lock:
                self._active_session = None
                self._sessions.clear()
                self._admissions.clear()
                self._create_receipts.clear()
            self._journal.reset_runtime_state()
        finally:
            async with self._lock:
                self._resetting = prev_resetting

    # ------------------------------------------------------------------
    # Internal Helpers (Lock-Disciplined)
    # ------------------------------------------------------------------

    def _append_public_event_locked(self, session: _LiveSession, ev: PublicStreamEvent) -> None:
        session.cursor = max(session.cursor, ev.seq)
        session.all_public_events.append(ev)
        if ev.event_type == "status":
            session.current_status = StatusEventData.model_validate(ev.data)
        else:
            session.history_events.append(ev)
            if ev.event_type == "closed":
                session.current_status = None
                session.pending = None
                session.can_stop = False
                session.protected_install = False

        for queue in list(session.subscribers):
            queue.put_nowait(ev)
            if ev.event_type == "closed":
                queue.put_nowait(None)
        if ev.event_type == "closed":
            session.subscribers.clear()

    def _release_runner_session(self, session_id: str) -> None:
        close = getattr(self._runner, "close_session", None)
        if close is not None:
            close(session_id)

    def _close_session_immediately_locked(
        self,
        session: _LiveSession,
        *,
        reason: CloseReason,
        system_message: str | None,
        step: str,
    ) -> None:
        session.cancel_reason = reason
        session.closed_reason = reason
        self._release_runner_session(session.session_id)
        session.pending = None
        session.can_stop = False
        session.protected_install = False
        session.current_status = None
        if self._active_session is session:
            self._active_session = None

        if session.task is not None and not session.task.done():
            session.task.cancel()

        active_req = session.active_request
        req_parent = active_req.telemetry_parent if active_req is not None else None

        if system_message is not None:
            msg_ts, msg_cs = self._next_event_ts()
            mid, msg_pos = self._journal.record_message(
                session.session_id,
                speaker="system",
                text=system_message,
                step=step,
                close_reason=reason,
                parent_context=req_parent,
                ts=msg_ts,
                clock_source=msg_cs,
            )
            assert msg_pos.public_seq is not None
            self._append_public_event_locked(
                session,
                PublicStreamEvent(
                    seq=msg_pos.public_seq,
                    event_type="message",
                    data={
                        "kind": "message",
                        "message_id": mid,
                        "speaker": "system",
                        "text": system_message,
                    },
                ),
            )

        close_ts, close_cs = self._next_event_ts()
        close_pos = self._journal.close_session(
            session.session_id,
            reason=reason,
            parent_context=req_parent,
            ts=close_ts,
            clock_source=close_cs,
        )
        assert close_pos.public_seq is not None
        self._append_public_event_locked(
            session,
            PublicStreamEvent(
                seq=close_pos.public_seq,
                event_type="closed",
                data={"kind": "closed", "reason": reason},
            ),
        )
        if active_req is not None:
            fin_ts, fin_cs = self._next_event_ts()
            self._journal.finish_request(
                active_req.request_id,
                outcome=reason,
                close_reason=reason,
                response_message_id=session.last_assistant_message_id,
                ts=fin_ts,
                clock_source=fin_cs,
            )
            session.active_request = None
            session.last_assistant_message_id = None

    def _make_runtime_context(self, session: _LiveSession) -> SessionRuntimeContext:
        captured_req = session.active_request
        captured_parent = captured_req.telemetry_parent if captured_req is not None else None
        captured_req_id = captured_req.request_id if captured_req is not None else None

        async def emit_status(
            text: str,
            *,
            can_stop: bool = True,
            code: str | None = None,
            turn_id: str | None = None,
        ) -> int:
            async with self._lock:
                if session.shutting_down or session.is_closed or session.cancel_reason is not None:
                    raise asyncio.CancelledError
                effective_can_stop = False if session.protected_install else bool(can_stop)
                req_parent = (
                    session.active_request.telemetry_parent
                    if session.active_request is not None
                    else captured_parent
                )
                st_ts, st_cs = self._next_event_ts()
                pos = self._journal.record_status(
                    session.session_id,
                    text=text,
                    can_stop=effective_can_stop,
                    code=code,
                    turn_id=turn_id,
                    parent_context=req_parent,
                    ts=st_ts,
                    clock_source=st_cs,
                )
                assert pos.public_seq is not None
                session.can_stop = effective_can_stop
                self._append_public_event_locked(
                    session,
                    PublicStreamEvent(
                        seq=pos.public_seq,
                        event_type="status",
                        data={
                            "kind": "status",
                            "text": text,
                            "can_stop": effective_can_stop,
                        },
                    ),
                )
                return pos.public_seq

        async def emit_message(
            speaker: Literal["assistant", "system"],
            text: str,
            *,
            role: str | None = None,
            turn_id: str | None = None,
            model_call_id: str | None = None,
            step: str | None = None,
            close_reason: str | None = None,
        ) -> tuple[str, int]:
            async with self._lock:
                if session.shutting_down or session.is_closed or session.cancel_reason is not None:
                    raise asyncio.CancelledError
                req_parent = (
                    session.active_request.telemetry_parent
                    if session.active_request is not None
                    else captured_parent
                )
                msg_ts, msg_cs = self._next_event_ts()
                mid, pos = self._journal.record_message(
                    session.session_id,
                    speaker=speaker,
                    text=text,
                    role=role,
                    turn_id=turn_id,
                    model_call_id=model_call_id,
                    step=step,
                    close_reason=close_reason,
                    parent_context=req_parent,
                    ts=msg_ts,
                    clock_source=msg_cs,
                )
                if speaker == "assistant":
                    session.last_assistant_message_id = mid
                assert pos.public_seq is not None
                self._append_public_event_locked(
                    session,
                    PublicStreamEvent(
                        seq=pos.public_seq,
                        event_type="message",
                        data={
                            "kind": "message",
                            "message_id": mid,
                            "speaker": speaker,
                            "text": text,
                        },
                    ),
                )
                return mid, pos.public_seq

        return SessionRuntimeContext(
            session_id=session.session_id,
            mode=session.mode,
            operation_id=session.operation_id,
            server_repo=self._server_repo,
            journal=self._journal,
            installer=self._installer,
            transport_credentials=session.transport_credentials,
            emit_status=emit_status,
            emit_message=emit_message,
            telemetry_parent=captured_parent,
            request_id=captured_req_id,
            preflight_operation_id=session.preflight_operation_id,
            baseline_admission=session.baseline_admission,
        )

    def _apply_interrupt_locked(
        self,
        session: _LiveSession,
        result: GraphInterruptResult,
    ) -> None:
        active_req = session.active_request
        req_parent = active_req.telemetry_parent if active_req is not None else None

        if result.wait_kind == "question":
            text = str(result.payload["text"])
            options = [str(opt) for opt in result.payload.get("options", ())]
            role = result.payload.get("role")
            # Set pending BEFORE publishing public event so snapshot is immediately consistent!
            session.pending = PendingWait(id=result.wait_id, kind="question")
            session.current_status = None
            session.can_stop = True
            q_ts, q_cs = self._next_event_ts()
            pos = self._journal.record_question(
                session.session_id,
                wait_id=result.wait_id,
                text=text,
                options=options,
                role=str(role) if isinstance(role, str) else None,
                parent_context=req_parent,
                ts=q_ts,
                clock_source=q_cs,
            )
            if active_req is not None:
                self._journal.record_wait_started(
                    active_req.request_id,
                    wait_id=result.wait_id,
                    wait_kind="question",
                )
            assert pos.public_seq is not None
            self._append_public_event_locked(
                session,
                PublicStreamEvent(
                    seq=pos.public_seq,
                    event_type="question",
                    data={
                        "kind": "question",
                        "wait_id": result.wait_id,
                        "text": text,
                        "options": options,
                    },
                ),
            )
            return

        if result.wait_kind == "card":
            raw_card = result.payload["card"]
            validated_card = validate_card_draft(raw_card).to_public_dict()
            revision = int(result.payload["revision"])
            consent_text = str(result.payload["consent_text"])
            role = result.payload.get("role", "curator")
            # Set pending BEFORE publishing card event so snapshot is immediately consistent!
            session.pending = PendingWait(id=result.wait_id, kind="card")
            session.last_card_revision = revision
            session.current_status = None
            session.can_stop = True
            step_ts, step_cs = self._next_event_ts()
            self._journal.record_add_step(
                scope_kind="session",
                scope_id=session.session_id,
                step="card_shown",
                outcome="shown",
                details={
                    "wait_id": result.wait_id,
                    "revision": revision,
                    "tags": list(validated_card["tags"]),
                },
                operation_id=session.operation_id,
                parent_context=req_parent,
                ts=step_ts,
                clock_source=step_cs,
            )
            card_ts, card_cs = self._next_event_ts()
            pos = self._journal.record_card(
                session.session_id,
                wait_id=result.wait_id,
                revision=revision,
                card=validated_card,
                consent_text=consent_text,
                operation_id=session.operation_id,
                role=str(role) if isinstance(role, str) else "curator",
                parent_context=req_parent,
                ts=card_ts,
                clock_source=card_cs,
            )
            if active_req is not None:
                self._journal.record_wait_started(
                    active_req.request_id,
                    wait_id=result.wait_id,
                    wait_kind="card",
                )
            assert pos.public_seq is not None
            self._append_public_event_locked(
                session,
                PublicStreamEvent(
                    seq=pos.public_seq,
                    event_type="card",
                    data={
                        "kind": "card",
                        "wait_id": result.wait_id,
                        "revision": revision,
                        **validated_card,
                        "consent_text": consent_text,
                    },
                ),
            )
            return

        # wait_kind == "prompt": answer ready -> emit reply & finalize active work request!
        session.pending = PendingWait(id=result.wait_id, kind="prompt")
        session.current_status = None
        session.can_stop = True
        response_mid = session.last_assistant_message_id
        reply_text = result.payload.get("reply_text")
        if isinstance(reply_text, str) and reply_text.strip():
            speaker = "assistant" if result.payload.get("speaker", "assistant") == "assistant" else "system"
            role = result.payload.get("role")
            r_ts, r_cs = self._next_event_ts()
            mid, pos = self._journal.record_message(
                session.session_id,
                speaker=speaker,
                text=reply_text,
                role=str(role) if isinstance(role, str) else None,
                parent_context=req_parent,
                ts=r_ts,
                clock_source=r_cs,
            )
            if speaker == "assistant":
                response_mid = mid
            assert pos.public_seq is not None
            self._append_public_event_locked(
                session,
                PublicStreamEvent(
                    seq=pos.public_seq,
                    event_type="message",
                    data={
                        "kind": "message",
                        "message_id": mid,
                        "speaker": speaker,
                        "text": reply_text,
                    },
                ),
            )
        if active_req is not None:
            fin_ts, fin_cs = self._next_event_ts()
            self._journal.finish_request(
                active_req.request_id,
                outcome="answered",
                response_message_id=response_mid,
                ts=fin_ts,
                clock_source=fin_cs,
            )
            session.active_request = None
            session.last_assistant_message_id = None

    def _apply_completion_locked(
        self,
        session: _LiveSession,
        result: GraphCompletedResult,
    ) -> None:
        active_req = session.active_request
        req_parent = active_req.telemetry_parent if active_req is not None else None
        response_mid = session.last_assistant_message_id

        if result.assistant_reply_before_close:
            r_ts, r_cs = self._next_event_ts()
            mid, pos = self._journal.record_message(
                session.session_id,
                speaker="assistant",
                text=result.assistant_reply_before_close,
                role=result.assistant_role or ("orchestrator" if session.mode == "work" else None),
                parent_context=req_parent,
                ts=r_ts,
                clock_source=r_cs,
            )
            response_mid = mid
            assert pos.public_seq is not None
            self._append_public_event_locked(
                session,
                PublicStreamEvent(
                    seq=pos.public_seq,
                    event_type="message",
                    data={
                        "kind": "message",
                        "message_id": mid,
                        "speaker": "assistant",
                        "text": result.assistant_reply_before_close,
                    },
                ),
            )

        final_text = result.final_message
        if result.close_reason == "internal_error" and not final_text:
            final_text = INTERNAL_ERROR_USER_MESSAGE

        if final_text:
            f_ts, f_cs = self._next_event_ts()
            mid, pos = self._journal.record_message(
                session.session_id,
                speaker=result.final_speaker,
                text=final_text,
                step=result.step or "close",
                close_reason=result.close_reason,
                parent_context=req_parent,
                ts=f_ts,
                clock_source=f_cs,
            )
            if result.final_speaker == "assistant":
                response_mid = mid
            assert pos.public_seq is not None
            self._append_public_event_locked(
                session,
                PublicStreamEvent(
                    seq=pos.public_seq,
                    event_type="message",
                    data={
                        "kind": "message",
                        "message_id": mid,
                        "speaker": result.final_speaker,
                        "text": final_text,
                    },
                ),
            )

        session.closed_reason = result.close_reason
        self._release_runner_session(session.session_id)
        session.pending = None
        session.can_stop = False
        session.protected_install = False
        session.current_status = None
        if self._active_session is session:
            self._active_session = None

        c_ts, c_cs = self._next_event_ts()
        close_pos = self._journal.close_session(
            session.session_id,
            reason=result.close_reason,
            parent_context=req_parent,
            ts=c_ts,
            clock_source=c_cs,
        )
        assert close_pos.public_seq is not None
        self._append_public_event_locked(
            session,
            PublicStreamEvent(
                seq=close_pos.public_seq,
                event_type="closed",
                data={"kind": "closed", "reason": result.close_reason},
            ),
        )
        if active_req is not None:
            fin_ts, fin_cs = self._next_event_ts()
            self._journal.finish_request(
                active_req.request_id,
                outcome=result.close_reason,
                close_reason=result.close_reason,
                response_message_id=response_mid,
                ts=fin_ts,
                clock_source=fin_cs,
            )
            session.active_request = None
            session.last_assistant_message_id = None

    async def _run_graph_step(
        self,
        session: _LiveSession,
        *,
        is_start: bool,
        payload: Mapping[str, Any],
    ) -> None:
        runtime = self._make_runtime_context(session)
        step_label = "graph_start" if is_start else "graph_resume"
        try:
            if is_start:
                result = await self._runner.start(
                    session_id=session.session_id,
                    mode=session.mode,
                    initial_state=payload,
                    runtime=runtime,
                )
            else:
                result = await self._runner.resume(
                    session_id=session.session_id,
                    mode=session.mode,
                    graph_input=payload,
                    runtime=runtime,
                )
        except asyncio.CancelledError:
            return
        except Exception as exc:  # noqa: BLE001 — top-level background task boundary maps faults to internal_error
            await self._handle_background_exception(session, step=step_label, exc=exc)
            return

        try:
            async with self._lock:
                if session.shutting_down or session.is_closed or session.cancel_reason is not None:
                    return
                if isinstance(result, GraphInterruptResult):
                    self._apply_interrupt_locked(session, result)
                else:
                    self._apply_completion_locked(session, result)
        except asyncio.CancelledError:
            return
        except Exception as exc:  # noqa: BLE001 — top-level background task boundary maps faults to internal_error
            await self._handle_background_exception(session, step="apply_graph_result", exc=exc)

    def _close_session_internal_error_locked(
        self,
        session: _LiveSession,
        *,
        step: str,
        exc: Exception,
    ) -> None:
        if session.shutting_down or session.is_closed or session.cancel_reason is not None:
            return

        detail = str(exc) or type(exc).__name__
        if session.transport_credentials is not None:
            raw_key = session.transport_credentials.get_ssh_key()
            if raw_key and raw_key in detail:
                detail = detail.replace(raw_key, "[REDACTED]")

        current_task = asyncio.current_task()
        if (
            session.task is not None
            and not session.task.done()
            and session.task is not current_task
        ):
            session.task.cancel()

        was_protected = session.protected_install
        active_req = session.active_request
        req_parent = active_req.telemetry_parent if active_req is not None else None
        err_ts, err_cs = self._next_event_ts()
        outcome = self._journal.record_system_error_safe(
            scope_kind="session",
            scope_id=session.session_id,
            step=step,
            detail=detail,
            exception_type=type(exc).__name__,
            needs_reconciliation=was_protected,
            context={
                "mode": session.mode,
                "protected_install": was_protected,
            },
            request_id=active_req.request_id if active_req is not None else None,
            parent_context=req_parent,
            ts=err_ts,
            clock_source=err_cs,
        )
        if active_req is not None:
            if outcome.persisted:
                try:
                    fin_ts, fin_cs = self._next_event_ts()
                    self._journal.finish_request(
                        active_req.request_id,
                        outcome="internal_error",
                        close_reason="internal_error",
                        response_message_id=session.last_assistant_message_id,
                        ts=fin_ts,
                        clock_source=fin_cs,
                    )
                except JournalStorageError:
                    self._journal.release_request_spans(
                        active_req.request_id,
                        error_code="storage_unavailable",
                    )
            else:
                self._journal.release_request_spans(
                    active_req.request_id,
                    error_code="storage_unavailable",
                )
            session.active_request = None
            session.last_assistant_message_id = None

        session.closed_reason = "internal_error"
        self._release_runner_session(session.session_id)
        session.pending = None
        session.can_stop = False
        session.protected_install = False
        session.current_status = None
        if self._active_session is session:
            self._active_session = None

        emitted_closed = False
        if outcome.persisted:
            try:
                new_events = self._journal.list_public_events(
                    session.session_id,
                    after_seq=session.cursor,
                    include_status=True,
                )
                for ev in new_events:
                    self._append_public_event_locked(session, ev)
                    if ev.event_type == "closed":
                        emitted_closed = True
            except JournalStorageError:
                emitted_closed = False

        if not emitted_closed:
            # SQLite unavailable (or read-back failed): fallback JSON log captured step & cause;
            # still deliver user-visible internal error + closed(reason="internal_error") via memory/SSE.
            msg_seq = session.cursor + 1
            close_seq = session.cursor + 2
            msg_id = f"msg-{uuid4().hex}"
            self._append_public_event_locked(
                session,
                PublicStreamEvent(
                    seq=msg_seq,
                    event_type="message",
                    data={
                        "kind": "message",
                        "message_id": msg_id,
                        "speaker": "system",
                        "text": INTERNAL_ERROR_USER_MESSAGE,
                    },
                ),
            )
            self._append_public_event_locked(
                session,
                PublicStreamEvent(
                    seq=close_seq,
                    event_type="closed",
                    data={"kind": "closed", "reason": "internal_error"},
                ),
            )

    async def _handle_background_exception(
        self,
        session: _LiveSession,
        *,
        step: str,
        exc: Exception,
    ) -> None:
        async with self._lock:
            self._close_session_internal_error_locked(session, step=step, exc=exc)


__all__ = [
    "DECLINED_USER_MESSAGE",
    "INSTALL_STATUS_TEXT",
    "REPLACED_USER_MESSAGE",
    "STOPPED_USER_MESSAGE",
    "AdmissionRecord",
    "PublicEventData",
    "SessionConflictError",
    "SessionManager",
    "SessionManagerError",
    "SessionNotFoundError",
]
