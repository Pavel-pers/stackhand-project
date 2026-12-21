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

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, TypedDict
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from stackhand.app.journal import JournalStore
from stackhand.app.servers import ServerRepository, TransportCredentials
from stackhand.handles import (
    Connection,
    HandleExecutor,
    HandleImpl,
    HostReader,
    HostRuntimeContext,
    InstallPolicy,
    ProfileInstallPolicies,
    available,
)
from stackhand.inference import (
    AttemptAdmission,
    JournalEnv,
    TurnObserver,
    TurnRunner,
)

if TYPE_CHECKING:
    from stackhand.app.graph_adapter import SessionRuntimeContext, ToolkitInstaller
    from stackhand.app.install import CommitHook, InstallManifestSpec, RightsRechecker

from ._add_install import (
    CARD_DECLINED_USER_MESSAGE,
    CONSENT_HANDOFF_A05_MESSAGE,
    DEFAULT_ADD_INSTALL_POLICIES,
    DEFAULT_ADD_INSTALL_TIMEOUT_S,
    DEFAULT_ADD_MANIFEST_VERSION,
    DEFAULT_ADD_ROLLBACK_TIMEOUT_S,
    FATAL_INSPECTION_INFRA_SUBCODES,
    _safe_journal_add_step,  # noqa: F401 — re-exported for hygiene/unit test imports
    build_card_consent_text,
    format_inspector_checklist,
    install_toolkit,
    save_server,
    supported_manifest_tags,
)
from ._add_nodes import (
    curator_turn,
    handle_consent,
    handoff_to_curator,
    init_session,
    inspector_turn,
    prepare_wait,
    verify_manifest_rights,
    wait_card,
    wait_question,
)
from .checkpoints import (
    AddConsentPayload,
    VerifiedInstallHandoff,
    add_state_from_dict,
    add_state_to_dict,
    card_fields_from_dict,
    card_fields_to_dict,
    consent_payload_from_dict,
    consent_payload_to_dict,
    inspector_artifact_from_dict,
    inspector_artifact_to_dict,
    verified_install_from_dict,
    verified_install_to_dict,
)
from .context import InstructionTemplate
from .executor import (
    DispatchEventSink,
    HandleReplayCallContext,
    ReplayHandleHandler,
)
from .handle_dispatch import (
    FixtureHandleOverride,
    InspectorHandleDispatcher,
)
from .observability import (
    ReplaySentinelCredentials,
    RoleTurnEventSink,
    TelemetryParentContext,
    invoke_flexible_id_factory,
)
from .projections import InspectorFormProjection
from .prompts import load_curator_prompt, load_inspector_prompt
from .runtime import SessionBudgetRegistry, SpeakerKind
from .state import WaitState
from .types import (
    CloseReason,
    GraphMode,
    HandleCatalogSource,
    InvalidStateError,
    PreflightStatus,
    WaitKind,
)

DEFAULT_ADD_RECURSION_LIMIT = 1500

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
# Consent Handoff Value Objects & Injectable Callback Protocols
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConsentHandoffResult:
    """Outcome returned by ``ConsentReceiver`` (test receiver in A-05; H13+U09 installer in A-06)."""

    close_reason: CloseReason | None = None
    final_message: str | None = None
    final_speaker: SpeakerKind = "system"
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
    host_reader_factory: (
        Callable[[InspectorFormProjection, TransportCredentials | None], HostReader] | None
    ) = None
    connection_factory: (
        Callable[[InspectorFormProjection, TransportCredentials], Connection] | None
    ) = None
    host_runtime_context_factory: (
        Callable[[InspectorFormProjection], HostRuntimeContext] | None
    ) = None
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
    final_speaker: SpeakerKind
    assistant_reply_before_close: str | None
    step_name: str | None
    needs_reconciliation: bool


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


def _route_add_state(state: AddLangGraphState) -> str:
    nxt = state.get("next_route", "end")
    return END if nxt == "end" else nxt


# ---------------------------------------------------------------------------
# Real LangGraph StateGraph Builder (A10 + A11 + A12)
# ---------------------------------------------------------------------------


def build_add_graph(deps: AddGraphDeps) -> StateGraph[Any, Any, Any, Any]:
    """Build the canonical A10/A11/A12 server-onboarding LangGraph ``StateGraph``.

    Returns an uncompiled ``StateGraph`` ready to plug directly into
    ``LangGraphSessionRunner(add_graph=build_add_graph(deps))`` or ``compile_add_graph(deps)``.
    """
    handle_dispatcher = InspectorHandleDispatcher(
        handle_executor=deps.handle_executor,
        fixture_handle_overrides=deps.fixture_handle_overrides,
        replay_handle_handler=deps.replay_handle_handler,
    )

    graph = StateGraph(AddLangGraphState)
    graph.add_node("init_session", partial(init_session, deps=deps))
    graph.add_node(
        "inspector_turn",
        partial(inspector_turn, deps=deps, handle_dispatcher=handle_dispatcher),
    )
    graph.add_node("handoff_to_curator", partial(handoff_to_curator, deps=deps))
    graph.add_node("curator_turn", partial(curator_turn, deps=deps))
    graph.add_node("verify_manifest_rights", partial(verify_manifest_rights, deps=deps))
    graph.add_node("prepare_wait", partial(prepare_wait, deps=deps))
    graph.add_node("wait_question", partial(wait_question, deps=deps))
    graph.add_node("wait_card", partial(wait_card, deps=deps))
    graph.add_node("handle_consent", partial(handle_consent, deps=deps))
    graph.add_node("install_toolkit", partial(install_toolkit, deps=deps))
    graph.add_node("save_server", partial(save_server, deps=deps))

    graph.add_edge(START, "init_session")
    graph.add_conditional_edges(
        "init_session",
        _route_add_state,
        {
            "inspector_turn": "inspector_turn",
            "curator_turn": "curator_turn",
            END: END,
        },
    )
    graph.add_conditional_edges(
        "inspector_turn",
        _route_add_state,
        {
            "inspector_turn": "inspector_turn",
            "prepare_wait": "prepare_wait",
            "handoff_to_curator": "handoff_to_curator",
            END: END,
        },
    )
    graph.add_conditional_edges(
        "handoff_to_curator",
        _route_add_state,
        {"curator_turn": "curator_turn", END: END},
    )
    graph.add_conditional_edges(
        "curator_turn",
        _route_add_state,
        {
            "curator_turn": "curator_turn",
            "prepare_wait": "prepare_wait",
            "verify_manifest_rights": "verify_manifest_rights",
            END: END,
        },
    )
    graph.add_conditional_edges(
        "verify_manifest_rights",
        _route_add_state,
        {"prepare_wait": "prepare_wait", END: END},
    )
    graph.add_conditional_edges(
        "prepare_wait",
        _route_add_state,
        {"wait_question": "wait_question", "wait_card": "wait_card", END: END},
    )
    graph.add_conditional_edges(
        "wait_question",
        _route_add_state,
        {
            "inspector_turn": "inspector_turn",
            "curator_turn": "curator_turn",
            END: END,
        },
    )
    graph.add_conditional_edges(
        "wait_card",
        _route_add_state,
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
        _route_add_state,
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
