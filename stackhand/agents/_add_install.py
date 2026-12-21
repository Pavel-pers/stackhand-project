"""Internal A12 installation, commit, reconciliation, and shared runtime helpers for `add_graph`.

Houses:
- `install_toolkit` (decomposed into manifest/intent resolution, single install execution,
  unknown-receipt reconciliation, and outcome finalization) and `save_server` (with independent
  SQLite commit reconciliation and guarded host compensation).
- `_recheck_install_rights_post_confirm`, `_reconcile_host_install`, `_compensate_host_install`,
  `_build_mandatory_inputs_evidence`, `_safe_journal_add_step`, `_safe_journal_system_error`.
- Shared operation-ID, credential scrubbing, host reader, and H03 checklist/consent helpers used
  across `_add_nodes.py` and `add_graph.py`.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast, runtime_checkable
from uuid import uuid4

from langchain_core.runnables import RunnableConfig

from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    JournalStorageError,
    JournalStore,
    SecretLeakageError,
    assert_no_secrets,
    redact_secrets,
)
from stackhand.app.servers import (
    DuplicateServerIPError,
    InstallIntent,
    IntentMismatchError,
    ServerError,
    ServerRepository,
    StorageUnavailableError,
    TransportCredentials,
    validate_tags,
)
from stackhand.handles import (
    INSPECTOR_CHECKLIST,
    ChecklistItem,
    Connection,
    HostReader,
    HostRuntimeContext,
    InstallPolicy,
    ProfileInstallPolicies,
    SystemToolkitInstaller,
    TransportFailure,
    manifest_to_install_spec,
    normalize_tags,
)
from stackhand.inference import JournalEnv, TurnObserver

from .checkpoints import (
    AddConsentPayload,
    VerifiedInstallHandoff,
    add_state_from_dict,
    add_state_to_dict,
    consent_payload_to_dict,
    verified_install_from_dict,
    verified_install_to_dict,
)
from .executor import DispatchEventSink
from .observability import (
    REPLAY_SENTINEL_DB_KEY,
    ReplaySentinelCredentials,
    ReplaySequenceExhaustedError,
    RoleTurnEventSink,
    TelemetryParentContext,
    collect_ssh_attempts_compat,
    compose_turn_event_sinks,
    emit_ssh_attempts_to_sink,
    extract_parent_context_from_runtime,
    is_replay_sentinel_credentials,
    make_journal_turn_event_sink,
)
from .projections import InspectorFormProjection, project_inspector_form
from .runtime import (
    SpeakerKind,
    compose_dispatch_sinks,
    compose_turn_observers,
    make_journal_dispatch_sink,
    make_journal_turn_observer,
    technical_message_for_close,
)
from .state import AddGraphState
from .types import CloseReason, FormNotAdmittedError, InvalidStateError, RoleName

if TYPE_CHECKING:
    from stackhand.app.graph_adapter import (
        InstallReceipt,
        SessionRuntimeContext,
        ToolkitInstaller,
    )
    from stackhand.app.install import (
        CompensationReceipt,
        InstallManifestSpec,
        RightsRecheckResult,
    )

    from .add_graph import AddGraphDeps, AddLangGraphState

# Authoritative RD-005 toolkit lifecycle timeouts (strictly separated from 30.0 s read/SSH checks).
DEFAULT_ADD_INSTALL_TIMEOUT_S: float = 120.0
DEFAULT_ADD_ROLLBACK_TIMEOUT_S: float = 60.0
DEFAULT_ADD_MANIFEST_VERSION: str = "v0.4-min"

FATAL_INSPECTION_INFRA_SUBCODES: frozenset[str] = frozenset(
    {"unreachable", "auth-rejected", "timeout"}
)

_FORBIDDEN_INITIAL_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "conn-ssh-key",
        "conn_ssh_key",
        "ssh-key",
        "ssh_key",
        "private-key",
        "private_key",
    }
)

DEFAULT_ADD_INSTALL_POLICIES: ProfileInstallPolicies = ProfileInstallPolicies(
    host=InstallPolicy(
        steps=(("/usr/local/libexec/stackhand-h05-probe", "apply", "host"),),
        run_as="root",
    ),
    web=InstallPolicy(
        steps=(("/usr/local/libexec/stackhand-h05-probe", "apply", "host-web"),),
        run_as="root",
    ),
    docker=InstallPolicy(
        steps=(("/usr/local/libexec/stackhand-h05-probe", "apply", "host-docker"),),
        run_as="root",
    ),
)

CARD_DECLINED_USER_MESSAGE = "Добавление сервера отменено инженером."
CONSENT_HANDOFF_A05_MESSAGE = (
    "Согласие на редакцию зафиксировано тестовым приёмником; "
    "установка и запись сервера выполняются в следующей фазе."
)


# ---------------------------------------------------------------------------
# H03 Checklist Formatting, Supported Manifest Tags & Consent Text
# ---------------------------------------------------------------------------


def format_inspector_checklist(
    items: Sequence[ChecklistItem] = INSPECTOR_CHECKLIST,
) -> str:
    """Format canonical H03 ``INSPECTOR_CHECKLIST`` into deterministic Russian text for ``[Чек-лист]``."""
    lines: list[str] = []
    for idx, item in enumerate(items, start=1):
        handles_str = ", ".join(item.handles)
        line = (
            f"{idx}. {item.category} [{item.tag_family}] — ручки: {handles_str}. "
            f"Что фиксировать: {item.submit_evidence}"
        )
        if item.unsupported_markers:
            markers_str = ", ".join(item.unsupported_markers)
            line += f" Необслуживаемые метки минимума: {markers_str}."
        lines.append(line)
    return "\n".join(lines)


def supported_manifest_tags(tags: Iterable[str]) -> tuple[str, ...]:
    """Compute ordered supported install manifest profiles from artifact tags.

    Strictly includes only supported minimum profiles (``host``, ``web``, ``docker``).
    Informational ``unsupported:*`` markers remain on the card and passport but NEVER
    enter the installation manifest.
    """
    families = normalize_tags(tags)
    return tuple(profile for profile in ("host", "web", "docker") if profile in families)


def build_card_consent_text(tags: Sequence[str]) -> str:
    """Build explicit Russian consent text linking approval strictly to supported manifest tags."""
    supported = supported_manifest_tags(tags)
    supported_str = ", ".join(supported) if supported else "host"
    unsupported = [t for t in tags if t.startswith("unsupported:")]
    if unsupported:
        unsupported_str = ", ".join(unsupported)
        return (
            f"Подтверждение карточки разрешает установку компонентов мониторинга "
            f"только для поддерживаемых тегов: {supported_str}. "
            f"Метки {unsupported_str} отображаются информационно без установки дополнительных сборщиков."
        )
    return (
        f"Подтверждение карточки разрешает установку компонентов мониторинга "
        f"только для поддерживаемых тегов: {supported_str}."
    )


# ---------------------------------------------------------------------------
# Runtime Protocol, Operation-ID, Credential & State Helpers
# ---------------------------------------------------------------------------


@runtime_checkable
class _AddRuntimeProtocol(Protocol):
    """Structural protocol matching ``stackhand.app.graph_adapter.SessionRuntimeContext``.

    ``preflight_operation_id`` is declared under ``TYPE_CHECKING`` and read via
    ``getattr(runtime, "preflight_operation_id", None)`` so both pre- and post-U-P13
    ``SessionRuntimeContext`` instances satisfy ``isinstance(runtime, _AddRuntimeProtocol)``.
    """

    session_id: str
    operation_id: str | None
    if TYPE_CHECKING:
        preflight_operation_id: str | None
    server_repo: Any
    journal: Any
    transport_credentials: Any

    async def emit_status(self, *args: Any, **kwargs: Any) -> int: ...

    async def emit_message(self, *args: Any, **kwargs: Any) -> tuple[str, int]: ...


def _non_empty_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped:
            return stripped
    return None


def _resolve_preflight_operation_id(
    state: Mapping[str, Any],
    deps: AddGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> str | None:
    """Resolve explicit ``preflight_operation_id`` strictly separate from install ``operation_id``.

    NEVER copies ``operation_id`` into ``preflight_operation_id``.
    """
    return (
        _non_empty_str(state.get("preflight_operation_id"))
        or _non_empty_str(
            getattr(runtime, "preflight_operation_id", None) if runtime is not None else None
        )
        or _non_empty_str(deps.preflight_operation_id)
    )


def _mint_distinct_install_operation_id(
    deps: AddGraphDeps,
    preflight_operation_id: str,
) -> str:
    """Mint an install ``operation_id`` guaranteed to differ from ``preflight_operation_id``."""
    if deps.operation_id_factory is not None:
        for attempt in range(2):
            try:
                candidate = _non_empty_str(deps.operation_id_factory())
            except (StopIteration, ReplaySequenceExhaustedError):
                if attempt == 0:
                    raise
                break
            if candidate is not None and candidate != preflight_operation_id:
                return candidate
    while True:
        generated = f"op-install-{uuid4().hex}"
        if generated != preflight_operation_id:
            return generated


def _resolve_install_operation_id(
    state: Mapping[str, Any],
    deps: AddGraphDeps,
    runtime: SessionRuntimeContext | None,
    *,
    preflight_operation_id: str | None = None,
) -> str | None:
    """Resolve stable ``install_operation_id`` guaranteed distinct from ``preflight_operation_id``.

    1. Reuses pinned ``state["install_operation_id"]`` or ``state["verified_install"]["operation_id"]``
       so repeated ``confirm`` delivery and ``install_toolkit`` -> ``save_server`` never regenerate.
    2. Otherwise reads ``state["operation_id"]`` / ``runtime.operation_id`` / ``deps.operation_id``.
    3. When ``preflight_operation_id`` is present and the candidate is missing or collides with
       ``preflight_operation_id``, mints a distinct ID (via ``deps.operation_id_factory`` or
       ``op-install-<hex>``).
    4. When ``preflight_operation_id`` is ``None``, preserves legacy compatibility
       (``raw_op`` or ``deps.next_operation_id()``).
    """
    pinned = _non_empty_str(state.get("install_operation_id"))
    if pinned is None:
        raw_verified = state.get("verified_install")
        if isinstance(raw_verified, Mapping):
            pinned = _non_empty_str(raw_verified.get("operation_id"))
    if pinned is not None and (preflight_operation_id is None or pinned != preflight_operation_id):
        return pinned

    raw_op = (
        _non_empty_str(state.get("operation_id"))
        or _non_empty_str(runtime.operation_id if runtime is not None else None)
        or _non_empty_str(deps.operation_id)
    )

    if preflight_operation_id is not None:
        if raw_op is not None and raw_op != preflight_operation_id:
            return raw_op
        return _mint_distinct_install_operation_id(deps, preflight_operation_id)

    if raw_op is not None:
        return raw_op
    return _non_empty_str(deps.next_operation_id())


def _extract_runtime(config: RunnableConfig | None) -> SessionRuntimeContext | None:
    if not isinstance(config, Mapping):
        return None
    configurable = config.get("configurable")
    if not isinstance(configurable, Mapping):
        return None
    runtime = configurable.get("runtime")
    if isinstance(runtime, _AddRuntimeProtocol):
        return cast("SessionRuntimeContext", runtime)
    return None


def _extract_thread_id(state: Mapping[str, Any], config: RunnableConfig | None) -> str:
    raw_sid = state.get("session_id")
    if isinstance(raw_sid, str) and raw_sid.strip():
        return raw_sid
    if isinstance(config, Mapping):
        configurable = config.get("configurable")
        if isinstance(configurable, Mapping):
            tid = configurable.get("thread_id")
            if isinstance(tid, str) and tid.strip():
                return tid
    raise InvalidStateError(
        "Add graph requires a non-empty 'session_id' or configurable 'thread_id'"
    )


def _assert_no_secret_keys_in_state(state: Mapping[str, Any]) -> None:
    for key in state:
        if isinstance(key, str) and key.strip().lower() in _FORBIDDEN_INITIAL_SECRET_KEYS:
            raise InvalidStateError(
                f"SSH private key field {key!r} is forbidden in AddLangGraphState; "
                "credentials must stay strictly in backend transport runtime"
            )
    raw_form = state.get("admitted_form")
    if isinstance(raw_form, Mapping):
        for key in raw_form:
            if isinstance(key, str) and key.strip().lower() in _FORBIDDEN_INITIAL_SECRET_KEYS:
                raise InvalidStateError(
                    f"SSH private key field {key!r} is forbidden in admitted_form state"
                )
    try:
        assert_no_secrets(state)
    except SecretLeakageError as exc:
        raise InvalidStateError(
            f"SSH private key material is forbidden in AddLangGraphState: {exc}"
        ) from None


def _resolve_server_repo(
    deps: AddGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> ServerRepository | None:
    if deps.server_repo is not None:
        return deps.server_repo
    if runtime is not None:
        return runtime.server_repo
    return None


def _resolve_journal(
    deps: AddGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> JournalStore | None:
    if runtime is not None:
        return runtime.journal
    return deps.journal


def _resolve_parent_context(
    deps: AddGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> TelemetryParentContext | None:
    rt_ctx = extract_parent_context_from_runtime(runtime)
    if rt_ctx is not None:
        return rt_ctx
    return deps.parent_context


def _resolve_sinks_and_observer(
    deps: AddGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> tuple[TurnObserver | None, DispatchEventSink | None, RoleTurnEventSink | None]:
    journal = _resolve_journal(deps, runtime)
    observer = compose_turn_observers(make_journal_turn_observer(journal), deps.observer)
    event_sink = compose_dispatch_sinks(
        make_journal_dispatch_sink(journal, clock_fn=deps.effective_clock),
        deps.event_sink,
    )
    turn_sink = compose_turn_event_sinks(
        make_journal_turn_event_sink(journal, clock_fn=deps.effective_clock),
        deps.turn_sink,
    )
    return observer, event_sink, turn_sink


def _resolve_transport_credentials(
    deps: AddGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> TransportCredentials | ReplaySentinelCredentials | None:
    if runtime is not None and runtime.transport_credentials is not None:
        return runtime.transport_credentials
    return deps.transport_credentials


def _can_use_replay_sentinel_for_install(
    deps: AddGraphDeps,
    credentials: Any,
    installer: ToolkitInstaller | None = None,
) -> bool:
    """Permit 04.6 ReplaySentinelCredentials ONLY with explicit offline replay adapters (never live)."""
    if not is_replay_sentinel_credentials(credentials):
        return False
    eff_installer = deps.installer if deps.installer is not None else installer
    if deps.installer is None or isinstance(eff_installer, SystemToolkitInstaller):
        return False
    return deps.host_reader_factory is not None or deps.rights_rechecker is not None


def _resolve_installer(
    deps: AddGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> ToolkitInstaller | None:
    if deps.installer is not None:
        return deps.installer
    if runtime is not None:
        return cast("ToolkitInstaller | None", getattr(runtime, "installer", None))
    return None


def _scrub_secret_text(text: str, *, raw_key: str | None = None) -> str:
    cleaned = str(redact_secrets(text))
    if raw_key:
        cleaned = cleaned.replace(raw_key, "[REDACTED]")
        for line in raw_key.splitlines():
            stripped = line.strip()
            if len(stripped) >= 8:
                cleaned = cleaned.replace(stripped, "[REDACTED]")
    return cleaned


def _extract_raw_ssh_key(credentials: Any) -> str | None:
    if credentials is None or is_replay_sentinel_credentials(credentials):
        return None
    get_key = getattr(credentials, "get_ssh_key", None)
    if callable(get_key):
        val = get_key()
        return val if isinstance(val, str) else None
    return None


def _scrub_for_credentials(text: str, credentials: Any) -> str:
    raw_key = _extract_raw_ssh_key(credentials)
    return _scrub_secret_text(text, raw_key=raw_key)


def _scrub_value_for_credentials(
    value: Any,
    credentials: Any,
) -> Any:
    redacted = redact_secrets(value)
    raw_key = _extract_raw_ssh_key(credentials)
    if not raw_key:
        return redacted

    def _walk(item: Any) -> Any:
        if isinstance(item, str):
            return _scrub_secret_text(item, raw_key=raw_key)
        if isinstance(item, list):
            return [_walk(el) for el in item]
        if isinstance(item, dict):
            return {k: _walk(v) for k, v in item.items()}
        return item

    return _walk(redacted)


def _resolve_host_reader_and_context(
    deps: AddGraphDeps,
    runtime: SessionRuntimeContext | None,
    form: InspectorFormProjection,
) -> tuple[HostReader, HostRuntimeContext, str | None]:
    """Construct backend-only ``HostReader`` and ``HostRuntimeContext`` without leaking credentials."""
    creds = _resolve_transport_credentials(deps, runtime)
    raw_key: str | None = _extract_raw_ssh_key(creds)
    if (
        creds is not None
        and not is_replay_sentinel_credentials(creds)
        and getattr(creds, "ip", None) != form.conn_ip
    ):
        raise InvalidStateError(
            f"Transport credentials IP {getattr(creds, 'ip', None)!r} disagrees "
            f"with admitted form IP {form.conn_ip!r}"
        )

    if deps.host_reader_factory is not None:
        reader = deps.host_reader_factory(form, cast("TransportCredentials | None", creds))
    else:
        if creds is None:
            raise InvalidStateError(
                "Cannot construct HostReader without backend transport_credentials or host_reader_factory"
            )
        if is_replay_sentinel_credentials(creds):
            raise InvalidStateError(
                "ReplaySentinelCredentials cannot construct a live SSH Connection or HostReader"
            )
        real_creds = cast(TransportCredentials, creds)
        if deps.connection_factory is not None:
            conn = deps.connection_factory(form, real_creds)
        else:
            if not deps.known_hosts:
                raise InvalidStateError(
                    "AddGraphDeps.known_hosts is required to construct default SSH Connection"
                )
            conn = Connection(
                host=real_creds.ip,
                user=real_creds.user,
                private_key=real_creds.get_ssh_key(),
                known_hosts=deps.known_hosts,
                port=deps.ssh_port,
            )
        reader = HostReader(conn, retry_delay_s=deps.ssh_retry_delay_s)

    if deps.host_runtime_context_factory is not None:
        host_ctx = deps.host_runtime_context_factory(form)
    else:
        host_ctx = HostRuntimeContext(install_policies=deps.install_policies)
    return reader, host_ctx, raw_key


def _closed_add_update(
    add_state: AddGraphState,
    *,
    reason: CloseReason,
    final_message: str | None = None,
    final_speaker: SpeakerKind = "system",
    step_name: str | None = None,
    needs_reconciliation: bool = False,
) -> dict[str, Any]:
    return {
        "add_state": add_state_to_dict(add_state),
        "next_route": "end",
        "pending_wait_call": None,
        "pending_wait_kind": None,
        "prepared_wait": None,
        "close_reason": reason,
        "final_message": (
            final_message if final_message is not None else technical_message_for_close(reason)
        ),
        "final_speaker": final_speaker,
        "assistant_reply_before_close": None,
        "step_name": step_name or str(reason),
        "needs_reconciliation": needs_reconciliation,
    }


def _resolve_admitted_form_and_op(
    state: Mapping[str, Any],
    deps: AddGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> tuple[InspectorFormProjection, str, str | None]:
    """Validate preflight admission gate before starting inspector (0 model calls if unadmitted)."""
    raw_status = state.get("preflight_status")
    if raw_status is not None and raw_status != "admitted":
        raise FormNotAdmittedError(
            f"Cannot start add graph with preflight_status={raw_status!r} (expected 'admitted')"
        )

    preflight_operation_id = _resolve_preflight_operation_id(state, deps, runtime)

    form: InspectorFormProjection | None = None
    raw_admitted = state.get("admitted_form")
    if isinstance(raw_admitted, Mapping):
        try:
            form = project_inspector_form(raw_admitted)
        except InvalidStateError as exc:
            raise FormNotAdmittedError(f"Invalid admitted_form: {exc}") from exc
    else:
        form_ip = state.get("form_ip")
        form_user = state.get("form_user")
        form_description = state.get("form_description")
        if (
            isinstance(form_ip, str)
            and form_ip.strip()
            and isinstance(form_user, str)
            and form_user.strip()
            and isinstance(form_description, str)
            and form_description.strip()
        ):
            form = project_inspector_form(
                {
                    "conn-ip": form_ip,
                    "conn-user": form_user,
                    "description": form_description,
                }
            )

    if form is None:
        raise FormNotAdmittedError(
            "Cannot start add graph without an admitted form snapshot (conn-ip, conn-user, description)"
        )

    operation_id = _resolve_install_operation_id(
        state,
        deps,
        runtime,
        preflight_operation_id=preflight_operation_id,
    )
    if operation_id is None:
        raise FormNotAdmittedError(
            "Cannot start add graph without a verified preflight operation_id"
        )
    return form, operation_id, preflight_operation_id


def _record_closed_reason_write(
    turn_sink: RoleTurnEventSink | None,
    *,
    session_id: str,
    role: RoleName,
    turn_id: str,
    close_reason: CloseReason,
    transition_reason: str,
    ts: datetime,
    parent_context: TelemetryParentContext | None,
    call_id: str | None = None,
    wait_id: str | None = None,
) -> None:
    if turn_sink is None:
        return
    kwargs: dict[str, Any] = {
        "scope_kind": "session",
        "scope_id": session_id,
        "scope": "add",
        "role": role,
        "turn_id": turn_id,
        "phase": "applied",
        "field_name": "closed_reason",
        "before_safe": {"closed_reason": None},
        "after_safe": {"closed_reason": close_reason},
        "next_node": "end",
        "transition_reason": transition_reason,
        "close_reason": close_reason,
        "ts": ts,
        "parent_context": parent_context,
    }
    if call_id is not None:
        kwargs["call_id"] = call_id
    if wait_id is not None:
        kwargs["wait_id"] = wait_id
    turn_sink.on_state_write(**kwargs)


# ---------------------------------------------------------------------------
# Secret-Scrubbed Journaling, Evidence, Rights Recheck & Compensation Helpers
# ---------------------------------------------------------------------------


def _build_mandatory_inputs_evidence(
    receipt: InstallReceipt,
    manifest_spec: InstallManifestSpec,
    validation: Any,
) -> list[dict[str, Any]]:
    """Build per-required-source evidence summary (reuses U's ``validation.mandatory_inputs`` when available)."""
    existing = getattr(validation, "mandatory_inputs", None)
    if (
        isinstance(existing, Sequence)
        and not isinstance(existing, (str, bytes))
        and len(existing) > 0
        and all(isinstance(item, Mapping) for item in existing)
    ):
        return [dict(item) for item in existing]

    from stackhand.app.install import InstallEvidenceRecord

    parsed_records: list[InstallEvidenceRecord] = []
    if isinstance(receipt.records, Sequence) and not isinstance(receipt.records, (str, bytes)):
        for raw_rec in receipt.records:
            try:
                parsed_records.append(InstallEvidenceRecord.parse(raw_rec))
            except (ValueError, TypeError):
                continue

    entries: list[dict[str, Any]] = []
    for req in manifest_spec.required_sources:
        matched_new: InstallEvidenceRecord | None = None
        matched_any: InstallEvidenceRecord | None = None
        for rec in parsed_records:
            if (
                rec.profile == req.profile
                and rec.src == req.src
                and rec.kind == req.kind
                and rec.v == req.v
                and rec.site == req.site
                and rec.target == req.target
                and (req.input is None or rec.input == req.input)
            ):
                if matched_any is None:
                    matched_any = rec
                if rec.new_write is True:
                    matched_new = rec
                    break
        chosen = matched_new or matched_any
        entries.append(
            {
                "profile": req.profile,
                "src": req.src,
                "kind": req.kind,
                "v": req.v,
                "site": req.site,
                "target": req.target,
                "input": req.input,
                "observed": chosen.observed if chosen is not None else None,
                "new_write": chosen.new_write if chosen is not None else None,
                "matched": matched_new is not None,
            }
        )
    return entries


def _format_install_failed_clean_message(
    warning: str | None,
    *,
    detail: str | None = None,
) -> str:
    if warning and warning.strip():
        return warning.strip()
    if detail and detail.strip():
        return f"Установка компонентов мониторинга не выполнена: {detail.strip()} Сервер не добавлен."
    return "Установка компонентов мониторинга не выполнена. Изменения отменены, сервер не добавлен."


def _format_install_failed_residual_message(
    warning: str | None,
    residual: Sequence[str],
) -> str:
    if warning and warning.strip():
        return warning.strip()
    remnants = ", ".join(residual) if residual else "компоненты тулкита"
    return (
        "Установка компонентов мониторинга не завершена, сервер не добавлен. "
        f"Предупреждение: на хосте остались компоненты ({remnants})."
    )


def _safe_journal_add_step(
    journal: JournalStore | None,
    *,
    session_id: str,
    step: str,
    outcome: str,
    details: Mapping[str, Any] | None = None,
    operation_id: str | None = None,
    server_id: str | None = None,
    role: str | None = None,
    turn_id: str | None = None,
    ts: datetime | None = None,
    clock_fn: Callable[[], datetime] | None = None,
    env: JournalEnv = "client",
    credentials: Any = None,
    needs_reconciliation_on_failure: bool = True,
    parent_context: TelemetryParentContext | None = None,
    duration_ns: int | None = None,
    duration_reason: str | None = None,
) -> None:
    """Record an `add.step` journal entry with strict secret scrubbing & fallback on DB outage."""
    if journal is None:
        return
    eff_ts = ts if ts is not None else (clock_fn() if clock_fn is not None else None)
    clean_details: dict[str, Any] | None = None
    if details is not None:
        clean_details = _scrub_value_for_credentials(dict(details), credentials)
    try:
        journal.record_add_step(
            scope_kind="session",
            scope_id=session_id,
            step=step,
            outcome=outcome,
            details=clean_details,
            operation_id=operation_id,
            server_id=server_id,
            role=role,
            turn_id=turn_id,
            ts=eff_ts,
            env=env,
            parent_context=parent_context,
            duration_ns=duration_ns,
            duration_reason=duration_reason,
        )
    except JournalStorageError as exc:
        journal.record_system_error_safe(
            scope_kind="session",
            scope_id=session_id,
            step=step,
            detail=_scrub_for_credentials(
                f"Failed to record add.step ({step}={outcome}): {exc}",
                credentials,
            ),
            exception_type=type(exc).__name__,
            needs_reconciliation=needs_reconciliation_on_failure,
            context={
                "operation_id": operation_id,
                "server_id": server_id,
                "step": step,
                "outcome": outcome,
                "details": clean_details,
            },
            ts=eff_ts,
            close_session=False,
        )


def _safe_journal_system_error(
    journal: JournalStore | None,
    *,
    session_id: str,
    step: str,
    detail: str,
    exception_type: str | None = None,
    needs_reconciliation: bool = False,
    context: Mapping[str, Any] | None = None,
    credentials: Any = None,
    ts: datetime | None = None,
    clock_fn: Callable[[], datetime] | None = None,
) -> None:
    """Record a `system.error` entry safely (falling back to JSON app log if SQLite is down)."""
    if journal is None:
        return
    eff_ts = ts if ts is not None else (clock_fn() if clock_fn is not None else None)
    safe_detail = _scrub_for_credentials(detail, credentials)
    safe_ctx: dict[str, Any] | None = None
    if context is not None:
        safe_ctx = _scrub_value_for_credentials(dict(context), credentials)
    journal.record_system_error_safe(
        scope_kind="session",
        scope_id=session_id,
        step=step,
        detail=safe_detail,
        exception_type=exception_type,
        needs_reconciliation=needs_reconciliation,
        context=safe_ctx,
        ts=eff_ts,
        close_session=False,
    )


def _safe_update_intent_status(
    server_repo: ServerRepository,
    operation_id: str,
    status: str,
) -> None:
    try:
        server_repo.update_install_intent_status(operation_id, status)
    except ServerError:
        return


async def _reconcile_host_install(
    installer: ToolkitInstaller,
    *,
    intent: InstallIntent,
    credentials: Any,
    timeout_s: float,
) -> InstallReceipt | None:
    from stackhand.app.graph_adapter import InstallReceipt as RuntimeInstallReceipt

    reconcile_fn = getattr(installer, "reconcile_install", None)
    if not callable(reconcile_fn):
        return None
    result = reconcile_fn(intent=intent, credentials=credentials)
    if inspect.isawaitable(result):
        result = await asyncio.wait_for(result, timeout=timeout_s)
    if not isinstance(result, RuntimeInstallReceipt):
        return None
    return result


async def _compensate_host_install(
    installer: ToolkitInstaller,
    *,
    intent: InstallIntent,
    credentials: Any,
    timeout_s: float,
) -> CompensationReceipt:
    from stackhand.app.install import CompensationReceipt as RuntimeCompensationReceipt

    valid_outcomes = frozenset({"cleaned", "partial", "unknown"})

    async def _run_comp() -> CompensationReceipt:
        typed_fn = getattr(installer, "compensate_install", None)
        if callable(typed_fn):
            res = typed_fn(intent=intent, credentials=credentials)
            if inspect.isawaitable(res):
                res = await res
            if isinstance(res, RuntimeCompensationReceipt):
                return RuntimeCompensationReceipt(
                    outcome=res.outcome,
                    residual=tuple(res.residual),
                    detail=_scrub_for_credentials(res.detail, credentials),
                )
            return RuntimeCompensationReceipt(
                outcome="unknown",
                detail="Installer returned unexpected compensation receipt type.",
            )

        raw_outcome, raw_residual = await installer.compensate(
            intent=intent,
            credentials=credentials,
        )
        norm_outcome = cast(
            Literal["cleaned", "partial", "unknown"],
            raw_outcome if raw_outcome in valid_outcomes else "unknown",
        )
        return RuntimeCompensationReceipt(
            outcome=norm_outcome,
            residual=tuple(str(item) for item in raw_residual),
            detail="",
        )

    try:
        return await asyncio.wait_for(_run_comp(), timeout=timeout_s)
    except TimeoutError:
        return RuntimeCompensationReceipt(
            outcome="unknown",
            residual=(),
            detail=f"Compensation timed out after {timeout_s:g}s.",
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 — compensation faults map cleanly to unknown outcome
        return RuntimeCompensationReceipt(
            outcome="unknown",
            residual=(),
            detail=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
        )


async def _recheck_install_rights_post_confirm(
    deps: AddGraphDeps,
    runtime: SessionRuntimeContext | None,
    *,
    admitted_form: InspectorFormProjection,
    credentials: Any,
    supported_tags: tuple[str, ...],
) -> tuple[RightsRecheckResult, str]:
    """Re-verify exact install rights after `confirm` and strictly before first host mutation."""
    from stackhand.app.install import RightsRecheckResult as RuntimeRightsRecheckResult

    if deps.rights_rechecker is not None:
        try:
            res = await deps.rights_rechecker.recheck(credentials, supported_tags)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — failed pre-mutation rights check leaves host clean
            res = RuntimeRightsRecheckResult(
                ok=False,
                code="recheck_error",
                detail=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
            )
        return res, "rights_rechecker"

    has_reader_config = (
        deps.recheck_install_rights_handler is not None
        or deps.host_reader_factory is not None
        or deps.connection_factory is not None
        or bool(deps.known_hosts)
    )
    if has_reader_config:
        raw_key: str | None = _extract_raw_ssh_key(credentials)
        try:
            reader, _, raw_key = _resolve_host_reader_and_context(deps, runtime, admitted_form)
            if deps.recheck_install_rights_handler is not None:
                maybe = deps.recheck_install_rights_handler(
                    admitted_form,
                    supported_tags,
                    reader,
                    deps.install_policies,
                )
                if inspect.isawaitable(maybe):
                    await maybe
            else:
                await reader.recheck_install_rights(
                    supported_tags,
                    deps.install_policies,
                    timeout_s=deps.ssh_check_timeout_s,
                )
        except asyncio.CancelledError:
            raise
        except TransportFailure as exc:
            return (
                RuntimeRightsRecheckResult(
                    ok=False,
                    code=exc.error.subcode,
                    detail=_scrub_secret_text(exc.error.comment, raw_key=raw_key),
                ),
                "host_reader",
            )
        except Exception as exc:  # noqa: BLE001 — failed pre-mutation rights check leaves host clean
            return (
                RuntimeRightsRecheckResult(
                    ok=False,
                    code="recheck_error",
                    detail=_scrub_secret_text(str(exc) or type(exc).__name__, raw_key=raw_key),
                ),
                "host_reader",
            )
        return RuntimeRightsRecheckResult(ok=True, detail="", code=None), "host_reader"

    return RuntimeRightsRecheckResult(ok=True, detail="", code=None), "unconfigured_passthrough"


# ---------------------------------------------------------------------------
# Decomposed `install_toolkit` Helpers & Node
# ---------------------------------------------------------------------------


def _resolve_manifest_and_create_intent(
    *,
    deps: AddGraphDeps,
    add_state: AddGraphState,
    payload: AddConsentPayload,
    consent_dict: dict[str, Any] | None,
    server_repo: ServerRepository,
    installer: ToolkitInstaller,
    journal: JournalStore | None,
    credentials: Any,
    parent_context: TelemetryParentContext | None,
    operation_id: str,
    preflight_operation_id: str | None,
    revision: int,
    conn_ip: str,
    conn_user: str,
    ssh_key_for_intent: str,
) -> tuple[InstallIntent | None, InstallManifestSpec | None, dict[str, Any] | None]:
    """Resolve `InstallManifestSpec`, verify card alignment, and persist `InstallIntent` before host mutation."""
    from stackhand.app.install import build_default_manifest_spec

    assert add_state.current_card is not None and add_state.artifact is not None

    planned_server_id = deps.next_server_id()
    inspected_on = (
        deps.inspected_on_factory()
        if deps.inspected_on_factory is not None
        else deps.effective_clock().date()
    )
    try:
        clean_tags = validate_tags(add_state.current_card.tags)
        if deps.manifest_spec is not None:
            manifest_spec = deps.manifest_spec
        elif deps.manifest_spec_factory is not None:
            manifest_spec = deps.manifest_spec_factory(payload)
        elif isinstance(installer, SystemToolkitInstaller):
            eff_version = (
                deps.manifest_version
                if deps.manifest_version in installer.catalog.versions
                else installer.catalog.active_version
            )
            now_preview_iso = deps.effective_clock().astimezone(UTC).isoformat()
            preview_intent = InstallIntent(
                operation_id=operation_id,
                session_id=add_state.thread_id,
                server_id=planned_server_id or "preview",
                card_revision=revision,
                manifest_version=eff_version,
                ip=conn_ip,
                user=conn_user,
                server_name=add_state.current_card.server_name,
                short_desc=add_state.current_card.short_desc,
                full_desc=add_state.artifact.full_desc,
                tags=tuple(clean_tags),
                tags_short_desc=dict(add_state.current_card.tags_short_desc),
                tags_full_desc=dict(add_state.artifact.tags_full_desc),
                inspected_on=inspected_on,
                install_spec=None,
                status="pending",
                created_at=now_preview_iso,
                updated_at=now_preview_iso,
            )
            toolkit_manifest = installer.build_manifest_for_intent(preview_intent)
            manifest_spec = manifest_to_install_spec(toolkit_manifest)
        else:
            manifest_spec = build_default_manifest_spec(deps.manifest_version, clean_tags)
    except Exception as exc:  # noqa: BLE001 — invalid manifest spec aborts before host mutation
        _safe_journal_system_error(
            journal,
            session_id=add_state.thread_id,
            step="intent_saved",
            detail=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
            exception_type=type(exc).__name__,
            needs_reconciliation=False,
            context={"operation_id": operation_id, "card_revision": revision},
            credentials=credentials,
            clock_fn=deps.effective_clock,
        )
        add_state.closed_reason = "internal_error"
        return (
            None,
            None,
            {
                "consent_handoff": consent_dict,
                "verified_install": None,
                "operation_id": operation_id,
                "install_operation_id": operation_id,
                "preflight_operation_id": preflight_operation_id,
                "install_server_id": planned_server_id,
                "install_manifest_version": deps.manifest_version,
                "install_compensated": False,
                "install_compensation_outcome": None,
                "install_residual": [],
                "install_failure_step": "intent_saved",
                **_closed_add_update(
                    add_state,
                    reason="internal_error",
                    final_message=INTERNAL_ERROR_USER_MESSAGE,
                    final_speaker="system",
                    step_name="intent_saved",
                    needs_reconciliation=False,
                ),
            },
        )

    card_supported = {tag for tag in clean_tags if not tag.startswith("unsupported:")}
    if card_supported != set(manifest_spec.supported_tags):
        _safe_journal_system_error(
            journal,
            session_id=add_state.thread_id,
            step="intent_saved",
            detail=(
                f"Manifest supported_tags {manifest_spec.supported_tags!r} do not match "
                f"confirmed card supported tags {sorted(card_supported)!r}."
            ),
            needs_reconciliation=False,
            context={"operation_id": operation_id, "card_revision": revision},
            credentials=credentials,
            clock_fn=deps.effective_clock,
        )
        add_state.closed_reason = "internal_error"
        return (
            None,
            None,
            {
                "consent_handoff": consent_dict,
                "verified_install": None,
                "operation_id": operation_id,
                "install_operation_id": operation_id,
                "preflight_operation_id": preflight_operation_id,
                "install_server_id": planned_server_id,
                "install_manifest_version": manifest_spec.manifest_version,
                "install_compensated": False,
                "install_compensation_outcome": None,
                "install_residual": [],
                "install_failure_step": "intent_saved",
                **_closed_add_update(
                    add_state,
                    reason="internal_error",
                    final_message=INTERNAL_ERROR_USER_MESSAGE,
                    final_speaker="system",
                    step_name="intent_saved",
                    needs_reconciliation=False,
                ),
            },
        )

    # 1. Persist InstallIntent BEFORE touching the host.
    try:
        intent = server_repo.create_install_intent(
            operation_id=operation_id,
            session_id=add_state.thread_id,
            card_revision=revision,
            manifest_version=manifest_spec.manifest_version,
            conn_ip=conn_ip,
            conn_user=conn_user,
            ssh_key=ssh_key_for_intent,
            server_name=add_state.current_card.server_name,
            short_desc=add_state.current_card.short_desc,
            full_desc=add_state.artifact.full_desc,
            tags=clean_tags,
            tags_short_desc=add_state.current_card.tags_short_desc,
            tags_full_desc=add_state.artifact.tags_full_desc,
            inspected_on=inspected_on,
            server_id=planned_server_id,
            install_spec=manifest_spec.to_install_spec_dict(),
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 — intent persistence failure aborts BEFORE host mutation
        _safe_journal_system_error(
            journal,
            session_id=add_state.thread_id,
            step="intent_saved",
            detail=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
            exception_type=type(exc).__name__,
            needs_reconciliation=False,
            context={
                "operation_id": operation_id,
                "server_id": planned_server_id,
                "card_revision": revision,
                "manifest_version": manifest_spec.manifest_version,
            },
            credentials=credentials,
            clock_fn=deps.effective_clock,
        )
        add_state.closed_reason = "internal_error"
        return (
            None,
            None,
            {
                "consent_handoff": consent_dict,
                "verified_install": None,
                "operation_id": operation_id,
                "install_operation_id": operation_id,
                "preflight_operation_id": preflight_operation_id,
                "install_server_id": planned_server_id,
                "install_manifest_version": manifest_spec.manifest_version,
                "install_compensated": False,
                "install_compensation_outcome": None,
                "install_residual": [],
                "install_failure_step": "intent_saved",
                **_closed_add_update(
                    add_state,
                    reason="internal_error",
                    final_message=INTERNAL_ERROR_USER_MESSAGE,
                    final_speaker="system",
                    step_name="intent_saved",
                    needs_reconciliation=False,
                ),
            },
        )

    base_install_ids: dict[str, Any] = {
        "card_revision": intent.card_revision,
        "manifest_version": intent.manifest_version,
        "operation_id": intent.operation_id,
        "server_id": intent.server_id,
        "preflight_operation_id": preflight_operation_id,
    }
    _safe_journal_add_step(
        journal,
        session_id=add_state.thread_id,
        step="intent_saved",
        outcome="saved",
        details={
            **base_install_ids,
            "supported_tags": list(manifest_spec.supported_tags),
            "required_sources": [spec.describe() for spec in manifest_spec.required_sources],
        },
        operation_id=intent.operation_id,
        server_id=intent.server_id,
        clock_fn=deps.effective_clock,
        env=deps.env,
        credentials=credentials,
        parent_context=parent_context,
    )
    return intent, manifest_spec, None


async def _execute_single_install(
    *,
    deps: AddGraphDeps,
    installer: ToolkitInstaller,
    intent: InstallIntent,
    manifest_spec: InstallManifestSpec,
    base_install_ids: Mapping[str, Any],
    session_id: str,
    last_turn_id: str | None,
    journal: JournalStore | None,
    turn_sink: RoleTurnEventSink | None,
    credentials: Any,
    parent_context: TelemetryParentContext | None,
) -> tuple[InstallReceipt, int]:
    """Run ``installer.install`` AT MOST ONCE under ``deps.install_timeout_s`` (RD-005: 120.0 s)."""
    from stackhand.app.graph_adapter import InstallReceipt as RuntimeInstallReceipt

    _safe_journal_add_step(
        journal,
        session_id=session_id,
        step="install",
        outcome="started",
        details={
            **base_install_ids,
            "supported_tags": list(manifest_spec.supported_tags),
            "install_timeout_s": deps.install_timeout_s,
        },
        operation_id=intent.operation_id,
        server_id=intent.server_id,
        clock_fn=deps.effective_clock,
        env=deps.env,
        credentials=credentials,
        parent_context=parent_context,
    )

    install_t0 = time.monotonic_ns()
    install_ssh_attempts: list[dict[str, Any]] = []
    try:
        with collect_ssh_attempts_compat() as collected_install_attempts:
            try:
                raw_receipt = await asyncio.wait_for(
                    installer.install(intent=intent, credentials=cast(Any, credentials)),
                    timeout=deps.install_timeout_s,
                )
            finally:
                install_ssh_attempts = list(collected_install_attempts)
        if isinstance(raw_receipt, RuntimeInstallReceipt):
            receipt = raw_receipt
        else:
            receipt = RuntimeInstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="unknown",
                failure_step="invalid_receipt_type",
                warning="Installer returned unexpected receipt type.",
            )
    except TimeoutError:
        receipt = RuntimeInstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="unknown",
            failure_step="install_timeout",
            warning=f"Install timed out after {deps.install_timeout_s:g}s.",
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 — lost response / transport crash -> unknown -> reconcile
        receipt = RuntimeInstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="unknown",
            failure_step="install_exception",
            warning=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
        )
    install_duration_ns = max(0, time.monotonic_ns() - install_t0)
    if install_ssh_attempts:
        emit_ssh_attempts_to_sink(
            turn_sink,
            install_ssh_attempts,
            scope_kind="session",
            scope_id=session_id,
            turn_id=last_turn_id,
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
    return receipt, install_duration_ns


async def _reconcile_unknown_install_receipt(
    *,
    deps: AddGraphDeps,
    installer: ToolkitInstaller,
    intent: InstallIntent,
    manifest_spec: InstallManifestSpec,
    receipt: InstallReceipt,
    validation: Any,
    mandatory_inputs: list[dict[str, Any]],
    install_duration_ns: int,
    base_install_ids: Mapping[str, Any],
    session_id: str,
    last_turn_id: str | None,
    journal: JournalStore | None,
    turn_sink: RoleTurnEventSink | None,
    credentials: Any,
    parent_context: TelemetryParentContext | None,
) -> tuple[InstallReceipt, Any, list[dict[str, Any]]]:
    """Reconcile exact operation on uncertain/invalid receipt under ``deps.rollback_timeout_s``."""
    from stackhand.app.install import validate_install_receipt

    _safe_journal_add_step(
        journal,
        session_id=session_id,
        step="install",
        outcome="unknown",
        details={
            **base_install_ids,
            "reported_outcome": receipt.outcome,
            "validated_outcome": validation.effective_outcome,
            "receipt_valid": validation.valid,
            "receipt_reason": validation.reason,
            "reason": validation.reason,
            "mandatory_inputs": mandatory_inputs,
            "applied": list(receipt.applied),
            "residual": list(receipt.residual),
            "missing_sources": list(validation.missing_sources),
            "failure_step": receipt.failure_step,
            "needs_reconciliation": True,
        },
        operation_id=intent.operation_id,
        server_id=intent.server_id,
        clock_fn=deps.effective_clock,
        env=deps.env,
        credentials=credentials,
        parent_context=parent_context,
        duration_ns=install_duration_ns,
    )

    reconcile_t0 = time.monotonic_ns()
    reconcile_ssh_attempts: list[dict[str, Any]] = []
    try:
        with collect_ssh_attempts_compat() as collected_rec_attempts:
            try:
                reconciled_receipt = await _reconcile_host_install(
                    installer,
                    intent=intent,
                    credentials=credentials,
                    timeout_s=deps.rollback_timeout_s,
                )
            finally:
                reconcile_ssh_attempts = list(collected_rec_attempts)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 — reconcile fault preserves uncertainty
        reconcile_duration_ns = max(0, time.monotonic_ns() - reconcile_t0)
        if reconcile_ssh_attempts:
            emit_ssh_attempts_to_sink(
                turn_sink,
                reconcile_ssh_attempts,
                scope_kind="session",
                scope_id=session_id,
                turn_id=last_turn_id,
                ts=deps.effective_clock(),
                parent_context=parent_context,
            )
        reconciled_receipt = None
        _safe_journal_add_step(
            journal,
            session_id=session_id,
            step="install_reconcile",
            outcome="unknown",
            details={
                **base_install_ids,
                "reported_outcome": "unknown",
                "validated_outcome": "unknown",
                "receipt_valid": False,
                "receipt_reason": "reconcile_exception",
                "reason": "reconcile_exception",
                "mandatory_inputs": [],
                "applied": list(receipt.applied),
                "residual": list(receipt.residual),
                "failure_step": receipt.failure_step,
                "missing_sources": list(validation.missing_sources),
                "needs_reconciliation": True,
                "detail": _scrub_for_credentials(
                    str(exc) or type(exc).__name__,
                    credentials,
                ),
            },
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            clock_fn=deps.effective_clock,
            env=deps.env,
            credentials=credentials,
            parent_context=parent_context,
            duration_ns=reconcile_duration_ns,
        )
    else:
        reconcile_duration_ns = max(0, time.monotonic_ns() - reconcile_t0)
        if reconcile_ssh_attempts:
            emit_ssh_attempts_to_sink(
                turn_sink,
                reconcile_ssh_attempts,
                scope_kind="session",
                scope_id=session_id,
                turn_id=last_turn_id,
                ts=deps.effective_clock(),
                parent_context=parent_context,
            )

    if reconciled_receipt is not None:
        reconciled_validation = validate_install_receipt(
            reconciled_receipt,
            expected_operation_id=intent.operation_id,
            expected_server_id=intent.server_id,
            manifest_spec=manifest_spec,
        )
        reconciled_mandatory = _build_mandatory_inputs_evidence(
            reconciled_receipt,
            manifest_spec,
            reconciled_validation,
        )
        reconcile_needs_rec = reconciled_validation.effective_outcome == "unknown"
        _safe_journal_add_step(
            journal,
            session_id=session_id,
            step="install_reconcile",
            outcome=reconciled_validation.effective_outcome,
            details={
                **base_install_ids,
                "reported_outcome": reconciled_receipt.outcome,
                "validated_outcome": reconciled_validation.effective_outcome,
                "receipt_valid": reconciled_validation.valid,
                "receipt_reason": reconciled_validation.reason,
                "valid": reconciled_validation.valid,
                "reason": reconciled_validation.reason,
                "mandatory_inputs": reconciled_mandatory,
                "applied": list(reconciled_receipt.applied),
                "missing_sources": list(reconciled_validation.missing_sources),
                "failure_step": reconciled_receipt.failure_step,
                "residual": list(reconciled_receipt.residual),
                "needs_reconciliation": reconcile_needs_rec,
            },
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            clock_fn=deps.effective_clock,
            env=deps.env,
            credentials=credentials,
            parent_context=parent_context,
            duration_ns=reconcile_duration_ns,
        )
        return reconciled_receipt, reconciled_validation, reconciled_mandatory

    _safe_journal_add_step(
        journal,
        session_id=session_id,
        step="install_reconcile",
        outcome="unknown",
        details={
            **base_install_ids,
            "reported_outcome": receipt.outcome,
            "validated_outcome": "unknown",
            "receipt_valid": False,
            "receipt_reason": "reconcile_unavailable_or_unconfirmed",
            "reason": "reconcile_unavailable_or_unconfirmed",
            "mandatory_inputs": mandatory_inputs,
            "applied": list(receipt.applied),
            "residual": list(receipt.residual),
            "failure_step": receipt.failure_step,
            "missing_sources": list(validation.missing_sources),
            "needs_reconciliation": True,
        },
        operation_id=intent.operation_id,
        server_id=intent.server_id,
        clock_fn=deps.effective_clock,
        env=deps.env,
        credentials=credentials,
        parent_context=parent_context,
        duration_ns=reconcile_duration_ns,
    )
    return receipt, validation, mandatory_inputs


def _finalize_install_outcome(
    *,
    deps: AddGraphDeps,
    add_state: AddGraphState,
    intent: InstallIntent,
    receipt: InstallReceipt,
    validation: Any,
    mandatory_inputs: list[dict[str, Any]],
    install_duration_ns: int,
    base_install_ids: Mapping[str, Any],
    consent_dict: dict[str, Any] | None,
    preflight_operation_id: str | None,
    last_turn_id: str | None,
    server_repo: ServerRepository,
    journal: JournalStore | None,
    turn_sink: RoleTurnEventSink | None,
    credentials: Any,
    parent_context: TelemetryParentContext | None,
) -> dict[str, Any]:
    """Finalize validated install receipt into clean/residual/unknown closure or verified-ready handoff."""
    turn_label = last_turn_id or "install"

    if validation.effective_outcome == "failed_clean":
        _safe_update_intent_status(server_repo, intent.operation_id, "failed_clean")
        _safe_journal_add_step(
            journal,
            session_id=add_state.thread_id,
            step="install",
            outcome="failed_clean",
            details={
                **base_install_ids,
                "reported_outcome": receipt.outcome,
                "validated_outcome": validation.effective_outcome,
                "receipt_valid": validation.valid,
                "receipt_reason": validation.reason,
                "mandatory_inputs": mandatory_inputs,
                "failure_step": receipt.failure_step,
                "applied": list(receipt.applied),
                "residual": [],
                "missing_sources": list(validation.missing_sources),
                "needs_reconciliation": False,
            },
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            clock_fn=deps.effective_clock,
            env=deps.env,
            credentials=credentials,
            parent_context=parent_context,
            duration_ns=install_duration_ns,
        )
        add_state.closed_reason = "install_failed"
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=turn_label,
            close_reason="install_failed",
            transition_reason=receipt.failure_step or "install_failed_clean",
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
        safe_warning = (
            _scrub_for_credentials(receipt.warning, credentials) if receipt.warning else None
        )
        return {
            "consent_handoff": consent_dict,
            "verified_install": None,
            "operation_id": intent.operation_id,
            "install_operation_id": intent.operation_id,
            "preflight_operation_id": preflight_operation_id,
            "install_server_id": intent.server_id,
            "install_manifest_version": intent.manifest_version,
            "install_compensated": False,
            "install_compensation_outcome": None,
            "install_residual": [],
            "install_failure_step": receipt.failure_step,
            **_closed_add_update(
                add_state,
                reason="install_failed",
                final_message=_format_install_failed_clean_message(safe_warning),
                final_speaker="system",
                step_name=receipt.failure_step or "install_failed_clean",
                needs_reconciliation=False,
            ),
        }

    if validation.effective_outcome == "failed_residual":
        _safe_update_intent_status(server_repo, intent.operation_id, "failed_residual")
        _safe_journal_add_step(
            journal,
            session_id=add_state.thread_id,
            step="install",
            outcome="failed_residual",
            details={
                **base_install_ids,
                "reported_outcome": receipt.outcome,
                "validated_outcome": validation.effective_outcome,
                "receipt_valid": validation.valid,
                "receipt_reason": validation.reason,
                "mandatory_inputs": mandatory_inputs,
                "failure_step": receipt.failure_step,
                "applied": list(receipt.applied),
                "residual": list(receipt.residual),
                "missing_sources": list(validation.missing_sources),
                "needs_reconciliation": False,
            },
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            clock_fn=deps.effective_clock,
            env=deps.env,
            credentials=credentials,
            parent_context=parent_context,
            duration_ns=install_duration_ns,
        )
        add_state.closed_reason = "install_failed"
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=turn_label,
            close_reason="install_failed",
            transition_reason=receipt.failure_step or "install_failed_residual",
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
        safe_warning = (
            _scrub_for_credentials(receipt.warning, credentials) if receipt.warning else None
        )
        return {
            "consent_handoff": consent_dict,
            "verified_install": None,
            "operation_id": intent.operation_id,
            "install_operation_id": intent.operation_id,
            "preflight_operation_id": preflight_operation_id,
            "install_server_id": intent.server_id,
            "install_manifest_version": intent.manifest_version,
            "install_compensated": False,
            "install_compensation_outcome": None,
            "install_residual": list(receipt.residual),
            "install_failure_step": receipt.failure_step,
            **_closed_add_update(
                add_state,
                reason="install_failed",
                final_message=_format_install_failed_residual_message(
                    safe_warning,
                    receipt.residual,
                ),
                final_speaker="system",
                step_name=receipt.failure_step or "install_failed_residual",
                needs_reconciliation=False,
            ),
        }

    if validation.effective_outcome != "ready":
        # Unresolved uncertainty: NEVER enter `save_server`, NEVER retry install, NEVER auto-clean!
        _safe_update_intent_status(server_repo, intent.operation_id, "unknown")
        _safe_journal_system_error(
            journal,
            session_id=add_state.thread_id,
            step="install_reconcile",
            detail=(
                f"Install outcome remained uncertain ({validation.reason}); "
                "commit and automatic cleanup skipped pending manual reconciliation."
            ),
            needs_reconciliation=True,
            context={
                **base_install_ids,
                "reason": validation.reason,
                "missing_sources": list(validation.missing_sources),
                "failure_step": receipt.failure_step,
            },
            credentials=credentials,
            clock_fn=deps.effective_clock,
        )
        add_state.closed_reason = "internal_error"
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=turn_label,
            close_reason="internal_error",
            transition_reason="install_reconcile",
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
        return {
            "consent_handoff": consent_dict,
            "verified_install": None,
            "operation_id": intent.operation_id,
            "install_operation_id": intent.operation_id,
            "preflight_operation_id": preflight_operation_id,
            "install_server_id": intent.server_id,
            "install_manifest_version": intent.manifest_version,
            "install_compensated": False,
            "install_compensation_outcome": None,
            "install_residual": list(receipt.residual),
            "install_failure_step": receipt.failure_step,
            **_closed_add_update(
                add_state,
                reason="internal_error",
                final_message=INTERNAL_ERROR_USER_MESSAGE,
                final_speaker="system",
                step_name="install_reconcile",
                needs_reconciliation=True,
            ),
        }

    # Strictly validated `ready`! Hand off to dedicated `save_server` node.
    _safe_journal_add_step(
        journal,
        session_id=add_state.thread_id,
        step="install",
        outcome="ready",
        details={
            **base_install_ids,
            "reported_outcome": receipt.outcome,
            "validated_outcome": validation.effective_outcome,
            "receipt_valid": validation.valid,
            "receipt_reason": validation.reason,
            "mandatory_inputs": mandatory_inputs,
            "applied": list(receipt.applied),
            "records_count": len(receipt.records),
            "residual": [],
            "failure_step": receipt.failure_step,
            "missing_sources": list(validation.missing_sources),
            "needs_reconciliation": False,
        },
        operation_id=intent.operation_id,
        server_id=intent.server_id,
        clock_fn=deps.effective_clock,
        env=deps.env,
        credentials=credentials,
        parent_context=parent_context,
        duration_ns=install_duration_ns,
    )
    verified = VerifiedInstallHandoff(
        operation_id=intent.operation_id,
        server_id=intent.server_id,
        manifest_version=intent.manifest_version,
        server_name=intent.server_name,
        ip=intent.ip,
        card_revision=intent.card_revision,
        applied=tuple(receipt.applied),
        records_count=len(receipt.records),
        ready_verified=True,
    )
    return {
        "add_state": add_state_to_dict(add_state),
        "consent_handoff": consent_dict,
        "verified_install": verified_install_to_dict(verified),
        "operation_id": intent.operation_id,
        "install_operation_id": intent.operation_id,
        "preflight_operation_id": preflight_operation_id,
        "install_server_id": intent.server_id,
        "install_manifest_version": intent.manifest_version,
        "install_compensated": False,
        "install_compensation_outcome": None,
        "install_residual": [],
        "install_failure_step": None,
        "next_route": "save_server",
        "step_name": "install_ready",
    }


async def install_toolkit(
    state: AddLangGraphState,
    config: RunnableConfig,
    *,
    deps: AddGraphDeps,
) -> dict[str, Any]:
    """Protected A12 installation node (0 model calls; strictly separated from `wait_card` & `save_server`).

    Executes:
    1. Persists `InstallIntent` with exact `InstallManifestSpec` BEFORE any host mutation.
    2. Re-verifies exact install rights for supported profiles BEFORE first host change.
    3. Runs `installer.install` AT MOST ONCE under `deps.install_timeout_s` (RD-005: 120.0 s).
    4. Validates receipt strictly via `stackhand.app.install.validate_install_receipt` and
       reconciles exact operation on uncertainty (`unknown` / lost response / invalid receipt)
       under `deps.rollback_timeout_s` (RD-005: 60.0 s) without ever retrying install or
       running premature cleanup.
    5. Routes to `save_server` ONLY on validated `ready` for the exact `(operation_id, server_id)`.
    """
    from stackhand.app.install import validate_install_receipt

    if deps.on_node_entered is not None:
        deps.on_node_entered("install_toolkit", state)

    add_state = add_state_from_dict(state["add_state"])
    if add_state.closed_reason is not None:
        return _closed_add_update(
            add_state, reason=add_state.closed_reason, step_name="closed_guard"
        )
    if (
        add_state.current_card is None
        or add_state.artifact is None
        or add_state.admitted_form is None
    ):
        raise InvalidStateError(
            "install_toolkit requires current_card, artifact, and admitted_form"
        )

    runtime = _extract_runtime(config)
    journal = _resolve_journal(deps, runtime)
    server_repo = _resolve_server_repo(deps, runtime)
    installer = _resolve_installer(deps, runtime)
    credentials = _resolve_transport_credentials(deps, runtime)
    _, _, turn_sink = _resolve_sinks_and_observer(deps, runtime)
    parent_context = _resolve_parent_context(deps, runtime)

    preflight_operation_id = _resolve_preflight_operation_id(state, deps, runtime)
    resolved_install_op = _resolve_install_operation_id(
        state,
        deps,
        runtime,
        preflight_operation_id=preflight_operation_id,
    )
    operation_id = resolved_install_op or ""
    wait_id = state.get("confirmed_wait_id") or ""
    revision = add_state.curator_quotas.shown_cards
    manifest_tags = supported_manifest_tags(add_state.artifact.tags)
    consent_text = state.get("confirmed_consent_text") or build_card_consent_text(
        add_state.current_card.tags
    )

    payload = AddConsentPayload(
        session_id=add_state.thread_id,
        operation_id=operation_id,
        command_id=state.get("confirmed_command_id"),
        preflight_operation_id=preflight_operation_id,
        wait_id=wait_id,
        revision=revision,
        card=add_state.current_card,
        artifact=add_state.artifact,
        supported_manifest_tags=manifest_tags,
        consent_text=consent_text,
        form=add_state.admitted_form,
    )
    consent_dict = consent_payload_to_dict(payload)

    _safe_journal_add_step(
        journal,
        session_id=add_state.thread_id,
        operation_id=operation_id or None,
        step="consent",
        outcome="accepted",
        details={
            "revision": revision,
            "card_revision": revision,
            "manifest_version": deps.manifest_version,
            "operation_id": operation_id or None,
            "server_id": deps.fixed_server_id,
            "preflight_operation_id": preflight_operation_id,
            "wait_id": wait_id,
            "supported_manifest_tags": list(manifest_tags),
        },
        role="curator",
        clock_fn=deps.effective_clock,
        env=deps.env,
        credentials=credentials,
        parent_context=parent_context,
    )

    replay_sentinel = is_replay_sentinel_credentials(credentials)
    replay_sentinel_allowed = _can_use_replay_sentinel_for_install(deps, credentials, installer)
    if (
        not operation_id
        or server_repo is None
        or installer is None
        or credentials is None
        or (replay_sentinel and not replay_sentinel_allowed)
    ):
        missing_parts = [
            name
            for name, val in (
                ("operation_id", operation_id),
                ("server_repo", server_repo),
                ("installer", installer),
                ("transport_credentials", credentials),
            )
            if not val
        ]
        if replay_sentinel and not replay_sentinel_allowed:
            precond_detail = (
                "Cannot start protected install: ReplaySentinelCredentials is rejected "
                "without explicit offline replay installer and reader/rechecker adapters."
            )
        else:
            precond_detail = (
                f"Cannot start protected install: missing {', '.join(missing_parts)}."
            )
        _safe_journal_system_error(
            journal,
            session_id=add_state.thread_id,
            step="install_precondition",
            detail=precond_detail,
            needs_reconciliation=False,
            context={
                "operation_id": operation_id or None,
                "missing": missing_parts,
                "replay_sentinel": replay_sentinel,
            },
            credentials=credentials,
            clock_fn=deps.effective_clock,
        )
        add_state.closed_reason = "internal_error"
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=state.get("last_turn_id") or "install",
            close_reason="internal_error",
            transition_reason="install_precondition",
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
        precond_return: dict[str, Any] = {
            "consent_handoff": consent_dict,
            "verified_install": None,
            "install_operation_id": operation_id or None,
            "preflight_operation_id": preflight_operation_id,
            "install_server_id": deps.fixed_server_id,
            "install_manifest_version": deps.manifest_version,
            "install_compensated": False,
            "install_compensation_outcome": None,
            "install_residual": [],
            "install_failure_step": "install_precondition",
            **_closed_add_update(
                add_state,
                reason="internal_error",
                final_message=INTERNAL_ERROR_USER_MESSAGE,
                final_speaker="system",
                step_name="install_precondition",
                needs_reconciliation=False,
            ),
        }
        if operation_id:
            precond_return["operation_id"] = operation_id
        return precond_return

    conn_ip = (
        add_state.admitted_form.conn_ip
        if replay_sentinel
        else cast(TransportCredentials, credentials).ip
    )
    conn_user = (
        add_state.admitted_form.conn_user
        if replay_sentinel
        else cast(TransportCredentials, credentials).user
    )
    ssh_key_for_intent = (
        REPLAY_SENTINEL_DB_KEY
        if replay_sentinel
        else cast(TransportCredentials, credentials).get_ssh_key()
    )

    # 0 & 1. Resolve exact InstallManifestSpec & persist InstallIntent BEFORE touching the host.
    intent, manifest_spec, intent_error_update = _resolve_manifest_and_create_intent(
        deps=deps,
        add_state=add_state,
        payload=payload,
        consent_dict=consent_dict,
        server_repo=server_repo,
        installer=installer,
        journal=journal,
        credentials=credentials,
        parent_context=parent_context,
        operation_id=operation_id,
        preflight_operation_id=preflight_operation_id,
        revision=revision,
        conn_ip=conn_ip,
        conn_user=conn_user,
        ssh_key_for_intent=ssh_key_for_intent,
    )
    if intent_error_update is not None:
        return intent_error_update
    assert intent is not None and manifest_spec is not None

    base_install_ids: dict[str, Any] = {
        "card_revision": intent.card_revision,
        "manifest_version": intent.manifest_version,
        "operation_id": intent.operation_id,
        "server_id": intent.server_id,
        "preflight_operation_id": preflight_operation_id,
    }

    # 2. Re-check install rights BEFORE first host change.
    recheck_t0 = time.monotonic_ns()
    with collect_ssh_attempts_compat() as recheck_attempts:
        recheck, recheck_mode = await _recheck_install_rights_post_confirm(
            deps,
            runtime,
            admitted_form=add_state.admitted_form,
            credentials=credentials,
            supported_tags=manifest_spec.supported_tags,
        )
    recheck_duration_ns = max(0, time.monotonic_ns() - recheck_t0)
    if recheck_attempts:
        emit_ssh_attempts_to_sink(
            turn_sink,
            recheck_attempts,
            scope_kind="session",
            scope_id=add_state.thread_id,
            turn_id=state.get("last_turn_id"),
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
    safe_recheck_detail = _scrub_for_credentials(recheck.detail, credentials)
    recheck_details: dict[str, Any] = {
        **base_install_ids,
        "supported_tags": list(manifest_spec.supported_tags),
        "mode": recheck_mode,
    }
    if recheck_mode != "unconfigured_passthrough":
        recheck_details["code"] = recheck.code
        recheck_details["detail"] = safe_recheck_detail
    _safe_journal_add_step(
        journal,
        session_id=add_state.thread_id,
        step="recheck_rights",
        outcome="ok" if recheck.ok else "failed_clean",
        details=recheck_details,
        operation_id=intent.operation_id,
        server_id=intent.server_id,
        clock_fn=deps.effective_clock,
        env=deps.env,
        credentials=credentials,
        parent_context=parent_context,
        duration_ns=recheck_duration_ns,
    )
    if not recheck.ok:
        _safe_update_intent_status(server_repo, intent.operation_id, "failed_clean")
        add_state.closed_reason = "install_failed"
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=state.get("last_turn_id") or "install",
            close_reason="install_failed",
            transition_reason="recheck_rights",
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
        return {
            "consent_handoff": consent_dict,
            "verified_install": None,
            "operation_id": intent.operation_id,
            "install_operation_id": intent.operation_id,
            "preflight_operation_id": preflight_operation_id,
            "install_server_id": intent.server_id,
            "install_manifest_version": intent.manifest_version,
            "install_compensated": False,
            "install_compensation_outcome": None,
            "install_residual": [],
            "install_failure_step": "recheck_rights",
            **_closed_add_update(
                add_state,
                reason="install_failed",
                final_message=_format_install_failed_clean_message(
                    None,
                    detail=safe_recheck_detail,
                ),
                final_speaker="system",
                step_name="recheck_rights",
                needs_reconciliation=False,
            ),
        }

    # 3. Run installer AT MOST ONCE under RD-005 `install_timeout_s` (default 120.0 s).
    receipt, install_duration_ns = await _execute_single_install(
        deps=deps,
        installer=installer,
        intent=intent,
        manifest_spec=manifest_spec,
        base_install_ids=base_install_ids,
        session_id=add_state.thread_id,
        last_turn_id=state.get("last_turn_id"),
        journal=journal,
        turn_sink=turn_sink,
        credentials=credentials,
        parent_context=parent_context,
    )

    # 4. Strict U09 receipt validation & exact-operation reconciliation on unknown/invalid receipt.
    validation = validate_install_receipt(
        receipt,
        expected_operation_id=intent.operation_id,
        expected_server_id=intent.server_id,
        manifest_spec=manifest_spec,
    )
    mandatory_inputs = _build_mandatory_inputs_evidence(receipt, manifest_spec, validation)

    if validation.effective_outcome == "unknown":
        receipt, validation, mandatory_inputs = await _reconcile_unknown_install_receipt(
            deps=deps,
            installer=installer,
            intent=intent,
            manifest_spec=manifest_spec,
            receipt=receipt,
            validation=validation,
            mandatory_inputs=mandatory_inputs,
            install_duration_ns=install_duration_ns,
            base_install_ids=base_install_ids,
            session_id=add_state.thread_id,
            last_turn_id=state.get("last_turn_id"),
            journal=journal,
            turn_sink=turn_sink,
            credentials=credentials,
            parent_context=parent_context,
        )

    # 5. Finalize clean/residual/unknown closure or emit VerifiedInstallHandoff -> `save_server`.
    return _finalize_install_outcome(
        deps=deps,
        add_state=add_state,
        intent=intent,
        receipt=receipt,
        validation=validation,
        mandatory_inputs=mandatory_inputs,
        install_duration_ns=install_duration_ns,
        base_install_ids=base_install_ids,
        consent_dict=consent_dict,
        preflight_operation_id=preflight_operation_id,
        last_turn_id=state.get("last_turn_id"),
        server_repo=server_repo,
        journal=journal,
        turn_sink=turn_sink,
        credentials=credentials,
        parent_context=parent_context,
    )


# ---------------------------------------------------------------------------
# Decomposed `save_server` Reconciliation Helper & Node
# ---------------------------------------------------------------------------


async def _reconcile_commit_failure(
    *,
    deps: AddGraphDeps,
    add_state: AddGraphState,
    verified: VerifiedInstallHandoff,
    intent: InstallIntent | None,
    exc: Exception,
    base_commit_ids: Mapping[str, Any],
    preflight_operation_id: str | None,
    last_turn_id: str | None,
    server_repo: ServerRepository,
    installer: ToolkitInstaller,
    journal: JournalStore | None,
    turn_sink: RoleTurnEventSink | None,
    credentials: Any,
    parent_context: TelemetryParentContext | None,
) -> dict[str, Any]:
    """Reconcile a finished-transaction commit failure through an independent SQLite read."""
    tx_completed = True
    intent_present = intent is not None
    intent_server_id_matches = bool(intent is not None and intent.server_id == verified.server_id)
    intent_operation_id_matches = bool(
        intent is not None and intent.operation_id == verified.operation_id
    )
    reconcile_t0 = time.monotonic_ns()
    reconciled = server_repo.reconcile_commit(
        verified.operation_id,
        verified.server_id,
        conn_ip=verified.ip,
    )
    reconcile_duration_ns = max(0, time.monotonic_ns() - reconcile_t0)

    # O-03-T08 CRITICAL GUARD: strictly require exact matching (operation_id, server_id)
    # on the loaded intent AND completed transaction BEFORE running host compensation!
    should_compensate = (
        tx_completed
        and reconciled.status == "absent"
        and reconciled.can_compensate
        and intent_present
        and intent_server_id_matches
        and intent_operation_id_matches
    )
    reconcile_needs_rec = (
        False
        if reconciled.status == "owned_committed"
        else bool(reconciled.needs_reconciliation or not should_compensate)
    )
    _safe_journal_add_step(
        journal,
        session_id=add_state.thread_id,
        step="commit_reconcile",
        outcome=reconciled.status,
        details={
            **base_commit_ids,
            "tx_completed": tx_completed,
            "commit_tx_finished": tx_completed,
            "reconcile_status": reconciled.status,
            "can_compensate": reconciled.can_compensate,
            "intent_present": intent_present,
            "intent_server_id_matches": intent_server_id_matches,
            "intent_operation_id_matches": intent_operation_id_matches,
            "compensation_executed": False,
            "compensation_outcome": None,
            "needs_reconciliation": reconcile_needs_rec,
            "observed_server_id": reconciled.observed_server_id,
            "observed_operation_id": reconciled.observed_operation_id,
            "commit_error_type": type(exc).__name__,
        },
        operation_id=verified.operation_id,
        server_id=verified.server_id,
        clock_fn=deps.effective_clock,
        env=deps.env,
        credentials=credentials,
        parent_context=parent_context,
        duration_ns=reconcile_duration_ns,
    )
    turn_label = last_turn_id or "save_server"

    if reconciled.status == "owned_committed":
        _safe_journal_add_step(
            journal,
            session_id=add_state.thread_id,
            step="commit",
            outcome="reconciled_committed",
            details={
                **base_commit_ids,
                "manifest_version": reconciled.manifest_version or verified.manifest_version,
            },
            operation_id=verified.operation_id,
            server_id=verified.server_id,
            clock_fn=deps.effective_clock,
            env=deps.env,
            credentials=credentials,
            parent_context=parent_context,
        )
        add_state.closed_reason = "added"
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=turn_label,
            close_reason="added",
            transition_reason="commit_reconciled",
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
        return {
            "operation_id": verified.operation_id,
            "install_operation_id": verified.operation_id,
            "preflight_operation_id": preflight_operation_id,
            "install_compensated": False,
            "install_compensation_outcome": None,
            "install_residual": [],
            "install_failure_step": None,
            **_closed_add_update(
                add_state,
                reason="added",
                final_message=(
                    f"Сервер «{verified.server_name}» добавлен в список. Логгеры установлены."
                ),
                final_speaker="system",
                step_name="commit_reconciled",
                needs_reconciliation=False,
            ),
        }

    if should_compensate:
        assert intent is not None
        _safe_update_intent_status(server_repo, verified.operation_id, "aborted")
        comp_t0 = time.monotonic_ns()
        with collect_ssh_attempts_compat() as comp_ssh_attempts:
            comp = await _compensate_host_install(
                installer,
                intent=intent,
                credentials=credentials,
                timeout_s=deps.rollback_timeout_s,
            )
        comp_duration_ns = max(0, time.monotonic_ns() - comp_t0)
        if comp_ssh_attempts:
            emit_ssh_attempts_to_sink(
                turn_sink,
                comp_ssh_attempts,
                scope_kind="session",
                scope_id=add_state.thread_id,
                turn_id=last_turn_id,
                ts=deps.effective_clock(),
                parent_context=parent_context,
            )
        comp_needs_reconcile = comp.outcome != "cleaned" or len(comp.residual) > 0
        _safe_journal_add_step(
            journal,
            session_id=add_state.thread_id,
            step="commit_compensate",
            outcome=comp.outcome,
            details={
                **base_commit_ids,
                "tx_completed": tx_completed,
                "commit_tx_finished": tx_completed,
                "reconcile_status": reconciled.status,
                "can_compensate": reconciled.can_compensate,
                "intent_present": intent_present,
                "intent_server_id_matches": intent_server_id_matches,
                "intent_operation_id_matches": intent_operation_id_matches,
                "compensation_executed": True,
                "compensation_outcome": comp.outcome,
                "needs_reconciliation": comp_needs_reconcile,
                "residual": list(comp.residual),
                "detail": comp.detail,
                "rollback_timeout_s": deps.rollback_timeout_s,
            },
            operation_id=verified.operation_id,
            server_id=verified.server_id,
            clock_fn=deps.effective_clock,
            env=deps.env,
            credentials=credentials,
            parent_context=parent_context,
            duration_ns=comp_duration_ns,
        )
        _safe_journal_system_error(
            journal,
            session_id=add_state.thread_id,
            step="commit_compensate",
            detail=(
                f"Commit failed and row confirmed absent; compensation outcome={comp.outcome}"
                + (f", residual={list(comp.residual)}" if comp.residual else "")
            ),
            exception_type=type(exc).__name__,
            needs_reconciliation=comp_needs_reconcile,
            context={
                **base_commit_ids,
                "compensation_outcome": comp.outcome,
                "residual": list(comp.residual),
            },
            credentials=credentials,
            clock_fn=deps.effective_clock,
        )
        add_state.closed_reason = "internal_error"
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=turn_label,
            close_reason="internal_error",
            transition_reason="commit_compensate",
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
        return {
            "operation_id": verified.operation_id,
            "install_operation_id": verified.operation_id,
            "preflight_operation_id": preflight_operation_id,
            "install_compensated": True,
            "install_compensation_outcome": comp.outcome,
            "install_residual": list(comp.residual),
            "install_failure_step": "commit",
            **_closed_add_update(
                add_state,
                reason="internal_error",
                final_message=INTERNAL_ERROR_USER_MESSAGE,
                final_speaker="system",
                step_name="commit_compensate",
                needs_reconciliation=comp_needs_reconcile,
            ),
        }

    # foreign_conflict, storage_unavailable, missing intent, or intent ID mismatch -> ZERO compensation!
    if reconciled.status == "foreign_conflict":
        _safe_update_intent_status(server_repo, verified.operation_id, "unknown")
    _safe_journal_system_error(
        journal,
        session_id=add_state.thread_id,
        step="commit_reconcile",
        detail=(
            f"Commit reconciliation returned {reconciled.status} "
            f"(intent_present={intent_present}, "
            f"intent_server_id_matches={intent_server_id_matches}, "
            f"intent_operation_id_matches={intent_operation_id_matches}); "
            "automatic host compensation blocked pending reconciliation."
        ),
        exception_type=type(exc).__name__,
        needs_reconciliation=True,
        context={
            **base_commit_ids,
            "reconcile_status": reconciled.status,
            "intent_present": intent_present,
            "intent_server_id_matches": intent_server_id_matches,
            "intent_operation_id_matches": intent_operation_id_matches,
            "observed_server_id": reconciled.observed_server_id,
            "observed_operation_id": reconciled.observed_operation_id,
        },
        credentials=credentials,
        clock_fn=deps.effective_clock,
    )
    add_state.closed_reason = "internal_error"
    _record_closed_reason_write(
        turn_sink,
        session_id=add_state.thread_id,
        role="curator",
        turn_id=turn_label,
        close_reason="internal_error",
        transition_reason="commit_reconcile",
        ts=deps.effective_clock(),
        parent_context=parent_context,
    )
    return {
        "operation_id": verified.operation_id,
        "install_operation_id": verified.operation_id,
        "preflight_operation_id": preflight_operation_id,
        "install_compensated": False,
        "install_compensation_outcome": None,
        "install_residual": [],
        "install_failure_step": "commit",
        **_closed_add_update(
            add_state,
            reason="internal_error",
            final_message=INTERNAL_ERROR_USER_MESSAGE,
            final_speaker="system",
            step_name="commit_reconcile",
            needs_reconciliation=True,
        ),
    }


async def save_server(
    state: AddLangGraphState,
    config: RunnableConfig,
    *,
    deps: AddGraphDeps,
) -> dict[str, Any]:
    """Protected A12 SQLite commit & independent reconciliation node (0 model calls).

    Reachable ONLY after `install_toolkit` strictly validates `ready` for `(operation_id, server_id)`.
    """
    from stackhand.app.install import UnsettledCommitTransactionError

    if deps.on_node_entered is not None:
        deps.on_node_entered("save_server", state)

    add_state = add_state_from_dict(state["add_state"])
    if add_state.closed_reason is not None:
        return _closed_add_update(
            add_state, reason=add_state.closed_reason, step_name="closed_guard"
        )

    runtime = _extract_runtime(config)
    journal = _resolve_journal(deps, runtime)
    server_repo = _resolve_server_repo(deps, runtime)
    installer = _resolve_installer(deps, runtime)
    credentials = _resolve_transport_credentials(deps, runtime)
    _, _, turn_sink = _resolve_sinks_and_observer(deps, runtime)
    parent_context = _resolve_parent_context(deps, runtime)

    verified = verified_install_from_dict(state.get("verified_install"))
    preflight_operation_id = _resolve_preflight_operation_id(state, deps, runtime)
    pinned_install_op = _non_empty_str(state.get("install_operation_id"))
    raw_state_op = _non_empty_str(state.get("operation_id"))
    if pinned_install_op is not None:
        expected_op: str | None = pinned_install_op
    elif raw_state_op is not None and (
        preflight_operation_id is None or raw_state_op != preflight_operation_id
    ):
        expected_op = raw_state_op
    else:
        expected_op = None
    replay_sentinel = is_replay_sentinel_credentials(credentials)
    replay_sentinel_allowed = _can_use_replay_sentinel_for_install(deps, credentials, installer)
    turn_label = state.get("last_turn_id") or "save_server"

    if (
        verified is None
        or not verified.ready_verified
        or (
            preflight_operation_id is not None
            and verified.operation_id == preflight_operation_id
        )
        or (expected_op is not None and verified.operation_id != expected_op)
        or server_repo is None
        or installer is None
        or credentials is None
        or (replay_sentinel and not replay_sentinel_allowed)
    ):
        _safe_journal_system_error(
            journal,
            session_id=add_state.thread_id,
            step="commit_precondition",
            detail=(
                "save_server refused commit: ReplaySentinelCredentials requires explicit offline replay adapters."
                if replay_sentinel and not replay_sentinel_allowed
                else (
                    "save_server refused commit: verified install operation_id collides with preflight_operation_id."
                    if verified is not None
                    and preflight_operation_id is not None
                    and verified.operation_id == preflight_operation_id
                    else "save_server refused commit without verified ready receipt and runtime handles."
                )
            ),
            needs_reconciliation=True,
            context={
                "operation_id": verified.operation_id if verified is not None else expected_op,
                "preflight_operation_id": preflight_operation_id,
                "server_id": verified.server_id if verified is not None else None,
                "replay_sentinel": replay_sentinel,
            },
            credentials=credentials,
            clock_fn=deps.effective_clock,
        )
        add_state.closed_reason = "internal_error"
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=turn_label,
            close_reason="internal_error",
            transition_reason="commit_precondition",
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
        return {
            "preflight_operation_id": preflight_operation_id,
            "install_compensated": False,
            "install_compensation_outcome": None,
            "install_failure_step": "commit_precondition",
            **_closed_add_update(
                add_state,
                reason="internal_error",
                final_message=INTERNAL_ERROR_USER_MESSAGE,
                final_speaker="system",
                step_name="commit_precondition",
                needs_reconciliation=True,
            ),
        }

    base_commit_ids: dict[str, Any] = {
        "card_revision": verified.card_revision,
        "manifest_version": verified.manifest_version,
        "operation_id": verified.operation_id,
        "server_id": verified.server_id,
        "preflight_operation_id": preflight_operation_id,
    }

    intent: InstallIntent | None = None
    commit_t0 = time.monotonic_ns()
    try:
        intent = server_repo.get_install_intent(verified.operation_id)
        if intent.operation_id != verified.operation_id or intent.server_id != verified.server_id:
            raise IntentMismatchError(
                f"Install intent ({intent.operation_id!r}, {intent.server_id!r}) disagrees "
                f"with verified ({verified.operation_id!r}, {verified.server_id!r})."
            )
        if deps.commit_hook is not None:
            hook_res = deps.commit_hook(server_repo, intent)
            if inspect.isawaitable(hook_res):
                await hook_res
        else:
            server_repo.commit_server_from_intent(
                intent.operation_id,
                intent.server_id,
                ready_verified=True,
            )
    except asyncio.CancelledError:
        raise
    except UnsettledCommitTransactionError as exc:
        # Original SQLite transaction is still in-flight/unsettled -> ZERO compensation!
        intent_present = intent is not None
        intent_server_id_matches = bool(
            intent is not None and intent.server_id == verified.server_id
        )
        intent_operation_id_matches = bool(
            intent is not None and intent.operation_id == verified.operation_id
        )
        _safe_journal_add_step(
            journal,
            session_id=add_state.thread_id,
            step="commit_reconcile",
            outcome="unsettled_transaction",
            details={
                **base_commit_ids,
                "tx_completed": False,
                "commit_tx_finished": False,
                "reconcile_status": "unsettled_transaction",
                "can_compensate": False,
                "intent_present": intent_present,
                "intent_server_id_matches": intent_server_id_matches,
                "intent_operation_id_matches": intent_operation_id_matches,
                "compensation_executed": False,
                "compensation_outcome": None,
                "needs_reconciliation": True,
                "detail": exc.detail,
            },
            operation_id=verified.operation_id,
            server_id=verified.server_id,
            clock_fn=deps.effective_clock,
            env=deps.env,
            credentials=credentials,
            parent_context=parent_context,
            duration_ns=max(0, time.monotonic_ns() - commit_t0),
        )
        _safe_journal_system_error(
            journal,
            session_id=add_state.thread_id,
            step="commit_reconcile",
            detail=exc.detail,
            exception_type=type(exc).__name__,
            needs_reconciliation=True,
            context={
                **base_commit_ids,
                "tx_completed": False,
                "commit_tx_finished": False,
            },
            credentials=credentials,
            clock_fn=deps.effective_clock,
        )
        add_state.closed_reason = "internal_error"
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=turn_label,
            close_reason="internal_error",
            transition_reason="commit_reconcile",
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
        return {
            "operation_id": verified.operation_id,
            "install_operation_id": verified.operation_id,
            "preflight_operation_id": preflight_operation_id,
            "install_compensated": False,
            "install_compensation_outcome": None,
            "install_residual": [],
            "install_failure_step": "commit",
            **_closed_add_update(
                add_state,
                reason="internal_error",
                final_message=INTERNAL_ERROR_USER_MESSAGE,
                final_speaker="system",
                step_name="commit_reconcile",
                needs_reconciliation=True,
            ),
        }
    except (
        StorageUnavailableError,
        DuplicateServerIPError,
        IntentMismatchError,
        ServerError,
        OSError,
    ) as exc:
        return await _reconcile_commit_failure(
            deps=deps,
            add_state=add_state,
            verified=verified,
            intent=intent,
            exc=exc,
            base_commit_ids=base_commit_ids,
            preflight_operation_id=preflight_operation_id,
            last_turn_id=state.get("last_turn_id"),
            server_repo=server_repo,
            installer=installer,
            journal=journal,
            turn_sink=turn_sink,
            credentials=credentials,
            parent_context=parent_context,
        )
    except Exception as exc:  # noqa: BLE001 — unknown commit fault -> treat as unsettled, 0 compensation
        _safe_journal_system_error(
            journal,
            session_id=add_state.thread_id,
            step="commit_reconcile",
            detail=_scrub_for_credentials(str(exc) or type(exc).__name__, credentials),
            exception_type=type(exc).__name__,
            needs_reconciliation=True,
            context={
                **base_commit_ids,
                "tx_completed": False,
                "commit_tx_finished": False,
            },
            credentials=credentials,
            clock_fn=deps.effective_clock,
        )
        add_state.closed_reason = "internal_error"
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=turn_label,
            close_reason="internal_error",
            transition_reason="commit_reconcile",
            ts=deps.effective_clock(),
            parent_context=parent_context,
        )
        return {
            "operation_id": verified.operation_id,
            "install_operation_id": verified.operation_id,
            "preflight_operation_id": preflight_operation_id,
            "install_compensated": False,
            "install_compensation_outcome": None,
            "install_residual": [],
            "install_failure_step": "commit",
            **_closed_add_update(
                add_state,
                reason="internal_error",
                final_message=INTERNAL_ERROR_USER_MESSAGE,
                final_speaker="system",
                step_name="commit_reconcile",
                needs_reconciliation=True,
            ),
        }

    # Confirmed SQLite commit of own row -> `added`!
    _safe_journal_add_step(
        journal,
        session_id=add_state.thread_id,
        step="commit",
        outcome="committed",
        details={
            **base_commit_ids,
            "manifest_version": intent.manifest_version,
        },
        operation_id=intent.operation_id,
        server_id=intent.server_id,
        clock_fn=deps.effective_clock,
        env=deps.env,
        credentials=credentials,
        parent_context=parent_context,
        duration_ns=max(0, time.monotonic_ns() - commit_t0),
    )
    add_state.closed_reason = "added"
    _record_closed_reason_write(
        turn_sink,
        session_id=add_state.thread_id,
        role="curator",
        turn_id=turn_label,
        close_reason="added",
        transition_reason="commit",
        ts=deps.effective_clock(),
        parent_context=parent_context,
    )
    return {
        "operation_id": intent.operation_id,
        "install_operation_id": intent.operation_id,
        "preflight_operation_id": preflight_operation_id,
        "install_compensated": False,
        "install_compensation_outcome": None,
        "install_residual": [],
        "install_failure_step": None,
        **_closed_add_update(
            add_state,
            reason="added",
            final_message=(
                f"Сервер «{intent.server_name}» добавлен в список. Логгеры установлены."
            ),
            final_speaker="system",
            step_name="commit",
            needs_reconciliation=False,
        ),
    }
