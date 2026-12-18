"""A10, A11 & A12. Real LangGraph `StateGraph` for server onboarding (inspection -> curator -> card -> install -> commit).

Implements:
- Admitted-form gating (requires `preflight_status == "admitted"` with `operation_id` and 3 form
  fields; physically excludes SSH keys from LangGraph state, `ModelInput`, cards, and journal).
- Inspector cycle (A10): H03 checklist (`INSPECTOR_CHECKLIST`), 12 `insp.*` handles executed via
  real `H-P2` `HandleExecutor` over `HostReader` (40 reads), `ask-user` via separated
  `prepare_wait` -> `wait_question` `interrupt()` (10 questions), fatal SSH loss ->
  `inspection_access_lost` (distinct from single-file `permission-denied`/`source-missing`/
  `command-failed`), and validated `submit(full-desc, tags, tags-full-desc)` -> immutable
  `InspectorArtifact` handoff.
- Curator cycle (A11): isolated input (`artifact` + brief `others` 3-field projection only — zero
  SSH credentials, zero inspector raw reads/dialog/thinking), `QA` (5 questions), `confirmation`
  (3 attempts separate from `shown_cards`), real `H-P2` `HostReader.recheck_install_rights`
  verification of supported manifest profiles (`host`, `web`, `docker`; excluding `unsupported:*`)
  BEFORE incrementing `shown_cards` or generating `wait_id`, separated `prepare_wait` -> pure
  `wait_card` `interrupt()`, `remark` handling including 3rd-card `after_third_card_remark` ->
  `last_card` / `deny`, code-handled `decline` -> `deny` and `Stop` -> `stopped`.
- Protected installation & commit boundary (A12): strictly separated post-wait `install_toolkit`
  and `save_server` nodes (0 model calls after `confirm`), reusing U09 primitives
  (`InstallManifestSpec`, `build_default_manifest_spec`, `validate_install_receipt`,
  `RightsRechecker` / `H04RightsRechecker`, `ReconcilableToolkitInstaller`,
  `ServerRepository.create_install_intent` / `commit_server_from_intent` / `reconcile_commit`,
  `UnsettledCommitTransactionError`, `record_system_error_safe`, RD-005 timeouts
  `install_timeout_s=120.0` / `rollback_timeout_s=60.0` strictly separate from 30 s read checks).
  Backward-compatible `handle_consent` node preserved whenever explicit `deps.consent_receiver`
  is injected.
- 100% pure JSON-native checkpoint serialization (`AddLangGraphState`) safe under
  `LANGGRAPH_STRICT_MSGPACK=true` and directly pluggable into `LangGraphSessionRunner(add_graph=...)`
  and `SessionManager`.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypedDict, cast, runtime_checkable
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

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
    HandleError,
    HandleExecutor,
    HandleImpl,
    HandleResult,
    HostReader,
    HostRuntimeContext,
    InstallPolicy,
    Observation,
    ProfileInstallPolicies,
    SystemToolkitInstaller,
    TransportFailure,
    ValidationContext,
    available,
    get_handle,
    manifest_to_install_spec,
    normalize_tags,
    validate_handle_arguments,
)
from stackhand.inference import (
    AttemptAdmission,
    JournalEnv,
    TurnObserver,
    TurnRunner,
)

if TYPE_CHECKING:
    from stackhand.app.graph_adapter import (
        InstallReceipt,
        SessionRuntimeContext,
        ToolkitInstaller,
    )
    from stackhand.app.install import (
        CommitHook,
        CompensationReceipt,
        InstallManifestSpec,
        RightsRechecker,
        RightsRecheckResult,
    )

from .context import InstructionTemplate
from .executor import (
    ActionExecutionRequest,
    DispatchEventSink,
    HandleExecutionOutput,
    HandleReplayCallContext,
    PendingWaitCall,
    ReplayHandleHandler,
    TurnMetadata,
    apply_wait_resolution,
)
from .local_agent import (
    FixtureHandleOverride,
    _build_replay_call_context,
    _normalize_context_handler_output,
)
from .observability import (
    REPLAY_SENTINEL_DB_KEY,
    ReplaySentinelCredentials,
    ReplaySequenceExhaustedError,
    RoleTurnEventSink,
    TelemetryParentContext,
    build_validation_error_meta,
    call_method_with_supported_kwargs,
    collect_ssh_attempts_compat,
    compose_turn_event_sinks,
    emit_ssh_attempts_to_sink,
    extract_parent_context_from_runtime,
    extract_telemetry_meta_dict,
    invoke_flexible_id_factory,
    is_replay_sentinel_credentials,
    make_journal_turn_event_sink,
    mark_replay_propagating_exception,
    normalize_ssh_attempt_record,
)
from .projections import (
    CardFields,
    InspectorArtifact,
    InspectorFormProjection,
    project_curator_other,
    project_curator_others,
    project_inspector_artifact,
    project_inspector_form,
)
from .prompts import load_curator_prompt, load_inspector_prompt
from .runtime import (
    DENY_CLOSE_MESSAGE,
    INSPECTION_ACCESS_LOST_MESSAGE,
    SessionBudgetRegistry,
    compose_dispatch_sinks,
    compose_turn_observers,
    execute_role_turn,
    make_journal_dispatch_sink,
    make_journal_turn_observer,
    technical_message_for_close,
)
from .state import (
    AddGraphState,
    ConsecutiveFailures,
    CuratorEvent,
    CuratorQuotas,
    ExecutedActionEvent,
    InspectorEvent,
    InspectorQuotas,
    RejectedAttemptEvent,
    WaitResolutionEvent,
    WaitState,
)
from .types import (
    CloseReason,
    CuratorBranch,
    FormNotAdmittedError,
    GraphMode,
    HandleCatalogSource,
    InvalidStateError,
    PreflightStatus,
    RoleName,
    WaitKind,
)
from .work_graph import (
    pending_wait_call_from_dict,
    pending_wait_call_to_dict,
    wait_state_from_dict,
    wait_state_to_dict,
)

DEFAULT_ADD_RECURSION_LIMIT = 1500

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

AddRoute = Literal[
    "inspector_turn",
    "handoff_to_curator",
    "curator_turn",
    "verify_manifest_rights",
    "prepare_wait",
    "wait_question",
    "wait_card",
    "handle_consent",
    "install_toolkit",
    "save_server",
    "end",
]


def _default_utc_now() -> datetime:
    return datetime.now(UTC)


def _default_id_factory(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


def _default_add_wait_id_factory(session_id: str, wait_kind: WaitKind, counter: int) -> str:
    tag = "card" if wait_kind == "card" else "q"
    return f"wait-{session_id}-{tag}-{counter}"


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


def _scrub_secret_text(text: str, *, raw_key: str | None = None) -> str:
    cleaned = str(redact_secrets(text))
    if raw_key:
        cleaned = cleaned.replace(raw_key, "[REDACTED]")
        for line in raw_key.splitlines():
            stripped = line.strip()
            if len(stripped) >= 8:
                cleaned = cleaned.replace(stripped, "[REDACTED]")
    return cleaned


# ---------------------------------------------------------------------------
# Consent Handoff Value Objects & Injectable A-05 -> A-06 Receiver Contract
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AddConsentPayload:
    """Exact confirmed card revision & onboarding artifacts handed off on engineer ``confirm``.

    Contains NO SSH private key (credentials remain strictly in backend-only transport runtime).
    """

    session_id: str
    operation_id: str
    wait_id: str
    revision: int
    card: CardFields
    artifact: InspectorArtifact
    supported_manifest_tags: tuple[str, ...]
    consent_text: str
    form: InspectorFormProjection
    command_id: str | None = None
    preflight_operation_id: str | None = None


@dataclass(frozen=True)
class ConsentHandoffResult:
    """Outcome returned by ``ConsentReceiver`` (test receiver in A-05; H13+U09 installer in A-06)."""

    close_reason: CloseReason | None = None
    final_message: str | None = None
    final_speaker: Literal["assistant", "system"] = "system"
    step_name: str | None = "consent_handoff"
    needs_reconciliation: bool = False


ConsentReceiver = Callable[
    [AddConsentPayload, "SessionRuntimeContext | None"],
    Awaitable[ConsentHandoffResult | None] | ConsentHandoffResult | None,
]

ManifestSpecFactory = Callable[[AddConsentPayload], "InstallManifestSpec"]

RecheckInstallRightsHandler = Callable[
    [
        InspectorFormProjection,
        tuple[str, ...],
        HostReader,
        ProfileInstallPolicies | Mapping[str, InstallPolicy],
    ],
    Awaitable[None] | None,
]


@dataclass(frozen=True)
class VerifiedInstallHandoff:
    """Pure JSON-safe verified-ready handoff passed from `install_toolkit` to `save_server`.

    Physically excludes SSH credentials and is emitted ONLY after strict U09
    ``validate_install_receipt`` confirms ``effective_outcome == "ready"``.
    """

    operation_id: str
    server_id: str
    manifest_version: str
    server_name: str
    ip: str
    card_revision: int
    applied: tuple[str, ...] = ()
    records_count: int = 0
    ready_verified: bool = True


# ---------------------------------------------------------------------------
# Inspection Handle Dispatcher (Real H-P2 HandleExecutor + Optional Fixture Overrides)
# ---------------------------------------------------------------------------


class InspectorHandleDispatcher:
    """Executes admitted ``insp.*`` handles via real ``H-P2`` ``HandleExecutor`` over ``HostReader``.

    Supports optional per-handle fixture overrides (validated against canonical ``H-P1`` argument
    schemas before dispatch and marked ``is_fixture=True``).
    """

    def __init__(
        self,
        *,
        handle_executor: HandleExecutor | None = None,
        fixture_handle_overrides: Mapping[str, HandleImpl | FixtureHandleOverride] | None = None,
        replay_handle_handler: ReplayHandleHandler | None = None,
    ) -> None:
        self._handle_executor = handle_executor if handle_executor is not None else HandleExecutor()
        self._overrides: dict[str, FixtureHandleOverride] = {}
        if fixture_handle_overrides is not None:
            for name, raw in fixture_handle_overrides.items():
                if isinstance(raw, FixtureHandleOverride):
                    self._overrides[name] = raw
                else:
                    self._overrides[name] = FixtureHandleOverride(
                        handler=raw,
                        fixture_ref=f"fixture://handle/{name}",
                    )
        self._replay_handle_handler = replay_handle_handler

    @property
    def handle_executor(self) -> HandleExecutor:
        return self._handle_executor

    @property
    def replay_handle_handler(self) -> ReplayHandleHandler | None:
        return self._replay_handle_handler

    async def execute(
        self,
        req: ActionExecutionRequest,
        *,
        reader: HostReader | None,
        host_context: HostRuntimeContext,
        timeout_s: float | None = None,
    ) -> HandleExecutionOutput:
        """Execute one admitted ``insp.*`` handle and return ``HandleExecutionOutput``."""
        handle = get_handle(req.name)
        allowed = available("inspector")
        if req.name not in allowed:
            raise PermissionError(f"Ручка {req.name!r} недоступна для роли 'inspector'.")

        # 0. Strict O-04 offline replay handle handler (pre-validation first; ZERO fallback to live HandleExecutor!)
        if self._replay_handle_handler is not None:
            typed_args = (
                req.parsed_model
                if isinstance(req.parsed_model, handle.arguments)
                else handle.arguments.model_validate(dict(req.arguments))
            )
            pre_ctx = ValidationContext(
                backup_paths=host_context.backup_paths,
                configured_https_sites=frozenset(host_context.https_sites.keys()),
            )
            pre_err = validate_handle_arguments(req.name, typed_args, pre_ctx)
            if pre_err is not None:
                err_meta = build_validation_error_meta(req.name, typed_args, pre_err)
                annotated_err = pre_err.with_telemetry_meta(err_meta)
                return HandleExecutionOutput(
                    result=annotated_err,
                    is_fixture=False,
                    fixture_ref=None,
                    telemetry_meta=err_meta.to_safe_dict(),
                    ssh_attempts=(),
                )
            replay_ctx = _build_replay_call_context(req, handle_name=req.name)
            try:
                maybe_replay = self._replay_handle_handler(replay_ctx)
                raw_replay_out = (
                    await maybe_replay if inspect.isawaitable(maybe_replay) else maybe_replay
                )
                return _normalize_context_handler_output(
                    raw_replay_out,
                    handle_name=req.name,
                    default_fixture_ref=f"replay://handle/{req.name}",
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                mark_replay_propagating_exception(exc)
                raise

        override = self._overrides.get(req.name)
        if override is not None:
            typed_args = handle.arguments.model_validate(dict(req.arguments))
            pre_ctx = ValidationContext(
                backup_paths=host_context.backup_paths,
                configured_https_sites=frozenset(host_context.https_sites.keys()),
            )
            pre_err = validate_handle_arguments(req.name, typed_args, pre_ctx)
            if pre_err is not None:
                # 03.5 parity with LocalHandleDispatcher: early invalid-param -> 0 override calls,
                # is_fixture=False, fixture_ref=None.
                err_meta = build_validation_error_meta(req.name, typed_args, pre_err)
                annotated_err = pre_err.with_telemetry_meta(err_meta)
                return HandleExecutionOutput(
                    result=annotated_err,
                    is_fixture=False,
                    fixture_ref=None,
                    telemetry_meta=err_meta.to_safe_dict(),
                    ssh_attempts=(),
                )
            eff_timeout = float(handle.timeout_s if timeout_s is None else timeout_s)
            if override.context_handler is not None:
                ctx_handler = override.context_handler
                override_ctx = _build_replay_call_context(req, handle_name=req.name)
                timeout_cm = asyncio.timeout(eff_timeout)
                with collect_ssh_attempts_compat() as ssh_attempts:
                    try:
                        async with timeout_cm:
                            maybe_ctx_out = ctx_handler(override_ctx)
                            raw_ctx_out: Any = (
                                await maybe_ctx_out
                                if inspect.isawaitable(maybe_ctx_out)
                                else maybe_ctx_out
                            )
                    except TransportFailure as exc:
                        raw_ctx_out = exc.error
                    except TimeoutError:
                        if timeout_cm.expired():
                            from stackhand.handles import infra_error

                            raw_ctx_out = infra_error(
                                subcode="timeout",
                                comment=f"Время выполнения ручки {req.name} истекло ({eff_timeout:g} с).",
                                example="Операция чтения не завершилась за отведённый таймаут.",
                            )
                        else:
                            raise
                if isinstance(raw_ctx_out, Observation) and host_context.count_tokens is not None:
                    raw_ctx_out = raw_ctx_out.bounded(
                        host_context.count_tokens, limit=host_context.token_limit
                    )
                return _normalize_context_handler_output(
                    raw_ctx_out,
                    handle_name=req.name,
                    default_fixture_ref=override.fixture_ref,
                    ssh_attempts=ssh_attempts,
                )
            assert override.handler is not None
            timeout_cm = asyncio.timeout(eff_timeout)
            with collect_ssh_attempts_compat() as ssh_attempts:
                try:
                    async with timeout_cm:
                        res: HandleResult = await override.handler(
                            typed_args,
                            cast(HostReader, reader),
                            host_context,
                            eff_timeout,
                        )
                except TransportFailure as exc:
                    res = exc.error
                except TimeoutError:
                    if timeout_cm.expired():
                        from stackhand.handles import infra_error

                        res = infra_error(
                            subcode="timeout",
                            comment=f"Время выполнения ручки {req.name} истекло ({eff_timeout:g} с).",
                            example="Операция чтения не завершилась за отведённый таймаут.",
                        )
                    else:
                        raise
            if isinstance(res, Observation) and host_context.count_tokens is not None:
                res = res.bounded(host_context.count_tokens, limit=host_context.token_limit)
            return HandleExecutionOutput(
                result=res,
                is_fixture=True,
                fixture_ref=override.fixture_ref,
                telemetry_meta=extract_telemetry_meta_dict(res),
                ssh_attempts=tuple(ssh_attempts),
            )

        if reader is None:
            raise InvalidStateError(
                f"Real HandleExecutor requires a HostReader to execute {req.name!r}"
            )

        exec_with_tel = getattr(self._handle_executor, "execute_with_telemetry", None)
        if callable(exec_with_tel):
            outcome = await exec_with_tel(
                req.name,
                dict(req.arguments),
                reader,
                host_context,
                role="inspector",
                tags=(),
                timeout_s=timeout_s,
            )
            return HandleExecutionOutput(
                result=outcome.result,
                is_fixture=False,
                fixture_ref=None,
                telemetry_meta=outcome.meta.to_safe_dict(),
                ssh_attempts=tuple(
                    normalize_ssh_attempt_record(item) for item in outcome.ssh_attempts
                ),
            )

        with collect_ssh_attempts_compat() as ssh_attempts:
            res = await self._handle_executor.execute(
                req.name,
                dict(req.arguments),
                reader,
                host_context,
                role="inspector",
                tags=(),
                timeout_s=timeout_s,
            )
        return HandleExecutionOutput(
            result=res,
            is_fixture=False,
            fixture_ref=None,
            telemetry_meta=extract_telemetry_meta_dict(res),
            ssh_attempts=tuple(ssh_attempts),
        )


# ---------------------------------------------------------------------------
# Pure JSON-Native Checkpoint Serialization Helpers (Strict Msgpack Safe)
# ---------------------------------------------------------------------------


def inspector_artifact_to_dict(artifact: InspectorArtifact | None) -> dict[str, Any] | None:
    if artifact is None:
        return None
    data = artifact.to_wire_dict()
    data["artifact_version"] = artifact.artifact_version
    if artifact.submit_call_id is not None:
        data["submit_call_id"] = artifact.submit_call_id
    return data


def inspector_artifact_from_dict(data: Mapping[str, Any] | None) -> InspectorArtifact | None:
    if data is None:
        return None
    return project_inspector_artifact(data)


def card_fields_to_dict(card: CardFields | None) -> dict[str, Any] | None:
    if card is None:
        return None
    return card.to_wire_dict()


def card_fields_from_dict(data: Mapping[str, Any] | None) -> CardFields | None:
    if data is None:
        return None
    return CardFields(
        server_name=str(data["server-name"]),
        short_desc=str(data["short-desc"]),
        tags=tuple(str(t) for t in data["tags"]),
        tags_short_desc={str(k): str(v) for k, v in data["tags-short-desc"].items()},
    )


def consent_payload_to_dict(payload: AddConsentPayload | None) -> dict[str, Any] | None:
    if payload is None:
        return None
    return {
        "session_id": payload.session_id,
        "operation_id": payload.operation_id,
        "preflight_operation_id": payload.preflight_operation_id,
        "command_id": payload.command_id,
        "wait_id": payload.wait_id,
        "revision": payload.revision,
        "card": payload.card.to_wire_dict(),
        "artifact": payload.artifact.to_wire_dict(),
        "supported_manifest_tags": list(payload.supported_manifest_tags),
        "consent_text": payload.consent_text,
        "form": payload.form.to_wire_dict(),
    }


def consent_payload_from_dict(data: Mapping[str, Any] | None) -> AddConsentPayload | None:
    if data is None:
        return None
    card = card_fields_from_dict(data["card"])
    artifact = inspector_artifact_from_dict(data["artifact"])
    assert card is not None and artifact is not None
    raw_pf = data.get("preflight_operation_id")
    return AddConsentPayload(
        session_id=str(data["session_id"]),
        operation_id=str(data["operation_id"]),
        preflight_operation_id=str(raw_pf).strip() if isinstance(raw_pf, str) and raw_pf.strip() else None,
        command_id=str(data["command_id"]) if isinstance(data.get("command_id"), str) else None,
        wait_id=str(data["wait_id"]),
        revision=int(data["revision"]),
        card=card,
        artifact=artifact,
        supported_manifest_tags=tuple(str(t) for t in data["supported_manifest_tags"]),
        consent_text=str(data["consent_text"]),
        form=project_inspector_form(data["form"]),
    )


def verified_install_to_dict(handoff: VerifiedInstallHandoff | None) -> dict[str, Any] | None:
    if handoff is None:
        return None
    return {
        "operation_id": handoff.operation_id,
        "server_id": handoff.server_id,
        "manifest_version": handoff.manifest_version,
        "server_name": handoff.server_name,
        "ip": handoff.ip,
        "card_revision": handoff.card_revision,
        "applied": list(handoff.applied),
        "records_count": handoff.records_count,
        "ready_verified": handoff.ready_verified,
    }


def verified_install_from_dict(data: Mapping[str, Any] | None) -> VerifiedInstallHandoff | None:
    if data is None:
        return None
    raw_applied = data.get("applied", ())
    applied = tuple(str(step) for step in raw_applied) if isinstance(raw_applied, Sequence) and not isinstance(raw_applied, (str, bytes)) else ()
    raw_ready = data.get("ready_verified")
    return VerifiedInstallHandoff(
        operation_id=str(data["operation_id"]),
        server_id=str(data["server_id"]),
        manifest_version=str(data["manifest_version"]),
        server_name=str(data["server_name"]),
        ip=str(data["ip"]),
        card_revision=int(data["card_revision"]),
        applied=applied,
        records_count=int(data.get("records_count", 0)),
        ready_verified=raw_ready is True,
    )


def _add_event_to_dict(event: InspectorEvent | CuratorEvent) -> dict[str, Any]:
    if isinstance(event, ExecutedActionEvent):
        return {
            "kind": "executed_action",
            "call_id": event.call_id,
            "name": event.name,
            "arguments": deepcopy(dict(event.arguments)),
            "result_content": event.result_content,
            "thinking": event.thinking,
            "raw_ollama_tool_calls": (
                [deepcopy(item) for item in event.raw_ollama_tool_calls]
                if event.raw_ollama_tool_calls is not None
                else None
            ),
            "local_tool_call_ids": (
                dict(event.local_tool_call_ids)
                if event.local_tool_call_ids is not None
                else None
            ),
        }
    if isinstance(event, WaitResolutionEvent):
        return {
            "kind": "wait_resolution",
            "call_id": event.call_id,
            "action_name": event.action_name,
            "action_arguments": deepcopy(dict(event.action_arguments)),
            "input_kind": event.input_kind,
            "text": event.text,
            "received_at": event.received_at,
            "thinking": event.thinking,
            "raw_ollama_tool_calls": (
                [deepcopy(item) for item in event.raw_ollama_tool_calls]
                if event.raw_ollama_tool_calls is not None
                else None
            ),
            "local_tool_call_ids": (
                dict(event.local_tool_call_ids)
                if event.local_tool_call_ids is not None
                else None
            ),
        }
    if isinstance(event, RejectedAttemptEvent):
        return {
            "kind": "rejected_attempt",
            "count": event.count,
            "name": event.name,
            "arguments": (
                deepcopy(dict(event.arguments)) if event.arguments is not None else None
            ),
            "thinking": event.thinking,
        }
    raise InvalidStateError(f"Unsupported add-graph event type: {type(event).__name__}")


def _inspector_event_from_dict(data: Mapping[str, Any]) -> InspectorEvent:
    kind = data.get("kind")
    if kind == "executed_action":
        raw_calls = data.get("raw_ollama_tool_calls")
        local_ids = data.get("local_tool_call_ids")
        return ExecutedActionEvent(
            call_id=str(data["call_id"]),
            name=str(data["name"]),
            arguments=deepcopy(dict(data["arguments"])),
            result_content=str(data["result_content"]),
            thinking=data.get("thinking"),
            raw_ollama_tool_calls=(
                tuple(deepcopy(item) for item in raw_calls) if raw_calls is not None else None
            ),
            local_tool_call_ids=dict(local_ids) if local_ids is not None else None,
        )
    if kind == "wait_resolution":
        raw_calls = data.get("raw_ollama_tool_calls")
        local_ids = data.get("local_tool_call_ids")
        return WaitResolutionEvent(
            call_id=str(data["call_id"]),
            action_name=cast(Literal["ask-user", "QA", "confirmation"], data["action_name"]),
            action_arguments=deepcopy(dict(data["action_arguments"])),
            input_kind=cast(Literal["reply", "remark"], data["input_kind"]),
            text=str(data["text"]),
            received_at=str(data["received_at"]),
            thinking=data.get("thinking"),
            raw_ollama_tool_calls=(
                tuple(deepcopy(item) for item in raw_calls) if raw_calls is not None else None
            ),
            local_tool_call_ids=dict(local_ids) if local_ids is not None else None,
        )
    if kind == "rejected_attempt":
        args = data.get("arguments")
        return RejectedAttemptEvent(
            count=int(data["count"]),
            name=data.get("name"),
            arguments=deepcopy(dict(args)) if isinstance(args, Mapping) else None,
            thinking=data.get("thinking"),
        )
    raise InvalidStateError(f"Unsupported serialized inspector event kind: {kind!r}")


def _curator_event_from_dict(data: Mapping[str, Any]) -> CuratorEvent:
    kind = data.get("kind")
    if kind == "wait_resolution":
        raw_calls = data.get("raw_ollama_tool_calls")
        local_ids = data.get("local_tool_call_ids")
        return WaitResolutionEvent(
            call_id=str(data["call_id"]),
            action_name=cast(Literal["ask-user", "QA", "confirmation"], data["action_name"]),
            action_arguments=deepcopy(dict(data["action_arguments"])),
            input_kind=cast(Literal["reply", "remark"], data["input_kind"]),
            text=str(data["text"]),
            received_at=str(data["received_at"]),
            thinking=data.get("thinking"),
            raw_ollama_tool_calls=(
                tuple(deepcopy(item) for item in raw_calls) if raw_calls is not None else None
            ),
            local_tool_call_ids=dict(local_ids) if local_ids is not None else None,
        )
    if kind == "rejected_attempt":
        args = data.get("arguments")
        return RejectedAttemptEvent(
            count=int(data["count"]),
            name=data.get("name"),
            arguments=deepcopy(dict(args)) if isinstance(args, Mapping) else None,
            thinking=data.get("thinking"),
        )
    raise InvalidStateError(f"Unsupported serialized curator event kind: {kind!r}")


def add_state_to_dict(state: AddGraphState) -> dict[str, Any]:
    """Serialize ``AddGraphState`` into a pure JSON-native dict safe for LangGraph checkpointers."""
    return {
        "thread_id": state.thread_id,
        "preflight_status": state.preflight_status,
        "admitted_form": state.admitted_form.to_wire_dict() if state.admitted_form is not None else None,
        "preflight_rejection_reason": state.preflight_rejection_reason,
        "checklist": state.checklist,
        "active_role": state.active_role,
        "inspector_history": [_add_event_to_dict(ev) for ev in state.inspector_history],
        "inspector_quotas": {
            "read_remaining": state.inspector_quotas.read_remaining,
            "ask_user_remaining": state.inspector_quotas.ask_user_remaining,
        },
        "inspector_active_diagnostic": state.inspector_active_diagnostic,
        "artifact": inspector_artifact_to_dict(state.artifact),
        "others": [other.to_wire_dict() for other in state.others],
        "curator_history": [_add_event_to_dict(ev) for ev in state.curator_history],
        "curator_quotas": {
            "qa_remaining": state.curator_quotas.qa_remaining,
            "confirmation_remaining": state.curator_quotas.confirmation_remaining,
            "shown_cards": state.curator_quotas.shown_cards,
        },
        "curator_branch": state.curator_branch,
        "curator_fields": deepcopy(state.curator_fields) if state.curator_fields is not None else None,
        "current_card": card_fields_to_dict(state.current_card),
        "curator_active_diagnostic": state.curator_active_diagnostic,
        "consecutive_failures": {
            "consecutive_invalid": state.consecutive_failures.consecutive_invalid,
            "consecutive_quota_refusal": state.consecutive_failures.consecutive_quota_refusal,
        },
        "session_model_calls": state.session_model_calls,
        "wait": wait_state_to_dict(state.wait),
        "closed_reason": state.closed_reason,
        "model_call_limit": state.model_call_limit,
    }


def add_state_from_dict(data: Mapping[str, Any]) -> AddGraphState:
    """Reconstruct ``AddGraphState`` losslessly from a pure JSON-native dict."""
    iq = data["inspector_quotas"]
    cq = data["curator_quotas"]
    cf = data["consecutive_failures"]
    raw_form = data.get("admitted_form")
    raw_artifact = data.get("artifact")
    raw_card = data.get("current_card")
    raw_fields = data.get("curator_fields")
    return AddGraphState(
        thread_id=str(data["thread_id"]),
        preflight_status=cast(PreflightStatus, data["preflight_status"]),
        admitted_form=project_inspector_form(raw_form) if isinstance(raw_form, Mapping) else None,
        preflight_rejection_reason=data.get("preflight_rejection_reason"),
        checklist=str(data.get("checklist", "")),
        active_role=cast(Literal["inspector", "curator"], data["active_role"]),
        inspector_history=[
            _inspector_event_from_dict(ev) for ev in data.get("inspector_history", ())
        ],
        inspector_quotas=InspectorQuotas(
            read_remaining=int(iq["read_remaining"]),
            ask_user_remaining=int(iq["ask_user_remaining"]),
        ),
        inspector_active_diagnostic=data.get("inspector_active_diagnostic"),
        artifact=inspector_artifact_from_dict(raw_artifact)
        if isinstance(raw_artifact, Mapping)
        else None,
        others=tuple(project_curator_other(item) for item in data.get("others", ())),
        curator_history=[
            _curator_event_from_dict(ev) for ev in data.get("curator_history", ())
        ],
        curator_quotas=CuratorQuotas(
            qa_remaining=int(cq["qa_remaining"]),
            confirmation_remaining=int(cq["confirmation_remaining"]),
            shown_cards=int(cq["shown_cards"]),
        ),
        curator_branch=cast(CuratorBranch, data.get("curator_branch", "initial")),
        curator_fields=deepcopy(dict(raw_fields)) if isinstance(raw_fields, Mapping) else None,
        current_card=card_fields_from_dict(raw_card) if isinstance(raw_card, Mapping) else None,
        curator_active_diagnostic=data.get("curator_active_diagnostic"),
        consecutive_failures=ConsecutiveFailures(
            consecutive_invalid=int(cf["consecutive_invalid"]),
            consecutive_quota_refusal=int(cf["consecutive_quota_refusal"]),
        ),
        session_model_calls=int(data.get("session_model_calls", 0)),
        wait=wait_state_from_dict(data.get("wait")),
        closed_reason=cast(CloseReason | None, data.get("closed_reason")),
        model_call_limit=int(data.get("model_call_limit", 400)),
    )


# ---------------------------------------------------------------------------
# Add Graph Dependencies & LangGraph State Definition
# ---------------------------------------------------------------------------


@dataclass
class AddGraphDeps:
    """Injected runtime dependencies for ``build_add_graph`` (never checkpointed)."""

    turn_runner: TurnRunner
    inspector_instruction: InstructionTemplate | None = None
    curator_instruction: InstructionTemplate | None = None
    checklist_text: str | None = None
    budget_registry: SessionBudgetRegistry = field(default_factory=SessionBudgetRegistry)
    admission_factory: Callable[[str, GraphMode, int], AttemptAdmission] | None = None
    server_repo: ServerRepository | None = None
    others_loader: Callable[[], Sequence[Any]] | None = None
    journal: JournalStore | None = None
    observer: TurnObserver | None = None
    event_sink: DispatchEventSink | None = None
    turn_sink: RoleTurnEventSink | None = None
    parent_context: TelemetryParentContext | None = None
    handle_catalog: HandleCatalogSource = available
    handle_executor: HandleExecutor | None = None
    fixture_handle_overrides: Mapping[str, HandleImpl | FixtureHandleOverride] | None = None
    replay_handle_handler: ReplayHandleHandler | None = None
    install_policies: ProfileInstallPolicies | Mapping[str, InstallPolicy] = (
        DEFAULT_ADD_INSTALL_POLICIES
    )
    recheck_install_rights_handler: RecheckInstallRightsHandler | None = None
    consent_receiver: ConsentReceiver | None = None
    installer: ToolkitInstaller | None = None
    rights_rechecker: RightsRechecker | None = None
    manifest_version: str = DEFAULT_ADD_MANIFEST_VERSION
    manifest_spec: InstallManifestSpec | None = None
    manifest_spec_factory: ManifestSpecFactory | None = None
    commit_hook: CommitHook | None = None
    install_timeout_s: float = DEFAULT_ADD_INSTALL_TIMEOUT_S
    rollback_timeout_s: float = DEFAULT_ADD_ROLLBACK_TIMEOUT_S
    fixed_server_id: str | None = None
    inspected_on_factory: Callable[[], date] | None = None
    transport_credentials: TransportCredentials | ReplaySentinelCredentials | None = None
    known_hosts: str | None = None
    ssh_port: int = 22
    ssh_retry_delay_s: float = 5.0
    ssh_check_timeout_s: float = 30.0
    host_reader_factory: Callable[[InspectorFormProjection, TransportCredentials | None], HostReader] | None = None
    connection_factory: Callable[[InspectorFormProjection, TransportCredentials], Connection] | None = None
    host_runtime_context_factory: Callable[[InspectorFormProjection], HostRuntimeContext] | None = None
    env: JournalEnv = "client"
    is_fixture: bool = False
    fixture_ref: str | None = None
    utc_now: Callable[[], datetime] = _default_utc_now
    clock_fn: Callable[[], datetime] | None = None
    id_factory: Callable[[str], str] = _default_id_factory
    turn_id_factory: Callable[..., str] | None = None
    model_call_id_factory: Callable[[], str] | None = None
    call_id_factory: Callable[[], str] | None = None
    wait_id_factory: Callable[..., str] = _default_add_wait_id_factory
    operation_id: str | None = None
    preflight_operation_id: str | None = None
    operation_id_factory: Callable[[], str] | None = None
    server_id_factory: Callable[[], str] | None = None
    emit_statuses: bool = True
    on_prepare_wait: Callable[[WaitState], None] | None = None
    on_node_entered: Callable[[str, Mapping[str, Any]], None] | None = None

    def __post_init__(self) -> None:
        if self.inspector_instruction is None:
            self.inspector_instruction = load_inspector_prompt()
        elif self.inspector_instruction.role != "inspector":
            raise InvalidStateError(
                f"AddGraphDeps.inspector_instruction must target 'inspector', "
                f"got {self.inspector_instruction.role!r}"
            )
        if self.curator_instruction is None:
            self.curator_instruction = load_curator_prompt()
        elif self.curator_instruction.role != "curator":
            raise InvalidStateError(
                f"AddGraphDeps.curator_instruction must target 'curator', "
                f"got {self.curator_instruction.role!r}"
            )
        if (
            isinstance(self.install_timeout_s, bool)
            or not isinstance(self.install_timeout_s, (int, float))
            or self.install_timeout_s <= 0
        ):
            raise ValueError("AddGraphDeps.install_timeout_s must be a positive number.")
        if (
            isinstance(self.rollback_timeout_s, bool)
            or not isinstance(self.rollback_timeout_s, (int, float))
            or self.rollback_timeout_s <= 0
        ):
            raise ValueError("AddGraphDeps.rollback_timeout_s must be a positive number.")
        if not isinstance(self.manifest_version, str) or not self.manifest_version.strip():
            raise ValueError("AddGraphDeps.manifest_version must be a non-empty string.")
        self.install_timeout_s = float(self.install_timeout_s)
        self.rollback_timeout_s = float(self.rollback_timeout_s)

    @property
    def resolved_inspector_instruction(self) -> InstructionTemplate:
        assert self.inspector_instruction is not None
        return self.inspector_instruction

    @property
    def resolved_curator_instruction(self) -> InstructionTemplate:
        assert self.curator_instruction is not None
        return self.curator_instruction

    @property
    def resolved_checklist_text(self) -> str:
        return (
            self.checklist_text
            if self.checklist_text is not None
            else format_inspector_checklist()
        )

    @property
    def effective_clock(self) -> Callable[[], datetime]:
        return self.clock_fn if self.clock_fn is not None else self.utc_now

    def next_turn_id(self, role: str, turn_no: int) -> str:
        if self.turn_id_factory is not None:
            return invoke_flexible_id_factory(self.turn_id_factory, role, turn_no)
        return f"turn-{turn_no}"

    def next_model_call_id(self) -> str:
        if self.model_call_id_factory is not None:
            return self.model_call_id_factory()
        return self.id_factory("mc")

    def next_wait_id(self, session_id: str, wait_kind: WaitKind, counter: int) -> str:
        return invoke_flexible_id_factory(self.wait_id_factory, session_id, wait_kind, counter)

    def next_operation_id(self) -> str | None:
        if self.operation_id_factory is not None:
            return self.operation_id_factory()
        return None

    def next_server_id(self) -> str | None:
        if self.fixed_server_id is not None:
            return self.fixed_server_id
        if self.server_id_factory is not None:
            return self.server_id_factory()
        return None

    def resolve_admission(
        self,
        session_id: str,
        *,
        initial_used: int = 0,
    ) -> AttemptAdmission:
        if self.admission_factory is not None:
            return self.admission_factory(session_id, "add", initial_used)
        return self.budget_registry.get_or_create(session_id, "add", initial_used=initial_used)


class AddLangGraphState(TypedDict, total=False):
    """Pure JSON-native LangGraph state compatible with ``LangGraphSessionRunner`` & ``InMemorySaver``."""

    # Adapter-compatible entry fields (matching `make_default_add_initial_state`)
    session_id: str
    operation_id: str | None
    preflight_operation_id: str | None
    form_ip: str
    form_user: str
    form_description: str
    asked_question: bool
    card_revision: int
    preflight_status: PreflightStatus
    admitted_form: dict[str, Any]
    checklist: str
    others: list[dict[str, Any]]
    initial_model_calls: int

    # Canonical domain state (serialized pure JSON dicts)
    add_state: dict[str, Any]
    turn_counter: int
    wait_counter: int
    prepare_wait_count: int
    next_route: AddRoute
    pending_wait_call: dict[str, Any] | None
    pending_wait_kind: WaitKind | None
    prepared_wait: dict[str, Any] | None
    confirmed_wait_id: str | None
    confirmed_command_id: str | None
    confirmed_consent_text: str | None
    consent_handoff: dict[str, Any] | None

    # Protected A12 install & commit state (100% pure JSON-native, zero SSH keys)
    verified_install: dict[str, Any] | None
    install_operation_id: str | None
    install_server_id: str | None
    install_manifest_version: str | None
    install_compensated: bool
    install_compensation_outcome: str | None
    install_residual: list[str]
    install_failure_step: str | None

    # Last turn observability summary
    last_turn_id: str | None
    last_model_call_id: str | None
    last_decision_kind: str | None
    last_format_valid: bool | None
    last_executed: bool | None

    # Terminal completion fields (matching `stackhand.app.graph_adapter._parse_graph_output`)
    close_reason: CloseReason | None
    final_message: str | None
    final_speaker: Literal["assistant", "system"]
    assistant_reply_before_close: str | None
    step_name: str | None
    needs_reconciliation: bool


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


def create_initial_add_state(
    *,
    session_id: str,
    form_ip: str,
    form_user: str,
    form_description: str,
    operation_id: str | None = None,
    preflight_operation_id: str | None = None,
    preflight_status: PreflightStatus = "admitted",
    checklist: str | None = None,
    others: Sequence[Mapping[str, Any]] | None = None,
) -> AddLangGraphState:
    """Build pure JSON-native initial state for ``add`` LangGraph (excludes SSH keys)."""
    state: AddLangGraphState = {
        "session_id": session_id,
        "form_ip": form_ip,
        "form_user": form_user,
        "form_description": form_description,
        "preflight_status": preflight_status,
        "asked_question": False,
        "card_revision": 0,
    }
    if operation_id is not None:
        state["operation_id"] = operation_id
    if preflight_operation_id is not None:
        state["preflight_operation_id"] = preflight_operation_id
    if checklist is not None:
        state["checklist"] = checklist
    if others is not None:
        state["others"] = [dict(item) for item in others]
    return state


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
    raise InvalidStateError("Add graph requires a non-empty 'session_id' or configurable 'thread_id'")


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
        raise InvalidStateError(f"SSH private key material is forbidden in AddLangGraphState: {exc}") from None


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
        call_method_with_supported_kwargs(
            journal,
            "record_add_step",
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
            f"Transport credentials IP {getattr(creds, 'ip', None)!r} disagrees with admitted form IP {form.conn_ip!r}"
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
    final_speaker: Literal["assistant", "system"] = "system",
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


# ---------------------------------------------------------------------------
# Real LangGraph StateGraph Builder (A10 + A11)
# ---------------------------------------------------------------------------


def build_add_graph(deps: AddGraphDeps) -> StateGraph[Any, Any, Any, Any]:
    """Build the canonical A10/A11 server-onboarding LangGraph ``StateGraph``.

    Returns an uncompiled ``StateGraph`` ready to plug directly into
    ``LangGraphSessionRunner(add_graph=build_add_graph(deps))`` or ``compile_add_graph(deps)``.
    """
    handle_dispatcher = InspectorHandleDispatcher(
        handle_executor=deps.handle_executor,
        fixture_handle_overrides=deps.fixture_handle_overrides,
        replay_handle_handler=deps.replay_handle_handler,
    )

    async def init_session(
        state: AddLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        _assert_no_secret_keys_in_state(state)
        session_id = _extract_thread_id(state, config)
        runtime = _extract_runtime(config)
        journal = _resolve_journal(deps, runtime)

        raw_add_state = state.get("add_state")
        if isinstance(raw_add_state, Mapping):
            add_state = add_state_from_dict(raw_add_state)
            if add_state.preflight_status != "admitted" or add_state.admitted_form is None:
                raise FormNotAdmittedError(
                    f"Cannot start add graph with preflight_status={add_state.preflight_status!r}"
                )
            preflight_operation_id = _resolve_preflight_operation_id(state, deps, runtime)
            op_id_raw = _resolve_install_operation_id(
                state,
                deps,
                runtime,
                preflight_operation_id=preflight_operation_id,
            )
            if op_id_raw is None:
                raise FormNotAdmittedError("Add graph requires a non-empty operation_id")
            operation_id = op_id_raw
            form = add_state.admitted_form
        else:
            form, operation_id, preflight_operation_id = _resolve_admitted_form_and_op(
                state,
                deps,
                runtime,
            )
            checklist_raw = state.get("checklist")
            checklist = (
                checklist_raw
                if isinstance(checklist_raw, str) and checklist_raw.strip()
                else deps.resolved_checklist_text
            )
            initial_others: Sequence[Any] = state.get("others") or ()
            add_state = AddGraphState.from_admitted_form(
                thread_id=session_id,
                form=form,
                checklist=checklist,
                others=initial_others,
            )

        pinned_install_op = (
            operation_id
            if preflight_operation_id is not None
            else _non_empty_str(state.get("install_operation_id"))
        )

        seed_calls = state.get("initial_model_calls")
        if type(seed_calls) is int and seed_calls > 0 and add_state.session_model_calls == 0:
            add_state.session_model_calls = seed_calls

        # Ensure shared 400-call per-session budget exists across inspector + curator.
        if deps.admission_factory is None:
            budget = deps.budget_registry.get_or_create(
                session_id,
                "add",
                initial_used=add_state.session_model_calls,
            )
            add_state.session_model_calls = budget.used

        if add_state.closed_reason is not None:
            return {
                "session_id": session_id,
                "operation_id": operation_id,
                "preflight_operation_id": preflight_operation_id,
                "install_operation_id": pinned_install_op,
                "form_ip": form.conn_ip,
                "form_user": form.conn_user,
                "form_description": form.description,
                "turn_counter": int(state.get("turn_counter", 0)),
                "wait_counter": int(state.get("wait_counter", 0)),
                "prepare_wait_count": int(state.get("prepare_wait_count", 0)),
                **_closed_add_update(
                    add_state,
                    reason=add_state.closed_reason,
                    step_name="closed_guard",
                ),
            }

        credentials = _resolve_transport_credentials(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)
        _safe_journal_add_step(
            journal,
            session_id=session_id,
            operation_id=operation_id,
            step="inspection",
            outcome="started",
            details={
                "ip": form.conn_ip,
                "user": form.conn_user,
                "preflight_operation_id": preflight_operation_id,
                "operation_id": operation_id,
            },
            role="inspector",
            clock_fn=deps.effective_clock,
            env=deps.env,
            credentials=credentials,
            needs_reconciliation_on_failure=False,
            parent_context=parent_context,
        )

        initial_route: AddRoute = (
            "curator_turn" if add_state.active_role == "curator" else "inspector_turn"
        )
        return {
            "session_id": session_id,
            "operation_id": operation_id,
            "preflight_operation_id": preflight_operation_id,
            "form_ip": form.conn_ip,
            "form_user": form.conn_user,
            "form_description": form.description,
            "asked_question": bool(state.get("asked_question", False)),
            "card_revision": add_state.curator_quotas.shown_cards,
            "add_state": add_state_to_dict(add_state),
            "turn_counter": int(state.get("turn_counter", 0)),
            "wait_counter": int(state.get("wait_counter", 0)),
            "prepare_wait_count": int(state.get("prepare_wait_count", 0)),
            "next_route": initial_route,
            "pending_wait_call": None,
            "pending_wait_kind": None,
            "prepared_wait": None,
            "confirmed_wait_id": None,
            "confirmed_command_id": None,
            "confirmed_consent_text": None,
            "consent_handoff": None,
            "verified_install": None,
            "install_operation_id": pinned_install_op,
            "install_server_id": None,
            "install_manifest_version": None,
            "install_compensated": False,
            "install_compensation_outcome": None,
            "install_residual": [],
            "install_failure_step": None,
            "close_reason": None,
            "final_message": None,
            "final_speaker": "system",
            "assistant_reply_before_close": None,
            "step_name": None,
            "needs_reconciliation": False,
        }

    async def inspector_turn(
        state: AddLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        add_state = add_state_from_dict(state["add_state"])
        if add_state.closed_reason is not None:
            return _closed_add_update(
                add_state, reason=add_state.closed_reason, step_name="closed_guard"
            )
        if add_state.admitted_form is None:
            raise FormNotAdmittedError("inspector_turn requires admitted_form")
        if add_state.active_role != "inspector":
            raise InvalidStateError(
                f"inspector_turn entered while active_role={add_state.active_role!r}"
            )

        turn_no = int(state.get("turn_counter", 0)) + 1
        turn_id = deps.next_turn_id("inspector", turn_no)
        model_call_id = deps.next_model_call_id()
        runtime = _extract_runtime(config)
        journal = _resolve_journal(deps, runtime)
        preflight_operation_id = _resolve_preflight_operation_id(state, deps, runtime)
        operation_id = _resolve_install_operation_id(
            state,
            deps,
            runtime,
            preflight_operation_id=preflight_operation_id,
        )

        if deps.emit_statuses and runtime is not None:
            await runtime.emit_status(
                "Осматриваю сервер…",
                can_stop=True,
                code="inspecting",
                turn_id=turn_id,
            )

        observer, event_sink, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)
        admission = deps.resolve_admission(
            add_state.thread_id,
            initial_used=add_state.session_model_calls,
        )

        admitted_form = add_state.admitted_form

        async def _execute_insp_handle(req: ActionExecutionRequest) -> HandleExecutionOutput:
            if deps.replay_handle_handler is not None and deps.host_reader_factory is None:
                host_ctx = (
                    deps.host_runtime_context_factory(admitted_form)
                    if deps.host_runtime_context_factory is not None
                    else HostRuntimeContext(install_policies=deps.install_policies)
                )
                return await handle_dispatcher.execute(
                    req,
                    reader=None,
                    host_context=host_ctx,
                )
            reader, host_ctx, _ = _resolve_host_reader_and_context(deps, runtime, admitted_form)
            return await handle_dispatcher.execute(
                req,
                reader=reader,
                host_context=host_ctx,
            )

        exec_result = await execute_role_turn(
            state=add_state,
            instruction=deps.resolved_inspector_instruction,
            turn_runner=deps.turn_runner,
            admission=admission,
            session_id=add_state.thread_id,
            turn_id=turn_id,
            model_call_id=model_call_id,
            call_id_factory=deps.call_id_factory,
            handle_catalog=deps.handle_catalog,
            executor=_execute_insp_handle,
            observer=observer,
            event_sink=event_sink,
            turn_sink=turn_sink,
            parent_context=parent_context,
            node_name="inspector_turn",
            env=deps.env,
            is_fixture=deps.is_fixture,
            fixture_ref=deps.fixture_ref,
            utc_now=deps.effective_clock,
            clock_fn=deps.effective_clock,
        )

        decision = exec_result.decision
        base_update: dict[str, Any] = {
            "add_state": add_state_to_dict(add_state),
            "turn_counter": turn_no,
            "last_turn_id": turn_id,
            "last_model_call_id": model_call_id,
            "last_decision_kind": decision.kind,
            "last_format_valid": decision.format_valid,
            "last_executed": decision.executed,
            "step_name": exec_result.step_name,
        }

        if decision.kind == "retry":
            return {
                **base_update,
                "next_route": "inspector_turn",
            }

        if decision.kind == "continue":
            # Distinguish fatal SSH host access loss from non-fatal single-file read denials.
            hres = decision.handle_result
            if (
                isinstance(hres, HandleError)
                and hres.code == "infra"
                and hres.subcode in FATAL_INSPECTION_INFRA_SUBCODES
            ):
                add_state.closed_reason = "inspection_access_lost"
                credentials = _resolve_transport_credentials(deps, runtime)
                if turn_sink is not None:
                    turn_sink.on_state_write(
                        scope_kind="session",
                        scope_id=add_state.thread_id,
                        scope="add",
                        role="inspector",
                        turn_id=turn_id,
                        call_id=decision.call_id,
                        phase="applied",
                        field_name="closed_reason",
                        before_safe={"closed_reason": None},
                        after_safe={"closed_reason": "inspection_access_lost"},
                        next_node="end",
                        transition_reason="inspection_access_lost",
                        close_reason="inspection_access_lost",
                        ts=deps.effective_clock(),
                        parent_context=parent_context,
                    )
                _safe_journal_add_step(
                    journal,
                    session_id=add_state.thread_id,
                    operation_id=operation_id,
                    step="inspection",
                    outcome="access_lost",
                    details={
                        "handle": decision.action_name,
                        "subcode": hres.subcode,
                        "reason": hres.comment,
                        "operation_id": operation_id,
                        "preflight_operation_id": preflight_operation_id,
                    },
                    role="inspector",
                    turn_id=turn_id,
                    clock_fn=deps.effective_clock,
                    env=deps.env,
                    credentials=credentials,
                    needs_reconciliation_on_failure=False,
                    parent_context=parent_context,
                )
                return {
                    **base_update,
                    **_closed_add_update(
                        add_state,
                        reason="inspection_access_lost",
                        final_message=INSPECTION_ACCESS_LOST_MESSAGE,
                        final_speaker="system",
                        step_name="inspection_access_lost",
                    ),
                }
            return {
                **base_update,
                "next_route": "inspector_turn",
            }

        if decision.kind == "wait":
            if decision.wait_kind != "question" or decision.pending_wait_call is None:
                raise InvalidStateError(
                    f"Unexpected inspector wait decision: kind={decision.wait_kind!r}"
                )
            return {
                **base_update,
                "pending_wait_kind": "question",
                "pending_wait_call": pending_wait_call_to_dict(decision.pending_wait_call),
                "next_route": "prepare_wait",
            }

        if decision.kind == "handoff":
            if decision.artifact is None or add_state.artifact is None:
                raise InvalidStateError("Inspector submit handoff missing validated artifact")
            return {
                **base_update,
                "next_route": "handoff_to_curator",
            }

        if decision.kind == "close":
            reason: CloseReason = decision.close_reason or "internal_error"
            return {
                **base_update,
                **_closed_add_update(
                    add_state,
                    reason=reason,
                    step_name=exec_result.step_name or str(reason),
                ),
            }

        raise InvalidStateError(
            f"Unexpected inspector DispatchDecision.kind: {decision.kind!r}"
        )

    async def handoff_to_curator(
        state: AddLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        """Load allowlisted 3-field neighbor summaries (`others`) and finalize clean role handoff."""
        add_state = add_state_from_dict(state["add_state"])
        if add_state.closed_reason is not None:
            return _closed_add_update(
                add_state, reason=add_state.closed_reason, step_name="closed_guard"
            )
        if add_state.artifact is None:
            raise InvalidStateError("handoff_to_curator entered without accepted InspectorArtifact")

        runtime = _extract_runtime(config)
        journal = _resolve_journal(deps, runtime)
        server_repo = _resolve_server_repo(deps, runtime)
        preflight_operation_id = _resolve_preflight_operation_id(state, deps, runtime)
        operation_id = _resolve_install_operation_id(
            state,
            deps,
            runtime,
            preflight_operation_id=preflight_operation_id,
        )

        raw_others: Sequence[Any]
        if deps.others_loader is not None:
            raw_others = deps.others_loader()
        elif server_repo is not None:
            proj = server_repo.build_curator_projection(add_state.artifact.to_wire_dict())
            raw_others = proj["others"]
        else:
            raw_others = add_state.others

        # Re-apply handoff with fresh projected `others` while keeping artifact strictly immutable.
        add_state.handoff_to_curator(
            add_state.artifact,
            others=project_curator_others(raw_others),
        )

        manifest_tags = supported_manifest_tags(add_state.artifact.tags)
        credentials = _resolve_transport_credentials(deps, runtime)
        _, _, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)
        if turn_sink is not None:
            turn_sink.on_state_write(
                scope_kind="session",
                scope_id=add_state.thread_id,
                scope="add",
                role="inspector",
                turn_id=state.get("last_turn_id") or "handoff",
                call_id=add_state.artifact.submit_call_id,
                phase="applied",
                field_name="others",
                version=add_state.artifact.artifact_version,
                before_safe={"active_role": "inspector"},
                after_safe={
                    "active_role": "curator",
                    "others_count": len(add_state.others),
                    "artifact_version": add_state.artifact.artifact_version,
                },
                next_node="curator_turn",
                transition_reason="handoff_to_curator",
                ts=deps.effective_clock(),
                parent_context=parent_context,
            )
        _safe_journal_add_step(
            journal,
            session_id=add_state.thread_id,
            operation_id=operation_id,
            step="inspection",
            outcome="completed",
            details={
                "tags": list(add_state.artifact.tags),
                "supported_manifest_tags": list(manifest_tags),
                "artifact_version": add_state.artifact.artifact_version,
                "submit_call_id": add_state.artifact.submit_call_id,
                "operation_id": operation_id,
                "preflight_operation_id": preflight_operation_id,
            },
            role="inspector",
            turn_id=state.get("last_turn_id"),
            clock_fn=deps.effective_clock,
            env=deps.env,
            credentials=credentials,
            needs_reconciliation_on_failure=False,
            parent_context=parent_context,
        )

        return {
            "add_state": add_state_to_dict(add_state),
            "others": [o.to_wire_dict() for o in add_state.others],
            "next_route": "curator_turn",
            "step_name": "handoff_to_curator",
        }

    async def curator_turn(
        state: AddLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        add_state = add_state_from_dict(state["add_state"])
        if add_state.closed_reason is not None:
            return _closed_add_update(
                add_state, reason=add_state.closed_reason, step_name="closed_guard"
            )
        if add_state.active_role != "curator" or add_state.artifact is None:
            raise InvalidStateError(
                f"curator_turn requires active_role='curator' with artifact, got {add_state.active_role!r}"
            )

        turn_no = int(state.get("turn_counter", 0)) + 1
        turn_id = deps.next_turn_id("curator", turn_no)
        model_call_id = deps.next_model_call_id()
        runtime = _extract_runtime(config)
        journal = _resolve_journal(deps, runtime)
        preflight_operation_id = _resolve_preflight_operation_id(state, deps, runtime)
        operation_id = _resolve_install_operation_id(
            state,
            deps,
            runtime,
            preflight_operation_id=preflight_operation_id,
        )

        if deps.emit_statuses and runtime is not None:
            status_text = (
                "Обновляю карточку подтверждения…"
                if add_state.curator_quotas.shown_cards > 0
                else "Готовлю карточку подтверждения…"
            )
            await runtime.emit_status(
                status_text,
                can_stop=True,
                code="curating",
                turn_id=turn_id,
            )

        observer, event_sink, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)
        admission = deps.resolve_admission(
            add_state.thread_id,
            initial_used=add_state.session_model_calls,
        )

        # Preserve prior shown card & confirmation quota snapshot until `verify_manifest_rights` approves publication!
        prev_shown_cards = add_state.curator_quotas.shown_cards
        prev_confirmation_remaining = add_state.curator_quotas.confirmation_remaining
        prev_current_card = add_state.current_card
        prev_curator_fields = deepcopy(add_state.curator_fields)

        exec_result = await execute_role_turn(
            state=add_state,
            instruction=deps.resolved_curator_instruction,
            turn_runner=deps.turn_runner,
            admission=admission,
            session_id=add_state.thread_id,
            turn_id=turn_id,
            model_call_id=model_call_id,
            call_id_factory=deps.call_id_factory,
            executor=None,
            observer=observer,
            event_sink=event_sink,
            turn_sink=turn_sink,
            parent_context=parent_context,
            node_name="curator_turn",
            defer_card_confirmation_write=True,
            env=deps.env,
            is_fixture=deps.is_fixture,
            fixture_ref=deps.fixture_ref,
            utc_now=deps.effective_clock,
            clock_fn=deps.effective_clock,
        )

        decision = exec_result.decision

        if decision.kind == "wait" and decision.wait_kind == "card":
            if decision.pending_wait_call is None or decision.card is None:
                raise InvalidStateError("Curator confirmation wait decision missing card metadata")
            # Defer incrementing `shown_cards`, deducting `confirmation_remaining`, and publishing
            # `current_card` until `verify_manifest_rights` passes!
            add_state.curator_quotas.shown_cards = prev_shown_cards
            add_state.curator_quotas.confirmation_remaining = prev_confirmation_remaining
            add_state.current_card = prev_current_card
            add_state.curator_fields = prev_curator_fields
            return {
                "add_state": add_state_to_dict(add_state),
                "turn_counter": turn_no,
                "last_turn_id": turn_id,
                "last_model_call_id": model_call_id,
                "last_decision_kind": decision.kind,
                "last_format_valid": decision.format_valid,
                "last_executed": decision.executed,
                "step_name": exec_result.step_name,
                "pending_wait_kind": "card",
                "pending_wait_call": pending_wait_call_to_dict(decision.pending_wait_call),
                "next_route": "verify_manifest_rights",
            }

        base_update: dict[str, Any] = {
            "add_state": add_state_to_dict(add_state),
            "turn_counter": turn_no,
            "last_turn_id": turn_id,
            "last_model_call_id": model_call_id,
            "last_decision_kind": decision.kind,
            "last_format_valid": decision.format_valid,
            "last_executed": decision.executed,
            "step_name": exec_result.step_name,
        }

        if decision.kind == "retry":
            return {
                **base_update,
                "next_route": "curator_turn",
            }

        if decision.kind == "wait":
            if decision.wait_kind != "question" or decision.pending_wait_call is None:
                raise InvalidStateError(
                    f"Unexpected curator wait decision: kind={decision.wait_kind!r}"
                )
            return {
                **base_update,
                "pending_wait_kind": "question",
                "pending_wait_call": pending_wait_call_to_dict(decision.pending_wait_call),
                "next_route": "prepare_wait",
            }

        if decision.kind == "close":
            reason: CloseReason = decision.close_reason or "internal_error"
            credentials = _resolve_transport_credentials(deps, runtime)
            if reason == "deny":
                reason_text = decision.result_content or DENY_CLOSE_MESSAGE
                _safe_journal_add_step(
                    journal,
                    session_id=add_state.thread_id,
                    operation_id=operation_id,
                    step="curator",
                    outcome="denied",
                    details={
                        "reason": reason_text,
                        "card_revision": add_state.curator_quotas.shown_cards,
                        "operation_id": operation_id,
                        "preflight_operation_id": preflight_operation_id,
                    },
                    role="curator",
                    turn_id=turn_id,
                    clock_fn=deps.effective_clock,
                    env=deps.env,
                    credentials=credentials,
                    needs_reconciliation_on_failure=False,
                    parent_context=parent_context,
                )
                return {
                    **base_update,
                    **_closed_add_update(
                        add_state,
                        reason="deny",
                        final_message=reason_text,
                        final_speaker="assistant",
                        step_name="curator_deny",
                    ),
                }
            if reason == "last_card":
                _safe_journal_add_step(
                    journal,
                    session_id=add_state.thread_id,
                    operation_id=operation_id,
                    step="card",
                    outcome="last_card",
                    details={
                        "shown_cards": add_state.curator_quotas.shown_cards,
                        "card_revision": add_state.curator_quotas.shown_cards,
                        "operation_id": operation_id,
                        "preflight_operation_id": preflight_operation_id,
                    },
                    role="curator",
                    turn_id=turn_id,
                    clock_fn=deps.effective_clock,
                    env=deps.env,
                    credentials=credentials,
                    needs_reconciliation_on_failure=False,
                    parent_context=parent_context,
                )
                return {
                    **base_update,
                    **_closed_add_update(
                        add_state,
                        reason="last_card",
                        step_name="curate_last_card",
                    ),
                }
            return {
                **base_update,
                **_closed_add_update(
                    add_state,
                    reason=reason,
                    step_name=exec_result.step_name or str(reason),
                ),
            }

        raise InvalidStateError(f"Unexpected curator DispatchDecision.kind: {decision.kind!r}")

    async def verify_manifest_rights(
        state: AddLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        """Re-verify exact install rights for selected supported tags BEFORE card publication.

        Executes real H-P2 ``HostReader.recheck_install_rights`` before incrementing ``shown_cards``
        and before allocating any ``wait_id``.
        """
        add_state = add_state_from_dict(state["add_state"])
        if add_state.closed_reason is not None:
            return _closed_add_update(
                add_state, reason=add_state.closed_reason, step_name="closed_guard"
            )
        if add_state.admitted_form is None or add_state.artifact is None:
            raise InvalidStateError("verify_manifest_rights requires admitted_form and artifact")

        pending_call = pending_wait_call_from_dict(state.get("pending_wait_call"))
        if pending_call is None or pending_call.action_name != "confirmation":
            raise InvalidStateError("verify_manifest_rights missing pending confirmation call")

        runtime = _extract_runtime(config)
        journal = _resolve_journal(deps, runtime)
        credentials = _resolve_transport_credentials(deps, runtime)
        _, event_sink, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)
        preflight_operation_id = _resolve_preflight_operation_id(state, deps, runtime)
        operation_id = _resolve_install_operation_id(
            state,
            deps,
            runtime,
            preflight_operation_id=preflight_operation_id,
        )
        manifest_tags = supported_manifest_tags(add_state.artifact.tags)
        raw_key: str | None = _extract_raw_ssh_key(credentials)
        last_turn_id = state.get("last_turn_id") or "turn-recheck"
        proposed_revision = (
            pending_call.card_revision
            if pending_call.card_revision is not None
            else add_state.curator_quotas.shown_cards + 1
        )
        recheck_t0 = time.monotonic_ns()
        recheck_ssh_attempts: list[dict[str, Any]] = []

        try:
            with collect_ssh_attempts_compat() as collected_attempts:
                try:
                    if deps.recheck_install_rights_handler is not None:
                        reader, _, raw_key = _resolve_host_reader_and_context(
                            deps, runtime, add_state.admitted_form
                        )
                        maybe = deps.recheck_install_rights_handler(
                            add_state.admitted_form,
                            manifest_tags,
                            reader,
                            deps.install_policies,
                        )
                        if inspect.isawaitable(maybe):
                            await maybe
                    elif deps.host_reader_factory is not None:
                        reader, _, raw_key = _resolve_host_reader_and_context(
                            deps, runtime, add_state.admitted_form
                        )
                        await reader.recheck_install_rights(
                            add_state.artifact.tags,
                            deps.install_policies,
                            timeout_s=deps.ssh_check_timeout_s,
                        )
                    elif (
                        deps.rights_rechecker is not None
                        and is_replay_sentinel_credentials(credentials)
                    ):
                        recheck_res = await deps.rights_rechecker.recheck(
                            cast(Any, credentials),
                            manifest_tags,
                        )
                        if not recheck_res.ok:
                            raw_code = recheck_res.code
                            subcode_lit: Literal[
                                "unreachable",
                                "auth-rejected",
                                "permission-denied",
                                "source-missing",
                                "timeout",
                                "command-failed",
                            ] = (
                                cast(
                                    Literal[
                                        "unreachable",
                                        "auth-rejected",
                                        "permission-denied",
                                        "source-missing",
                                        "timeout",
                                        "command-failed",
                                    ],
                                    raw_code,
                                )
                                if raw_code
                                in {
                                    "unreachable",
                                    "auth-rejected",
                                    "permission-denied",
                                    "source-missing",
                                    "timeout",
                                    "command-failed",
                                }
                                else "permission-denied"
                            )
                            raise TransportFailure(
                                subcode_lit,
                                recheck_res.detail or "Install rights recheck failed.",
                                "Проверьте права sudo для выбранных профилей установки.",
                            )
                    else:
                        reader, _, raw_key = _resolve_host_reader_and_context(
                            deps, runtime, add_state.admitted_form
                        )
                        await reader.recheck_install_rights(
                            add_state.artifact.tags,
                            deps.install_policies,
                            timeout_s=deps.ssh_check_timeout_s,
                        )
                finally:
                    recheck_ssh_attempts = list(collected_attempts)
            recheck_duration_ns = max(0, time.monotonic_ns() - recheck_t0)
            if recheck_ssh_attempts:
                emit_ssh_attempts_to_sink(
                    turn_sink,
                    recheck_ssh_attempts,
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    call_id=pending_call.call_id,
                    turn_id=last_turn_id,
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
        except asyncio.CancelledError:
            raise
        except JournalStorageError:
            raise
        except TransportFailure as exc:
            recheck_duration_ns = max(0, time.monotonic_ns() - recheck_t0)
            if recheck_ssh_attempts:
                emit_ssh_attempts_to_sink(
                    turn_sink,
                    recheck_ssh_attempts,
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    call_id=pending_call.call_id,
                    turn_id=last_turn_id,
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
            subcode = exc.error.subcode or "command-failed"
            safe_comment = _scrub_secret_text(exc.error.comment, raw_key=raw_key)
            if subcode in FATAL_INSPECTION_INFRA_SUBCODES:
                add_state.closed_reason = "inspection_access_lost"
                if turn_sink is not None:
                    turn_sink.on_state_write(
                        scope_kind="session",
                        scope_id=add_state.thread_id,
                        scope="add",
                        role="curator",
                        turn_id=last_turn_id,
                        call_id=pending_call.call_id,
                        phase="rejected",
                        field_name="current_card",
                        version=f"rev-{proposed_revision}",
                        before_safe={
                            "shown_cards": add_state.curator_quotas.shown_cards,
                            "confirmation_remaining": add_state.curator_quotas.confirmation_remaining,
                        },
                        after_safe={
                            "shown_cards": add_state.curator_quotas.shown_cards,
                            "confirmation_remaining": add_state.curator_quotas.confirmation_remaining,
                        },
                        next_node="end",
                        transition_reason="recheck_install_rights_access_lost",
                        close_reason="inspection_access_lost",
                        ts=deps.effective_clock(),
                        parent_context=parent_context,
                    )
                    turn_sink.on_state_write(
                        scope_kind="session",
                        scope_id=add_state.thread_id,
                        scope="add",
                        role="curator",
                        turn_id=last_turn_id,
                        call_id=pending_call.call_id,
                        phase="applied",
                        field_name="closed_reason",
                        before_safe={"closed_reason": None},
                        after_safe={"closed_reason": "inspection_access_lost"},
                        next_node="end",
                        transition_reason="recheck_install_rights_access_lost",
                        close_reason="inspection_access_lost",
                        ts=deps.effective_clock(),
                        parent_context=parent_context,
                    )
                _safe_journal_add_step(
                    journal,
                    session_id=add_state.thread_id,
                    operation_id=operation_id,
                    step="recheck_install_rights",
                    outcome="access_lost",
                    details={
                        "subcode": subcode,
                        "supported_manifest_tags": list(manifest_tags),
                        "reason": safe_comment,
                        "card_revision": proposed_revision,
                        "manifest_version": deps.manifest_version,
                        "operation_id": operation_id,
                        "preflight_operation_id": preflight_operation_id,
                    },
                    role="curator",
                    turn_id=state.get("last_turn_id"),
                    clock_fn=deps.effective_clock,
                    env=deps.env,
                    credentials=credentials,
                    needs_reconciliation_on_failure=False,
                    parent_context=parent_context,
                    duration_ns=recheck_duration_ns,
                )
                return _closed_add_update(
                    add_state,
                    reason="inspection_access_lost",
                    final_message=INSPECTION_ACCESS_LOST_MESSAGE,
                    final_speaker="system",
                    step_name="recheck_install_rights_access_lost",
                )

            # Permission denied / sudo missing / check failure -> close with `deny`, zero card shown, 0 quota spend!
            add_state.closed_reason = "deny"
            profiles_str = ", ".join(manifest_tags)
            deny_message = (
                f"Не подтверждены права установки для выбранных профилей ({profiles_str}): "
                f"{safe_comment} Карточка не показана, хост и список серверов не изменены."
            )
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=last_turn_id,
                    call_id=pending_call.call_id,
                    phase="rejected",
                    field_name="current_card",
                    version=f"rev-{proposed_revision}",
                    before_safe={
                        "shown_cards": add_state.curator_quotas.shown_cards,
                        "confirmation_remaining": add_state.curator_quotas.confirmation_remaining,
                    },
                    after_safe={
                        "shown_cards": add_state.curator_quotas.shown_cards,
                        "confirmation_remaining": add_state.curator_quotas.confirmation_remaining,
                    },
                    next_node="end",
                    transition_reason="recheck_install_rights_denied",
                    close_reason="deny",
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=last_turn_id,
                    call_id=pending_call.call_id,
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "deny"},
                    next_node="end",
                    transition_reason="recheck_install_rights_denied",
                    close_reason="deny",
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
            _safe_journal_add_step(
                journal,
                session_id=add_state.thread_id,
                operation_id=operation_id,
                step="recheck_install_rights",
                outcome="rejected",
                details={
                    "subcode": subcode,
                    "supported_manifest_tags": list(manifest_tags),
                    "reason": safe_comment,
                    "card_revision": proposed_revision,
                    "manifest_version": deps.manifest_version,
                    "operation_id": operation_id,
                    "preflight_operation_id": preflight_operation_id,
                },
                role="curator",
                turn_id=state.get("last_turn_id"),
                clock_fn=deps.effective_clock,
                env=deps.env,
                credentials=credentials,
                needs_reconciliation_on_failure=False,
                parent_context=parent_context,
                duration_ns=recheck_duration_ns,
            )
            return _closed_add_update(
                add_state,
                reason="deny",
                final_message=deny_message,
                final_speaker="system",
                step_name="recheck_install_rights_denied",
            )
        except Exception as exc:  # noqa: BLE001 — unexpected recheck bug maps to system.error + internal_error
            if recheck_ssh_attempts:
                emit_ssh_attempts_to_sink(
                    turn_sink,
                    recheck_ssh_attempts,
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    call_id=pending_call.call_id,
                    turn_id=last_turn_id,
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
            safe_detail = _scrub_secret_text(f"{type(exc).__name__}: {exc}", raw_key=raw_key)
            if event_sink is not None:
                err_mc_id = state.get("last_model_call_id") or deps.next_model_call_id()
                event_sink.on_system_error(
                    session_id=add_state.thread_id,
                    role="curator",
                    turn_id=last_turn_id,
                    model_call_id=err_mc_id,
                    step="recheck_install_rights",
                    detail=safe_detail,
                    exception_type=type(exc).__name__,
                    call_id=pending_call.call_id,
                    meta=TurnMetadata(
                        session_id=add_state.thread_id,
                        turn_id=last_turn_id,
                        model_call_id=err_mc_id,
                        ts=deps.effective_clock(),
                        is_fixture=deps.is_fixture,
                        fixture_ref=deps.fixture_ref,
                        parent_context=parent_context,
                    ),
                )
            add_state.closed_reason = "internal_error"
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=last_turn_id,
                    call_id=pending_call.call_id,
                    phase="rejected",
                    field_name="current_card",
                    version=f"rev-{proposed_revision}",
                    before_safe={
                        "shown_cards": add_state.curator_quotas.shown_cards,
                        "confirmation_remaining": add_state.curator_quotas.confirmation_remaining,
                    },
                    after_safe={
                        "shown_cards": add_state.curator_quotas.shown_cards,
                        "confirmation_remaining": add_state.curator_quotas.confirmation_remaining,
                    },
                    next_node="end",
                    transition_reason="recheck_install_rights_error",
                    close_reason="internal_error",
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=last_turn_id,
                    call_id=pending_call.call_id,
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "internal_error"},
                    next_node="end",
                    transition_reason="recheck_install_rights_error",
                    close_reason="internal_error",
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
            return _closed_add_update(
                add_state,
                reason="internal_error",
                final_message=INTERNAL_ERROR_USER_MESSAGE,
                final_speaker="system",
                step_name="recheck_install_rights_error",
            )

        # Rights confirmed! Now commit card candidate, increment shown_cards & deduct confirmation_remaining BEFORE prepare_wait.
        before_shown = add_state.curator_quotas.shown_cards
        before_conf = add_state.curator_quotas.confirmation_remaining
        before_quotas = {
            "qa_remaining": add_state.curator_quotas.qa_remaining,
            "confirmation_remaining": before_conf,
            "shown_cards": before_shown,
        }
        card = add_state.set_current_card(pending_call.arguments)
        add_state.curator_quotas.shown_cards += 1
        if add_state.curator_quotas.confirmation_remaining > 0:
            add_state.curator_quotas.confirmation_remaining -= 1
        revision = add_state.curator_quotas.shown_cards

        if turn_sink is not None:
            turn_sink.on_state_write(
                scope_kind="session",
                scope_id=add_state.thread_id,
                scope="add",
                role="curator",
                turn_id=last_turn_id,
                call_id=pending_call.call_id,
                phase="applied",
                field_name="current_card",
                version=f"rev-{revision}",
                before_safe={"shown_cards": before_shown},
                after_safe={
                    "revision": revision,
                    "tags": list(card.tags),
                    "shown_cards": revision,
                },
                next_node="prepare_wait",
                transition_reason="manifest_rights_verified",
                ts=deps.effective_clock(),
                parent_context=parent_context,
            )
            turn_sink.on_state_write(
                scope_kind="session",
                scope_id=add_state.thread_id,
                scope="add",
                role="curator",
                turn_id=last_turn_id,
                call_id=pending_call.call_id,
                phase="applied",
                field_name="curator_quotas",
                before_safe=before_quotas,
                after_safe={
                    "qa_remaining": add_state.curator_quotas.qa_remaining,
                    "confirmation_remaining": add_state.curator_quotas.confirmation_remaining,
                    "shown_cards": revision,
                },
                next_node="prepare_wait",
                transition_reason="manifest_rights_verified",
                ts=deps.effective_clock(),
                parent_context=parent_context,
            )

        updated_pending = PendingWaitCall(
            call_id=pending_call.call_id,
            action_name="confirmation",
            arguments=deepcopy(dict(pending_call.arguments)),
            wait_kind="card",
            wait_target_role="curator",
            thinking=pending_call.thinking,
            raw_ollama_tool_calls=pending_call.raw_ollama_tool_calls,
            local_tool_call_ids=pending_call.local_tool_call_ids,
            card=card,
            card_revision=revision,
        )

        _safe_journal_add_step(
            journal,
            session_id=add_state.thread_id,
            operation_id=operation_id,
            step="recheck_install_rights",
            outcome="ok",
            details={
                "supported_manifest_tags": list(manifest_tags),
                "revision": revision,
                "card_revision": revision,
                "manifest_version": deps.manifest_version,
                "operation_id": operation_id,
                "preflight_operation_id": preflight_operation_id,
            },
            role="curator",
            turn_id=state.get("last_turn_id"),
            clock_fn=deps.effective_clock,
            env=deps.env,
            credentials=credentials,
            needs_reconciliation_on_failure=False,
            parent_context=parent_context,
            duration_ns=recheck_duration_ns,
        )

        return {
            "add_state": add_state_to_dict(add_state),
            "card_revision": revision,
            "pending_wait_call": pending_wait_call_to_dict(updated_pending),
            "pending_wait_kind": "card",
            "next_route": "prepare_wait",
            "step_name": "recheck_install_rights_ok",
        }

    async def prepare_wait(
        state: AddLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        """Dedicated pre-wait node strictly separated from ``interrupt()``.

        Allocates fresh ``wait_id`` and persists wait target & display payload so ``Command(resume=...)``
        never regenerates ``wait_id``, never duplicates question/card publication, and never
        re-deducts quotas.
        """
        add_state = add_state_from_dict(state["add_state"])
        if add_state.closed_reason is not None:
            return _closed_add_update(
                add_state, reason=add_state.closed_reason, step_name="closed_guard"
            )

        wait_kind = state.get("pending_wait_kind")
        if wait_kind not in ("question", "card"):
            raise InvalidStateError(
                f"add prepare_wait requires wait_kind in ('question','card'), got {wait_kind!r}"
            )

        pending_call = pending_wait_call_from_dict(state.get("pending_wait_call"))
        if pending_call is None:
            raise InvalidStateError(f"add prepare_wait({wait_kind}) missing pending_wait_call")

        runtime = _extract_runtime(config)
        journal = _resolve_journal(deps, runtime)
        _, _, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)
        preflight_operation_id = _resolve_preflight_operation_id(state, deps, runtime)
        operation_id = _resolve_install_operation_id(
            state,
            deps,
            runtime,
            preflight_operation_id=preflight_operation_id,
        )

        wait_counter = int(state.get("wait_counter", 0)) + 1
        prepare_wait_count = int(state.get("prepare_wait_count", 0)) + 1
        wait_id = deps.next_wait_id(add_state.thread_id, wait_kind, wait_counter)

        if wait_kind == "question":
            question_text = str(pending_call.arguments["question"])
            target_role: RoleName = pending_call.wait_target_role
            payload: dict[str, Any] = {
                "kind": "question",
                "wait_id": wait_id,
                "text": question_text,
                "options": [],
                "role": target_role,
            }
            next_route: AddRoute = "wait_question"
        else:
            if add_state.current_card is None:
                raise InvalidStateError("add prepare_wait(card) missing current_card")
            revision = (
                pending_call.card_revision
                if pending_call.card_revision is not None
                else add_state.curator_quotas.shown_cards
            )
            consent_text = build_card_consent_text(add_state.current_card.tags)
            target_role = "curator"
            payload = {
                "kind": "card",
                "wait_id": wait_id,
                "revision": revision,
                "card": add_state.current_card.to_public_dict(),
                "consent_text": consent_text,
                "role": "curator",
            }
            credentials = _resolve_transport_credentials(deps, runtime)
            _safe_journal_add_step(
                journal,
                session_id=add_state.thread_id,
                operation_id=operation_id,
                step="card",
                outcome="shown",
                details={
                    "revision": revision,
                    "card_revision": revision,
                    "manifest_version": deps.manifest_version,
                    "operation_id": operation_id,
                    "preflight_operation_id": preflight_operation_id,
                    "wait_id": wait_id,
                    "supported_manifest_tags": list(
                        supported_manifest_tags(add_state.current_card.tags)
                    ),
                },
                role="curator",
                turn_id=state.get("last_turn_id"),
                clock_fn=deps.effective_clock,
                env=deps.env,
                credentials=credentials,
                needs_reconciliation_on_failure=False,
                parent_context=parent_context,
            )
            next_route = "wait_card"

        prepared = WaitState(
            wait_kind=wait_kind,
            wait_target_role=target_role,
            wait_id=wait_id,
            wait_payload=payload,
        )
        add_state.wait = prepared
        if turn_sink is not None:
            turn_sink.on_state_write(
                scope_kind="session",
                scope_id=add_state.thread_id,
                scope="add",
                role=target_role,
                turn_id=state.get("last_turn_id") or f"wait-{wait_counter}",
                call_id=pending_call.call_id,
                phase="applied",
                field_name="wait",
                before_safe={"open": False, "wait_id": None},
                after_safe={"open": True, "wait_kind": wait_kind, "wait_id": wait_id},
                next_node=next_route,
                transition_reason=f"prepare_wait_{wait_kind}",
                wait_id=wait_id,
                ts=deps.effective_clock(),
                parent_context=parent_context,
            )
        if deps.on_prepare_wait is not None:
            deps.on_prepare_wait(prepared)

        return {
            "add_state": add_state_to_dict(add_state),
            "wait_counter": wait_counter,
            "prepare_wait_count": prepare_wait_count,
            "prepared_wait": wait_state_to_dict(prepared),
            "next_route": next_route,
        }

    async def wait_question(
        state: AddLangGraphState,
        config: RunnableConfig | None = None,
    ) -> dict[str, Any]:
        """Pure ``interrupt()`` node for inspector ``ask-user`` and curator ``QA`` (0 role turns)."""
        prepared = wait_state_from_dict(state.get("prepared_wait"))
        if prepared is None or prepared.wait_kind != "question":
            raise InvalidStateError("add wait_question entered without prepared question wait")

        resume_payload = interrupt(deepcopy(dict(prepared.wait_payload)))

        add_state = add_state_from_dict(state["add_state"])
        if add_state.closed_reason is not None:
            return _closed_add_update(
                add_state, reason=add_state.closed_reason, step_name="closed_guard"
            )

        runtime = _extract_runtime(config) if config is not None else None
        _, _, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)

        if not isinstance(resume_payload, Mapping):
            raise InvalidStateError(
                f"add wait_question resume payload must be a mapping, got {type(resume_payload).__name__}"
            )
        input_type = str(resume_payload.get("type", "reply"))
        if input_type == "stop":
            add_state.wait = None
            add_state.closed_reason = "stopped"
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role=prepared.wait_target_role,
                    turn_id=state.get("last_turn_id") or prepared.wait_id,
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "stopped"},
                    next_node="end",
                    transition_reason="user_stop",
                    wait_id=prepared.wait_id,
                    close_reason="stopped",
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
            return _closed_add_update(add_state, reason="stopped", step_name="user_stop")
        if input_type != "reply":
            raise InvalidStateError(
                f"add wait_question expects input type 'reply', got {input_type!r}"
            )
        if "wait_id" in resume_payload and resume_payload["wait_id"] != prepared.wait_id:
            raise InvalidStateError(
                f"Stale wait_id on add wait_question: expected {prepared.wait_id!r}, "
                f"got {resume_payload['wait_id']!r}"
            )

        raw_text = resume_payload.get("text")
        if not isinstance(raw_text, str):
            raise InvalidStateError("add wait_question reply requires string 'text'")

        pending_call = pending_wait_call_from_dict(state.get("pending_wait_call"))
        if pending_call is None:
            raise InvalidStateError("add wait_question resume missing pending_wait_call")

        received_at = resume_payload.get("received_at") or deps.effective_clock()
        apply_wait_resolution(
            add_state,
            pending_call,
            text=raw_text,
            received_at=received_at,
        )
        next_route: AddRoute = (
            "inspector_turn" if prepared.wait_target_role == "inspector" else "curator_turn"
        )
        if turn_sink is not None:
            turn_sink.on_state_write(
                scope_kind="session",
                scope_id=add_state.thread_id,
                scope="add",
                role=prepared.wait_target_role,
                turn_id=state.get("last_turn_id") or prepared.wait_id,
                call_id=pending_call.call_id,
                phase="applied",
                field_name="wait",
                before_safe={"open": True, "wait_id": prepared.wait_id},
                after_safe={"open": False, "wait_id": None},
                next_node=next_route,
                transition_reason="wait_question_resolved",
                wait_id=prepared.wait_id,
                ts=deps.effective_clock(),
                parent_context=parent_context,
            )
        return {
            "add_state": add_state_to_dict(add_state),
            "asked_question": True,
            "prepared_wait": None,
            "pending_wait_call": None,
            "pending_wait_kind": None,
            "next_route": next_route,
        }

    async def wait_card(
        state: AddLangGraphState,
        config: RunnableConfig | None = None,
    ) -> dict[str, Any]:
        """Pure ``interrupt()`` node for curator confirmation card (confirm / decline / remark / stop; 0 role turns)."""
        prepared = wait_state_from_dict(state.get("prepared_wait"))
        if prepared is None or prepared.wait_kind != "card":
            raise InvalidStateError("add wait_card entered without prepared card wait")

        resume_payload = interrupt(deepcopy(dict(prepared.wait_payload)))

        add_state = add_state_from_dict(state["add_state"])
        if add_state.closed_reason is not None:
            return _closed_add_update(
                add_state, reason=add_state.closed_reason, step_name="closed_guard"
            )

        runtime = _extract_runtime(config) if config is not None else None
        _, _, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)

        if not isinstance(resume_payload, Mapping):
            raise InvalidStateError(
                f"add wait_card resume payload must be a mapping, got {type(resume_payload).__name__}"
            )
        input_type = str(resume_payload.get("type", ""))
        if input_type == "stop":
            add_state.wait = None
            add_state.closed_reason = "stopped"
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or prepared.wait_id,
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "stopped"},
                    next_node="end",
                    transition_reason="user_stop",
                    wait_id=prepared.wait_id,
                    close_reason="stopped",
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
            return _closed_add_update(add_state, reason="stopped", step_name="user_stop")

        if "wait_id" in resume_payload and resume_payload["wait_id"] != prepared.wait_id:
            raise InvalidStateError(
                f"Stale wait_id on add wait_card: expected {prepared.wait_id!r}, "
                f"got {resume_payload['wait_id']!r}"
            )

        if input_type == "decline":
            add_state.wait = None
            add_state.closed_reason = "deny"
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or prepared.wait_id,
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "deny"},
                    next_node="end",
                    transition_reason="card_decline",
                    wait_id=prepared.wait_id,
                    close_reason="deny",
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
            return _closed_add_update(
                add_state,
                reason="deny",
                final_message=CARD_DECLINED_USER_MESSAGE,
                final_speaker="system",
                step_name="card_decline",
            )

        if input_type == "confirm":
            add_state.wait = None
            command_id = resume_payload.get("command_id")
            confirm_route: AddRoute = (
                "handle_consent" if deps.consent_receiver is not None else "install_toolkit"
            )
            preflight_operation_id = _resolve_preflight_operation_id(state, deps, runtime)
            install_operation_id = _resolve_install_operation_id(
                state,
                deps,
                runtime,
                preflight_operation_id=preflight_operation_id,
            )
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or prepared.wait_id,
                    phase="applied",
                    field_name="wait",
                    before_safe={"open": True, "wait_id": prepared.wait_id},
                    after_safe={"open": False, "wait_id": None},
                    next_node=confirm_route,
                    transition_reason="card_confirmed",
                    wait_id=prepared.wait_id,
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
            confirm_update: dict[str, Any] = {
                "add_state": add_state_to_dict(add_state),
                "prepared_wait": None,
                "pending_wait_call": None,
                "pending_wait_kind": None,
                "confirmed_wait_id": prepared.wait_id,
                "confirmed_command_id": str(command_id) if isinstance(command_id, str) else None,
                "confirmed_consent_text": str(prepared.wait_payload.get("consent_text", "")),
                "verified_install": None,
                "install_operation_id": install_operation_id,
                "preflight_operation_id": preflight_operation_id,
                "next_route": confirm_route,
            }
            if install_operation_id is not None:
                confirm_update["operation_id"] = install_operation_id
            return confirm_update

        if input_type == "remark":
            raw_text = resume_payload.get("text")
            if not isinstance(raw_text, str):
                raise InvalidStateError("add wait_card remark requires string 'text'")
            pending_call = pending_wait_call_from_dict(state.get("pending_wait_call"))
            if pending_call is None:
                raise InvalidStateError("add wait_card remark resume missing pending_wait_call")
            before_branch = add_state.curator_branch
            received_at = resume_payload.get("received_at") or deps.effective_clock()
            apply_wait_resolution(
                add_state,
                pending_call,
                text=raw_text,
                received_at=received_at,
            )
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or prepared.wait_id,
                    call_id=pending_call.call_id,
                    phase="applied",
                    field_name="wait",
                    before_safe={"open": True, "wait_id": prepared.wait_id},
                    after_safe={"open": False, "wait_id": None},
                    next_node="curator_turn",
                    transition_reason="card_remark_received",
                    wait_id=prepared.wait_id,
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
                if add_state.curator_branch != before_branch:
                    turn_sink.on_state_write(
                        scope_kind="session",
                        scope_id=add_state.thread_id,
                        scope="add",
                        role="curator",
                        turn_id=state.get("last_turn_id") or prepared.wait_id,
                        call_id=pending_call.call_id,
                        phase="applied",
                        field_name="curator_branch",
                        before_safe={"curator_branch": before_branch},
                        after_safe={"curator_branch": add_state.curator_branch},
                        next_node="curator_turn",
                        transition_reason="after_third_card_remark",
                        wait_id=prepared.wait_id,
                        ts=deps.effective_clock(),
                        parent_context=parent_context,
                    )
            return {
                "add_state": add_state_to_dict(add_state),
                "prepared_wait": None,
                "pending_wait_call": None,
                "pending_wait_kind": None,
                "next_route": "curator_turn",
            }

        raise InvalidStateError(
            f"add wait_card expects 'confirm', 'decline', 'remark', or 'stop', got {input_type!r}"
        )

    async def handle_consent(
        state: AddLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        """Dedicated post-wait consent handoff node (0 model calls; A-05 test receiver / A-06 install)."""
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
                "handle_consent requires current_card, artifact, and admitted_form"
            )

        runtime = _extract_runtime(config)
        journal = _resolve_journal(deps, runtime)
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

        credentials = _resolve_transport_credentials(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)
        _safe_journal_add_step(
            journal,
            session_id=add_state.thread_id,
            operation_id=operation_id or None,
            step="consent",
            outcome="accepted",
            details={
                "revision": revision,
                "card_revision": revision,
                "operation_id": operation_id or None,
                "preflight_operation_id": preflight_operation_id,
                "wait_id": wait_id,
                "supported_manifest_tags": list(manifest_tags),
            },
            role="curator",
            clock_fn=deps.effective_clock,
            env=deps.env,
            credentials=credentials,
            needs_reconciliation_on_failure=False,
            parent_context=parent_context,
        )

        handoff_result: ConsentHandoffResult | None = None
        if deps.consent_receiver is not None:
            maybe = deps.consent_receiver(payload, runtime)
            handoff_result = await maybe if inspect.isawaitable(maybe) else maybe

        resolved_reason: CloseReason | None = (
            handoff_result.close_reason if handoff_result is not None else None
        )
        resolved_message: str | None = (
            handoff_result.final_message if handoff_result is not None else None
        )
        resolved_speaker: Literal["assistant", "system"] = (
            handoff_result.final_speaker if handoff_result is not None else "system"
        )
        resolved_step: str = (
            handoff_result.step_name
            if handoff_result is not None and handoff_result.step_name is not None
            else "consent_handoff"
        )
        needs_reconcile = (
            handoff_result.needs_reconciliation if handoff_result is not None else False
        )

        # SessionManager requires a valid CloseReason on END; never fabricate `added` in A-05!
        if resolved_reason is None and runtime is not None:
            resolved_reason = "stopped"
            if resolved_message is None:
                resolved_message = CONSENT_HANDOFF_A05_MESSAGE

        if resolved_reason is not None:
            add_state.closed_reason = resolved_reason

        consent_return: dict[str, Any] = {
            "add_state": add_state_to_dict(add_state),
            "consent_handoff": consent_payload_to_dict(payload),
            "install_operation_id": operation_id or None,
            "preflight_operation_id": preflight_operation_id,
            "next_route": "end",
            "close_reason": resolved_reason,
            "final_message": (
                resolved_message
                if resolved_message is not None
                else (
                    technical_message_for_close(resolved_reason)
                    if resolved_reason is not None
                    else None
                )
            ),
            "final_speaker": resolved_speaker,
            "assistant_reply_before_close": None,
            "step_name": resolved_step,
            "needs_reconciliation": needs_reconcile,
        }
        if operation_id:
            consent_return["operation_id"] = operation_id
        return consent_return

    async def install_toolkit(
        state: AddLangGraphState,
        config: RunnableConfig,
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
        from stackhand.app.graph_adapter import InstallReceipt as RuntimeInstallReceipt
        from stackhand.app.install import (
            build_default_manifest_spec,
            validate_install_receipt,
        )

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
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or "install",
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "internal_error"},
                    next_node="end",
                    transition_reason="install_precondition",
                    close_reason="internal_error",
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

        # 0. Resolve exact InstallManifestSpec & verify alignment with confirmed card supported tags.
        #    Informational `unsupported:*` tags remain in the passport but NEVER enter supported_tags.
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
            return {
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
            }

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
            return {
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
            }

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
            return {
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
            }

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
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or "install",
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "install_failed"},
                    next_node="end",
                    transition_reason="recheck_rights",
                    close_reason="install_failed",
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
        _safe_journal_add_step(
            journal,
            session_id=add_state.thread_id,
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
                scope_id=add_state.thread_id,
                turn_id=state.get("last_turn_id"),
                ts=deps.effective_clock(),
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
            _safe_journal_add_step(
                journal,
                session_id=add_state.thread_id,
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
                        scope_id=add_state.thread_id,
                        turn_id=state.get("last_turn_id"),
                        ts=deps.effective_clock(),
                        parent_context=parent_context,
                    )
                reconciled_receipt = None
                _safe_journal_add_step(
                    journal,
                    session_id=add_state.thread_id,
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
                        scope_id=add_state.thread_id,
                        turn_id=state.get("last_turn_id"),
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
                    session_id=add_state.thread_id,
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
                receipt = reconciled_receipt
                validation = reconciled_validation
                mandatory_inputs = reconciled_mandatory
            else:
                _safe_journal_add_step(
                    journal,
                    session_id=add_state.thread_id,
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
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or "install",
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "install_failed"},
                    next_node="end",
                    transition_reason=receipt.failure_step or "install_failed_clean",
                    close_reason="install_failed",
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
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or "install",
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "install_failed"},
                    next_node="end",
                    transition_reason=receipt.failure_step or "install_failed_residual",
                    close_reason="install_failed",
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
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or "install",
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "internal_error"},
                    next_node="end",
                    transition_reason="install_reconcile",
                    close_reason="internal_error",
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

    async def save_server(
        state: AddLangGraphState,
        config: RunnableConfig,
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
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or "save_server",
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "internal_error"},
                    next_node="end",
                    transition_reason="commit_precondition",
                    close_reason="internal_error",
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
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or "save_server",
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "internal_error"},
                    next_node="end",
                    transition_reason="commit_reconcile",
                    close_reason="internal_error",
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
            # Finished transaction with lost response or commit failure ->
            # independent read through brand-new SQLite connection!
            tx_completed = True
            intent_present = intent is not None
            intent_server_id_matches = bool(
                intent is not None and intent.server_id == verified.server_id
            )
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
                if turn_sink is not None:
                    turn_sink.on_state_write(
                        scope_kind="session",
                        scope_id=add_state.thread_id,
                        scope="add",
                        role="curator",
                        turn_id=state.get("last_turn_id") or "save_server",
                        phase="applied",
                        field_name="closed_reason",
                        before_safe={"closed_reason": None},
                        after_safe={"closed_reason": "added"},
                        next_node="end",
                        transition_reason="commit_reconciled",
                        close_reason="added",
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
                        turn_id=state.get("last_turn_id"),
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
                if turn_sink is not None:
                    turn_sink.on_state_write(
                        scope_kind="session",
                        scope_id=add_state.thread_id,
                        scope="add",
                        role="curator",
                        turn_id=state.get("last_turn_id") or "save_server",
                        phase="applied",
                        field_name="closed_reason",
                        before_safe={"closed_reason": None},
                        after_safe={"closed_reason": "internal_error"},
                        next_node="end",
                        transition_reason="commit_compensate",
                        close_reason="internal_error",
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
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or "save_server",
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "internal_error"},
                    next_node="end",
                    transition_reason="commit_reconcile",
                    close_reason="internal_error",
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
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=add_state.thread_id,
                    scope="add",
                    role="curator",
                    turn_id=state.get("last_turn_id") or "save_server",
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": "internal_error"},
                    next_node="end",
                    transition_reason="commit_reconcile",
                    close_reason="internal_error",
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
        if turn_sink is not None:
            turn_sink.on_state_write(
                scope_kind="session",
                scope_id=add_state.thread_id,
                scope="add",
                role="curator",
                turn_id=state.get("last_turn_id") or "save_server",
                phase="applied",
                field_name="closed_reason",
                before_safe={"closed_reason": None},
                after_safe={"closed_reason": "added"},
                next_node="end",
                transition_reason="commit",
                close_reason="added",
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

    def _route(state: AddLangGraphState) -> str:
        nxt = state.get("next_route", "end")
        return END if nxt == "end" else nxt

    graph = StateGraph(AddLangGraphState)
    graph.add_node("init_session", init_session)
    graph.add_node("inspector_turn", inspector_turn)
    graph.add_node("handoff_to_curator", handoff_to_curator)
    graph.add_node("curator_turn", curator_turn)
    graph.add_node("verify_manifest_rights", verify_manifest_rights)
    graph.add_node("prepare_wait", prepare_wait)
    graph.add_node("wait_question", wait_question)
    graph.add_node("wait_card", wait_card)
    graph.add_node("handle_consent", handle_consent)
    graph.add_node("install_toolkit", install_toolkit)
    graph.add_node("save_server", save_server)

    graph.add_edge(START, "init_session")
    graph.add_conditional_edges(
        "init_session",
        _route,
        {
            "inspector_turn": "inspector_turn",
            "curator_turn": "curator_turn",
            END: END,
        },
    )
    graph.add_conditional_edges(
        "inspector_turn",
        _route,
        {
            "inspector_turn": "inspector_turn",
            "prepare_wait": "prepare_wait",
            "handoff_to_curator": "handoff_to_curator",
            END: END,
        },
    )
    graph.add_conditional_edges(
        "handoff_to_curator",
        _route,
        {"curator_turn": "curator_turn", END: END},
    )
    graph.add_conditional_edges(
        "curator_turn",
        _route,
        {
            "curator_turn": "curator_turn",
            "prepare_wait": "prepare_wait",
            "verify_manifest_rights": "verify_manifest_rights",
            END: END,
        },
    )
    graph.add_conditional_edges(
        "verify_manifest_rights",
        _route,
        {"prepare_wait": "prepare_wait", END: END},
    )
    graph.add_conditional_edges(
        "prepare_wait",
        _route,
        {"wait_question": "wait_question", "wait_card": "wait_card", END: END},
    )
    graph.add_conditional_edges(
        "wait_question",
        _route,
        {
            "inspector_turn": "inspector_turn",
            "curator_turn": "curator_turn",
            END: END,
        },
    )
    graph.add_conditional_edges(
        "wait_card",
        _route,
        {
            "curator_turn": "curator_turn",
            "handle_consent": "handle_consent",
            "install_toolkit": "install_toolkit",
            END: END,
        },
    )
    graph.add_edge("handle_consent", END)
    graph.add_conditional_edges(
        "install_toolkit",
        _route,
        {"save_server": "save_server", END: END},
    )
    graph.add_edge("save_server", END)
    return graph


def compile_add_graph(
    deps: AddGraphDeps,
    *,
    checkpointer: InMemorySaver | None = None,
    recursion_limit: int = DEFAULT_ADD_RECURSION_LIMIT,
) -> Any:
    """Compile the server-onboarding LangGraph ``StateGraph`` with an in-process ``InMemorySaver``."""
    cp = checkpointer if checkpointer is not None else InMemorySaver()
    compiled = build_add_graph(deps).compile(checkpointer=cp)
    return compiled.with_config({"recursion_limit": recursion_limit})


__all__ = [
    "CARD_DECLINED_USER_MESSAGE",
    "CONSENT_HANDOFF_A05_MESSAGE",
    "DEFAULT_ADD_INSTALL_POLICIES",
    "DEFAULT_ADD_INSTALL_TIMEOUT_S",
    "DEFAULT_ADD_MANIFEST_VERSION",
    "DEFAULT_ADD_RECURSION_LIMIT",
    "DEFAULT_ADD_ROLLBACK_TIMEOUT_S",
    "FATAL_INSPECTION_INFRA_SUBCODES",
    "AddConsentPayload",
    "AddGraphDeps",
    "AddLangGraphState",
    "AddRoute",
    "ConsentHandoffResult",
    "ConsentReceiver",
    "HandleReplayCallContext",
    "InspectorHandleDispatcher",
    "ManifestSpecFactory",
    "RecheckInstallRightsHandler",
    "ReplayHandleHandler",
    "VerifiedInstallHandoff",
    "add_state_from_dict",
    "add_state_to_dict",
    "build_add_graph",
    "build_card_consent_text",
    "card_fields_from_dict",
    "card_fields_to_dict",
    "compile_add_graph",
    "consent_payload_from_dict",
    "consent_payload_to_dict",
    "create_initial_add_state",
    "format_inspector_checklist",
    "inspector_artifact_from_dict",
    "inspector_artifact_to_dict",
    "supported_manifest_tags",
    "verified_install_from_dict",
    "verified_install_to_dict",
]
