"""Unified graph state models, quota trackers, wait states, and typed history events (A01/A02)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from .projections import (
    CardFields,
    CuratorOtherServerProjection,
    InspectorArtifact,
    InspectorFormProjection,
    LocalAgentServerProjection,
    OrchestratorServerProjection,
    project_curator_others,
    project_inspector_artifact,
    project_inspector_form,
    project_local_agent_server,
    project_orchestrator_servers,
)
from .roles import GRAPH_SPECS, is_valid_wait_target
from .serialization import format_iso_timestamp
from .types import (
    CloseReason,
    CuratorBranch,
    InvalidRoleTransitionError,
    InvalidStateError,
    PreflightStatus,
    RoleName,
    WaitKind,
)


def _require_non_empty(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidStateError(f"{label} must be a non-empty string")
    return value


def _require_non_negative(value: int, label: str) -> int:
    if type(value) is not int or value < 0:
        raise InvalidStateError(f"{label} must be a non-negative integer, got {value!r}")
    return value


@dataclass(frozen=True)
class ConsecutiveFailures:
    """Session-level consecutive failure counters `(consecutive_invalid, consecutive_quota_refusal)`."""

    consecutive_invalid: int = 0
    consecutive_quota_refusal: int = 0

    def __post_init__(self) -> None:
        _require_non_negative(self.consecutive_invalid, "consecutive_invalid")
        _require_non_negative(self.consecutive_quota_refusal, "consecutive_quota_refusal")

    def record_invalid(self) -> ConsecutiveFailures:
        """Increment consecutive invalid turns and zero consecutive normal quota refusals."""
        return ConsecutiveFailures(
            consecutive_invalid=self.consecutive_invalid + 1,
            consecutive_quota_refusal=0,
        )

    def record_quota_refusal(self) -> ConsecutiveFailures:
        """Increment consecutive normal quota refusals and zero consecutive invalid turns."""
        return ConsecutiveFailures(
            consecutive_invalid=0,
            consecutive_quota_refusal=self.consecutive_quota_refusal + 1,
        )

    def reset(self) -> ConsecutiveFailures:
        """Reset both consecutive series (after any executed action, including handle errors)."""
        return ConsecutiveFailures(0, 0)

    def as_tuple(self) -> tuple[int, int]:
        return (self.consecutive_invalid, self.consecutive_quota_refusal)


@dataclass(frozen=True)
class WaitState:
    """Open user-input wait persisted in graph state across `interrupt()`."""

    wait_kind: WaitKind
    wait_target_role: RoleName
    wait_id: str
    wait_payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _require_non_empty(self.wait_id, "wait_id")
        if not isinstance(self.wait_payload, Mapping):
            raise InvalidStateError("wait_payload must be a mapping")
        object.__setattr__(self, "wait_payload", deepcopy(dict(self.wait_payload)))


@dataclass
class OrchestratorQuotas:
    """Orchestrator session quotas separating attempt budgets from delivered final replies."""

    delegate_remaining: int = 15
    ask_user_remaining: int = 7
    final_reply_remaining: int = 3
    delivered_final_replies: int = 0

    def __post_init__(self) -> None:
        _require_non_negative(self.delegate_remaining, "delegate_remaining")
        _require_non_negative(self.ask_user_remaining, "ask_user_remaining")
        _require_non_negative(self.final_reply_remaining, "final_reply_remaining")
        _require_non_negative(self.delivered_final_replies, "delivered_final_replies")

    def to_prompt_limits(self) -> dict[str, int]:
        return {
            "delegate": self.delegate_remaining,
            "ask-user": self.ask_user_remaining,
            "answer-user+reject": self.final_reply_remaining,
        }


@dataclass
class LocalAgentQuotas:
    """Local agent per-run read quota (20 reads across all type A/B handles per run_id)."""

    read_remaining: int = 20

    def __post_init__(self) -> None:
        _require_non_negative(self.read_remaining, "read_remaining")

    def to_prompt_limits(self) -> dict[str, int]:
        return {"read": self.read_remaining}


@dataclass
class InspectorQuotas:
    """Inspector session quotas (40 inspection reads and 10 ask-user questions)."""

    read_remaining: int = 40
    ask_user_remaining: int = 10

    def __post_init__(self) -> None:
        _require_non_negative(self.read_remaining, "read_remaining")
        _require_non_negative(self.ask_user_remaining, "ask_user_remaining")

    def to_prompt_limits(self) -> dict[str, int]:
        return {
            "read": self.read_remaining,
            "ask-user": self.ask_user_remaining,
        }


@dataclass
class CuratorQuotas:
    """Curator session quotas separating `confirmation` attempts from shown card revisions."""

    qa_remaining: int = 5
    confirmation_remaining: int = 3
    shown_cards: int = 0

    def __post_init__(self) -> None:
        _require_non_negative(self.qa_remaining, "qa_remaining")
        _require_non_negative(self.confirmation_remaining, "confirmation_remaining")
        _require_non_negative(self.shown_cards, "shown_cards")

    def to_prompt_limits(self) -> dict[str, int]:
        return {
            "QA": self.qa_remaining,
            "confirmation": self.confirmation_remaining,
        }


@dataclass(frozen=True)
class SubsequentPromptEvent:
    """Follow-up engineer `prompt` in an active work session (appended to orchestrator history)."""

    text: str
    received_at: str

    def __post_init__(self) -> None:
        if not isinstance(self.text, str):
            raise InvalidStateError("SubsequentPromptEvent.text must be a string")
        object.__setattr__(self, "received_at", format_iso_timestamp(self.received_at))


@dataclass(frozen=True)
class ExecutedActionEvent:
    """Executed native action whose result is returned to the same role via `ToolMessage`."""

    call_id: str
    name: str
    arguments: Mapping[str, Any]
    result_content: str
    thinking: str | None = None
    raw_ollama_tool_calls: tuple[dict[str, Any], ...] | None = None
    local_tool_call_ids: Mapping[str, int] | None = None

    def __post_init__(self) -> None:
        _require_non_empty(self.call_id, "call_id")
        _require_non_empty(self.name, "name")
        if not isinstance(self.arguments, Mapping):
            raise InvalidStateError("ExecutedActionEvent.arguments must be a mapping")
        if not isinstance(self.result_content, str):
            raise InvalidStateError("ExecutedActionEvent.result_content must be a string")
        if self.thinking is not None and not isinstance(self.thinking, str):
            raise InvalidStateError("ExecutedActionEvent.thinking must be str or None")
        object.__setattr__(self, "arguments", deepcopy(dict(self.arguments)))
        if self.raw_ollama_tool_calls is not None:
            object.__setattr__(
                self,
                "raw_ollama_tool_calls",
                tuple(deepcopy(item) for item in self.raw_ollama_tool_calls),
            )
        if self.local_tool_call_ids is not None:
            object.__setattr__(self, "local_tool_call_ids", dict(self.local_tool_call_ids))


@dataclass(frozen=True)
class WaitResolutionEvent:
    """Executed `ask-user`, `QA`, or `confirmation` paired with engineer's `reply` or `remark`."""

    call_id: str
    action_name: Literal["ask-user", "QA", "confirmation"]
    action_arguments: Mapping[str, Any]
    input_kind: Literal["reply", "remark"]
    text: str
    received_at: str
    thinking: str | None = None
    raw_ollama_tool_calls: tuple[dict[str, Any], ...] | None = None
    local_tool_call_ids: Mapping[str, int] | None = None

    def __post_init__(self) -> None:
        _require_non_empty(self.call_id, "call_id")
        if not isinstance(self.action_arguments, Mapping):
            raise InvalidStateError("WaitResolutionEvent.action_arguments must be a mapping")
        if not isinstance(self.text, str):
            raise InvalidStateError("WaitResolutionEvent.text must be a string")
        if self.thinking is not None and not isinstance(self.thinking, str):
            raise InvalidStateError("WaitResolutionEvent.thinking must be str or None")
        if self.input_kind == "reply" and self.action_name not in {"ask-user", "QA"}:
            raise InvalidStateError(
                f"input_kind='reply' is invalid for action {self.action_name!r}"
            )
        if self.input_kind == "remark" and self.action_name != "confirmation":
            raise InvalidStateError(
                f"input_kind='remark' is invalid for action {self.action_name!r}"
            )
        object.__setattr__(self, "received_at", format_iso_timestamp(self.received_at))
        object.__setattr__(
            self,
            "action_arguments",
            deepcopy(dict(self.action_arguments)),
        )
        if self.raw_ollama_tool_calls is not None:
            object.__setattr__(
                self,
                "raw_ollama_tool_calls",
                tuple(deepcopy(item) for item in self.raw_ollama_tool_calls),
            )
        if self.local_tool_call_ids is not None:
            object.__setattr__(self, "local_tool_call_ids", dict(self.local_tool_call_ids))


@dataclass(frozen=True)
class DeliveredReplyEvent:
    """Previously delivered orchestrator `answer-user` or `reject` reply in the work dialog."""

    action_name: Literal["answer-user", "reject"]
    text: str
    thinking: str | None = None

    def __post_init__(self) -> None:
        if self.action_name not in {"answer-user", "reject"}:
            raise InvalidStateError(f"Invalid delivered reply action: {self.action_name!r}")
        if not isinstance(self.text, str):
            raise InvalidStateError("DeliveredReplyEvent.text must be a string")
        if self.thinking is not None and not isinstance(self.thinking, str):
            raise InvalidStateError("DeliveredReplyEvent.thinking must be str or None")


@dataclass(frozen=True)
class RejectedAttemptEvent:
    """Rejected model attempt projected as closed JSON AIMessage + `[Граф]` HumanMessage.

    Per context-assembly.md:
    - If `count != 1` or the call name was unknown/missing: `name=None` and `arguments=None`.
    - If `count == 1` with a recognized allowed name and unparsed arguments: `arguments=None`.
    - Inside parsed `arguments`, original JSON value types are preserved verbatim.
    """

    count: int
    name: str | None = None
    arguments: Mapping[str, Any] | None = None
    thinking: str | None = None

    def __post_init__(self) -> None:
        _require_non_negative(self.count, "RejectedAttemptEvent.count")
        if self.thinking is not None and not isinstance(self.thinking, str):
            raise InvalidStateError("RejectedAttemptEvent.thinking must be str or None")
        if self.count != 1:
            if self.name is not None or self.arguments is not None:
                raise InvalidStateError(
                    "RejectedAttemptEvent with count != 1 must have name=None and arguments=None"
                )
        elif self.name is None:
            if self.arguments is not None:
                raise InvalidStateError(
                    "RejectedAttemptEvent with name=None must have arguments=None"
                )
        else:
            _require_non_empty(self.name, "RejectedAttemptEvent.name")
            if self.arguments is not None:
                if not isinstance(self.arguments, Mapping):
                    raise InvalidStateError(
                        "RejectedAttemptEvent.arguments must be a mapping or None"
                    )
                object.__setattr__(
                    self,
                    "arguments",
                    deepcopy(dict(self.arguments)),
                )

    @classmethod
    def from_attempt(
        cls,
        *,
        count: int,
        name: str | None = None,
        arguments: Any = None,
        thinking: str | None = None,
    ) -> RejectedAttemptEvent:
        """Construct a canonical RejectedAttemptEvent, normalizing null fields per canon."""
        if count != 1 or not isinstance(name, str) or not name:
            return cls(count=count, name=None, arguments=None, thinking=thinking)
        parsed_args = arguments if isinstance(arguments, Mapping) else None
        return cls(count=count, name=name, arguments=parsed_args, thinking=thinking)

    def to_record_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "name": self.name,
            "arguments": deepcopy(dict(self.arguments)) if self.arguments is not None else None,
        }


OrchestratorEvent = (
    SubsequentPromptEvent
    | ExecutedActionEvent
    | WaitResolutionEvent
    | DeliveredReplyEvent
    | RejectedAttemptEvent
)
LocalAgentEvent = ExecutedActionEvent | RejectedAttemptEvent
InspectorEvent = ExecutedActionEvent | WaitResolutionEvent | RejectedAttemptEvent
CuratorEvent = WaitResolutionEvent | RejectedAttemptEvent
RoleHistoryEvent = (
    SubsequentPromptEvent
    | ExecutedActionEvent
    | WaitResolutionEvent
    | DeliveredReplyEvent
    | RejectedAttemptEvent
)


@dataclass
class WorkGraphState:
    """In-memory LangGraph state for one working chat session (`thread_id`, ceiling 100 calls)."""

    thread_id: str
    initial_prompt: str
    initial_prompt_received_at: str
    servers: tuple[OrchestratorServerProjection, ...] = ()
    history: list[OrchestratorEvent] = field(default_factory=list)
    quotas: OrchestratorQuotas = field(default_factory=OrchestratorQuotas)
    consecutive_failures: ConsecutiveFailures = field(default_factory=ConsecutiveFailures)
    session_model_calls: int = 0
    wait: WaitState | None = None
    active_diagnostic: str | None = None
    closed_reason: CloseReason | None = None
    mode: Literal["work"] = "work"
    active_role: Literal["orchestrator"] = "orchestrator"
    model_call_limit: int = GRAPH_SPECS["work"].model_call_limit

    def __post_init__(self) -> None:
        _require_non_empty(self.thread_id, "thread_id")
        if not isinstance(self.initial_prompt, str):
            raise InvalidStateError("initial_prompt must be a string")
        self.initial_prompt_received_at = format_iso_timestamp(self.initial_prompt_received_at)
        self.servers = project_orchestrator_servers(self.servers)
        _require_non_negative(self.session_model_calls, "session_model_calls")
        if self.wait is not None and not is_valid_wait_target(
            self.mode, self.wait.wait_kind, self.wait.wait_target_role
        ):
            raise InvalidRoleTransitionError(
                f"Wait {self.wait.wait_kind!r} for role {self.wait.wait_target_role!r} "
                f"is invalid in mode {self.mode!r}"
            )

    @classmethod
    def start(
        cls,
        *,
        thread_id: str,
        prompt: str,
        received_at: datetime | str,
        servers: Iterable[Any],
    ) -> WorkGraphState:
        """Create a fresh work session state with empty history and projected server snapshot."""
        return cls(
            thread_id=thread_id,
            initial_prompt=prompt,
            initial_prompt_received_at=format_iso_timestamp(received_at),
            servers=project_orchestrator_servers(servers),
        )

    def update_for_new_prompt(
        self,
        *,
        text: str,
        received_at: datetime | str,
        servers: Iterable[Any],
    ) -> None:
        """Start a new work turn: replace `servers` snapshot in place and append prompt event."""
        self.servers = project_orchestrator_servers(servers)
        self.wait = None
        self.history.append(
            SubsequentPromptEvent(text=text, received_at=format_iso_timestamp(received_at))
        )

    def set_diagnostic(self, diagnostic: str) -> None:
        """Replace active diagnostic with the latest single diagnostic block."""
        self.active_diagnostic = _require_non_empty(diagnostic, "active_diagnostic")

    def clear_diagnostic(self) -> None:
        """Clear active diagnostic once an action is accepted for execution."""
        self.active_diagnostic = None

    def record_rejected_attempt(self, event: RejectedAttemptEvent, diagnostic: str) -> None:
        """Append rejected attempt to orchestrator history and replace active diagnostic."""
        self.history.append(event)
        self.set_diagnostic(diagnostic)

    def record_executed_action(
        self,
        event: ExecutedActionEvent | WaitResolutionEvent | DeliveredReplyEvent,
    ) -> None:
        """Append executed action / reply to orchestrator history and clear active diagnostic."""
        self.history.append(event)
        self.clear_diagnostic()


@dataclass
class LocalAgentRunState:
    """Isolated per-invocation subgraph state for one `delegate` (`run_id`, `parent_call_id`)."""

    thread_id: str
    run_id: str
    parent_call_id: str
    prompt: str
    server_projection: LocalAgentServerProjection
    server_tags: tuple[str, ...]
    server_id: str | None = None
    history: list[LocalAgentEvent] = field(default_factory=list)
    quotas: LocalAgentQuotas = field(default_factory=LocalAgentQuotas)
    active_diagnostic: str | None = None
    role: Literal["local_agent"] = "local_agent"

    def __post_init__(self) -> None:
        _require_non_empty(self.thread_id, "thread_id")
        _require_non_empty(self.run_id, "run_id")
        _require_non_empty(self.parent_call_id, "parent_call_id")
        _require_non_empty(self.prompt, "prompt")
        self.server_projection = project_local_agent_server(self.server_projection)
        self.server_tags = tuple(self.server_tags)

    @classmethod
    def new_run(
        cls,
        *,
        thread_id: str,
        run_id: str,
        parent_call_id: str,
        prompt: str,
        server_record: Any,
        server_tags: Iterable[str],
        server_id: str | None = None,
    ) -> LocalAgentRunState:
        """Create a completely fresh local_agent run with empty history and 20 read attempts."""
        return cls(
            thread_id=thread_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            prompt=prompt,
            server_projection=project_local_agent_server(server_record),
            server_tags=tuple(server_tags),
            server_id=server_id,
            history=[],
            quotas=LocalAgentQuotas(read_remaining=20),
            active_diagnostic=None,
        )

    def set_diagnostic(self, diagnostic: str) -> None:
        self.active_diagnostic = _require_non_empty(diagnostic, "active_diagnostic")

    def clear_diagnostic(self) -> None:
        self.active_diagnostic = None

    def record_rejected_attempt(self, event: RejectedAttemptEvent, diagnostic: str) -> None:
        self.history.append(event)
        self.set_diagnostic(diagnostic)

    def record_executed_action(self, event: ExecutedActionEvent) -> None:
        self.history.append(event)
        self.clear_diagnostic()


@dataclass
class AddGraphState:
    """In-memory LangGraph state for one server onboarding session (`thread_id`, ceiling 400 calls)."""

    thread_id: str
    preflight_status: PreflightStatus = "pending"
    admitted_form: InspectorFormProjection | None = None
    preflight_rejection_reason: str | None = None
    checklist: str = ""
    active_role: Literal["inspector", "curator"] = "inspector"
    inspector_history: list[InspectorEvent] = field(default_factory=list)
    inspector_quotas: InspectorQuotas = field(default_factory=InspectorQuotas)
    inspector_active_diagnostic: str | None = None
    artifact: InspectorArtifact | None = None
    others: tuple[CuratorOtherServerProjection, ...] = ()
    curator_history: list[CuratorEvent] = field(default_factory=list)
    curator_quotas: CuratorQuotas = field(default_factory=CuratorQuotas)
    curator_branch: CuratorBranch = "initial"
    curator_fields: dict[str, Any] | None = None
    current_card: CardFields | None = None
    curator_active_diagnostic: str | None = None
    consecutive_failures: ConsecutiveFailures = field(default_factory=ConsecutiveFailures)
    session_model_calls: int = 0
    wait: WaitState | None = None
    closed_reason: CloseReason | None = None
    mode: Literal["add"] = "add"
    model_call_limit: int = GRAPH_SPECS["add"].model_call_limit

    def __post_init__(self) -> None:
        _require_non_empty(self.thread_id, "thread_id")
        _require_non_negative(self.session_model_calls, "session_model_calls")
        if self.admitted_form is not None:
            self.admitted_form = project_inspector_form(self.admitted_form)
        if self.preflight_status == "admitted" and self.admitted_form is None:
            raise InvalidStateError("Admitted AddGraphState must include admitted_form")
        if self.preflight_status == "rejected" and self.admitted_form is not None:
            raise InvalidStateError("Rejected AddGraphState must not carry an admitted_form")
        if self.artifact is not None:
            self.artifact = project_inspector_artifact(self.artifact)
        self.others = project_curator_others(self.others)
        if self.wait is not None and not is_valid_wait_target(
            self.mode, self.wait.wait_kind, self.wait.wait_target_role
        ):
            raise InvalidRoleTransitionError(
                f"Wait {self.wait.wait_kind!r} for role {self.wait.wait_target_role!r} "
                f"is invalid in mode {self.mode!r}"
            )

    @classmethod
    def from_admitted_form(
        cls,
        *,
        thread_id: str,
        form: Any,
        checklist: str,
        others: Iterable[Any] = (),
    ) -> AddGraphState:
        """Create an admitted add-session state ready for the inspector's first turn."""
        return cls(
            thread_id=thread_id,
            preflight_status="admitted",
            admitted_form=project_inspector_form(form),
            checklist=checklist,
            active_role="inspector",
            others=project_curator_others(others),
        )

    @classmethod
    def from_rejected_form(
        cls,
        *,
        thread_id: str,
        reason: str,
    ) -> AddGraphState:
        """Create a preflight-rejected form snapshot (never eligible for model calls)."""
        return cls(
            thread_id=thread_id,
            preflight_status="rejected",
            admitted_form=None,
            preflight_rejection_reason=_require_non_empty(reason, "preflight_rejection_reason"),
        )

    @property
    def active_diagnostic(self) -> str | None:
        if self.active_role == "inspector":
            return self.inspector_active_diagnostic
        return self.curator_active_diagnostic

    def set_diagnostic(self, diagnostic: str) -> None:
        cleaned = _require_non_empty(diagnostic, "active_diagnostic")
        if self.active_role == "inspector":
            self.inspector_active_diagnostic = cleaned
        else:
            self.curator_active_diagnostic = cleaned

    def clear_diagnostic(self) -> None:
        if self.active_role == "inspector":
            self.inspector_active_diagnostic = None
        else:
            self.curator_active_diagnostic = None

    def handoff_to_curator(
        self,
        artifact: Any,
        *,
        others: Iterable[Any] | None = None,
    ) -> None:
        """Accept validated inspector `submit` artifact and transition cleanly to curator.

        Inspector's raw readings, dialog, thinking, and diagnostics stay isolated and never
        enter curator state.
        """
        if self.preflight_status != "admitted":
            raise InvalidStateError("Cannot hand off to curator without an admitted form")
        self.artifact = project_inspector_artifact(artifact)
        if others is not None:
            self.others = project_curator_others(others)
        self.inspector_active_diagnostic = None
        self.active_role = "curator"
        self.wait = None

    def set_current_card(self, confirmation: Mapping[str, Any]) -> CardFields:
        """Validate and store curator fields and current CardFields against immutable artifact."""
        if self.artifact is None:
            raise InvalidStateError("Cannot construct CardFields without an accepted artifact")
        card = CardFields.from_confirmation_and_artifact(confirmation, self.artifact)
        self.curator_fields = {
            "server-name": card.server_name,
            "short-desc": card.short_desc,
            "tags-short-desc": dict(card.tags_short_desc),
        }
        self.current_card = card
        return card

    def enter_after_third_card_remark(self) -> None:
        """Enter the post-3rd-card-remark branch where only `deny` and `confirmation` remain."""
        self.curator_branch = "after_third_card_remark"

    def record_inspector_rejected(self, event: RejectedAttemptEvent, diagnostic: str) -> None:
        self.inspector_history.append(event)
        self.inspector_active_diagnostic = _require_non_empty(diagnostic, "active_diagnostic")

    def record_inspector_executed(self, event: ExecutedActionEvent | WaitResolutionEvent) -> None:
        self.inspector_history.append(event)
        self.inspector_active_diagnostic = None

    def record_curator_rejected(self, event: RejectedAttemptEvent, diagnostic: str) -> None:
        self.curator_history.append(event)
        self.curator_active_diagnostic = _require_non_empty(diagnostic, "active_diagnostic")

    def record_curator_resolution(self, event: WaitResolutionEvent) -> None:
        self.curator_history.append(event)
        self.curator_active_diagnostic = None


__all__ = [
    "AddGraphState",
    "ConsecutiveFailures",
    "CuratorEvent",
    "CuratorQuotas",
    "DeliveredReplyEvent",
    "ExecutedActionEvent",
    "InspectorEvent",
    "InspectorQuotas",
    "LocalAgentEvent",
    "LocalAgentQuotas",
    "LocalAgentRunState",
    "OrchestratorEvent",
    "OrchestratorQuotas",
    "RejectedAttemptEvent",
    "RoleHistoryEvent",
    "SubsequentPromptEvent",
    "WaitResolutionEvent",
    "WaitState",
    "WorkGraphState",
]
