"""A01. Declarative specification of graphs, roles, quotas, transitions, waits, and history boundaries.

Used directly by A-02..A-07 (context assembly, tool dispatch, graphs), U03 (mapping allowed
user inputs onto open graph waits), and E03 (isolation checks across sessions, runs, and roles).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from .types import (
    CloseReason,
    CuratorBranch,
    GraphMode,
    HistoryScope,
    InvalidRoleTransitionError,
    RoleName,
    UserInputKind,
    WaitKind,
)

QuotaExhaustionPolicy = Literal[
    "normal_refusal",
    "question_limit",
    "answer_limit",
    "last_card",
]


@dataclass(frozen=True)
class QuotaSpec:
    """Quota definition for an action or action group belonging to one role."""

    key: str
    limit: int
    actions: tuple[str, ...]
    exhaustion: QuotaExhaustionPolicy
    tracks_delivered_separately: bool = False
    applies_to_handles: bool = False


@dataclass(frozen=True)
class TransitionSpec:
    """Declarative graph transition triggered by a role action or user card decision."""

    trigger: str
    next_step: str
    opens_wait: WaitKind | None = None
    closes_session: bool = False
    returns_to_role: RoleName | None = None


@dataclass(frozen=True)
class HistoryBoundarySpec:
    """Explicit isolation and lifecycle boundary of one role's history (for A02 and E03)."""

    role: RoleName
    scope: HistoryScope
    thread_scoped: bool
    run_scoped: bool
    resets_on_new_chat: bool
    resets_on_new_delegation: bool
    isolates_thinking: bool
    excludes_other_roles: bool
    excludes_closed_chats: bool


@dataclass(frozen=True)
class RoleSpec:
    """Complete A01 contract for one of the four Stackhand agent roles."""

    role: RoleName
    graph: GraphMode
    history_scope: HistoryScope
    history_boundary: HistoryBoundarySpec
    allowed_inputs: tuple[str, ...]
    projection_fields: tuple[str, ...]
    excluded_data: tuple[str, ...]
    role_actions: tuple[str, ...]
    branch_actions: Mapping[str, tuple[str, ...]]
    uses_handle_catalog: bool
    handle_family: Literal["working", "inspection"] | None
    quotas: tuple[QuotaSpec, ...]
    limit_prompt_keys: tuple[str, ...]
    wait_kinds: tuple[WaitKind, ...]
    transitions: tuple[TransitionSpec, ...]
    can_install_toolkit: bool = False
    can_write_server: bool = False

    def quota_for_key(self, key: str) -> QuotaSpec:
        for spec in self.quotas:
            if spec.key == key:
                return spec
        raise KeyError(f"Role {self.role!r} has no quota key {key!r}")


@dataclass(frozen=True)
class GraphSpec:
    """Complete A01 contract for one of the two user journeys (`work` vs `add`)."""

    mode: GraphMode
    entry_step: Literal["orchestrator", "preflight"]
    entry_role: RoleName
    requires_preflight: bool
    reachable_roles: tuple[RoleName, ...]
    model_call_limit: int
    can_install_toolkit: bool
    can_write_server: bool
    reachable_close_reasons: tuple[CloseReason, ...]


GRAPH_SPECS: Mapping[GraphMode, GraphSpec] = MappingProxyType(
    {
        "work": GraphSpec(
            mode="work",
            entry_step="orchestrator",
            entry_role="orchestrator",
            requires_preflight=False,
            reachable_roles=("orchestrator", "local_agent"),
            model_call_limit=100,
            can_install_toolkit=False,
            can_write_server=False,
            reachable_close_reasons=(
                "answer_limit",
                "question_limit",
                "tool_limit",
                "model_limit",
                "stopped",
                "new_chat",
                "internal_error",
            ),
        ),
        "add": GraphSpec(
            mode="add",
            entry_step="preflight",
            entry_role="inspector",
            requires_preflight=True,
            reachable_roles=("inspector", "curator"),
            model_call_limit=400,
            can_install_toolkit=True,
            can_write_server=True,
            reachable_close_reasons=(
                "added",
                "deny",
                "last_card",
                "install_failed",
                "inspection_access_lost",
                "tool_limit",
                "model_limit",
                "stopped",
                "new_chat",
                "internal_error",
            ),
        ),
    }
)


HISTORY_BOUNDARIES: Mapping[RoleName, HistoryBoundarySpec] = MappingProxyType(
    {
        "orchestrator": HistoryBoundarySpec(
            role="orchestrator",
            scope="session",
            thread_scoped=True,
            run_scoped=False,
            resets_on_new_chat=True,
            resets_on_new_delegation=False,
            isolates_thinking=True,
            excludes_other_roles=True,
            excludes_closed_chats=True,
        ),
        "local_agent": HistoryBoundarySpec(
            role="local_agent",
            scope="run",
            thread_scoped=True,
            run_scoped=True,
            resets_on_new_chat=True,
            resets_on_new_delegation=True,
            isolates_thinking=True,
            excludes_other_roles=True,
            excludes_closed_chats=True,
        ),
        "inspector": HistoryBoundarySpec(
            role="inspector",
            scope="inspection",
            thread_scoped=True,
            run_scoped=False,
            resets_on_new_chat=True,
            resets_on_new_delegation=False,
            isolates_thinking=True,
            excludes_other_roles=True,
            excludes_closed_chats=True,
        ),
        "curator": HistoryBoundarySpec(
            role="curator",
            scope="curation",
            thread_scoped=True,
            run_scoped=False,
            resets_on_new_chat=True,
            resets_on_new_delegation=False,
            isolates_thinking=True,
            excludes_other_roles=True,
            excludes_closed_chats=True,
        ),
    }
)


ROLE_SPECS: Mapping[RoleName, RoleSpec] = MappingProxyType(
    {
        "orchestrator": RoleSpec(
            role="orchestrator",
            graph="work",
            history_scope="session",
            history_boundary=HISTORY_BOUNDARIES["orchestrator"],
            allowed_inputs=(
                "prompt",
                "servers_brief_projection",
                "own_history",
                "delegate_results",
                "own_thinking",
            ),
            projection_fields=(
                "server-name",
                "ip",
                "user",
                "tags",
                "short-desc",
                "tags-short-desc",
            ),
            excluded_data=(
                "full-desc",
                "tags-full-desc",
                "conn-ssh-key",
                "ssh_key",
                "inspection_date",
                "local_agent_readings",
                "local_agent_thinking",
                "closed_chats",
                "technical_journal",
            ),
            role_actions=("delegate", "ask-user", "answer-user", "reject"),
            branch_actions=MappingProxyType(
                {"default": ("delegate", "ask-user", "answer-user", "reject")}
            ),
            uses_handle_catalog=False,
            handle_family=None,
            quotas=(
                QuotaSpec(
                    key="delegate",
                    limit=15,
                    actions=("delegate",),
                    exhaustion="normal_refusal",
                ),
                QuotaSpec(
                    key="ask-user",
                    limit=7,
                    actions=("ask-user",),
                    exhaustion="question_limit",
                ),
                QuotaSpec(
                    key="answer-user+reject",
                    limit=3,
                    actions=("answer-user", "reject"),
                    exhaustion="answer_limit",
                    tracks_delivered_separately=True,
                ),
            ),
            limit_prompt_keys=("delegate", "ask-user", "answer-user+reject"),
            wait_kinds=("prompt", "question"),
            transitions=(
                TransitionSpec(
                    trigger="delegate",
                    next_step="local_agent_subgraph_or_infra",
                    returns_to_role="orchestrator",
                ),
                TransitionSpec(
                    trigger="ask-user",
                    next_step="wait_question",
                    opens_wait="question",
                    returns_to_role="orchestrator",
                ),
                TransitionSpec(
                    trigger="answer-user",
                    next_step="wait_prompt_or_answer_limit",
                    opens_wait="prompt",
                    closes_session=True,
                    returns_to_role="orchestrator",
                ),
                TransitionSpec(
                    trigger="reject",
                    next_step="wait_prompt_or_answer_limit",
                    opens_wait="prompt",
                    closes_session=True,
                    returns_to_role="orchestrator",
                ),
            ),
        ),
        "local_agent": RoleSpec(
            role="local_agent",
            graph="work",
            history_scope="run",
            history_boundary=HISTORY_BOUNDARIES["local_agent"],
            allowed_inputs=(
                "delegation_prompt",
                "server_full_projection",
                "own_run_history",
                "handle_results",
                "own_run_thinking",
            ),
            projection_fields=("full-desc", "tags-full-desc"),
            excluded_data=(
                "server-name",
                "short-desc",
                "tags-short-desc",
                "ip",
                "user",
                "conn-ssh-key",
                "ssh_key",
                "inspection_date",
                "other_servers",
                "previous_runs",
                "orchestrator_history",
                "closed_chats",
                "technical_journal",
            ),
            role_actions=("answer", "escalate"),
            branch_actions=MappingProxyType({"default": ("answer", "escalate")}),
            uses_handle_catalog=True,
            handle_family="working",
            quotas=(
                QuotaSpec(
                    key="read",
                    limit=20,
                    actions=(),
                    exhaustion="normal_refusal",
                    applies_to_handles=True,
                ),
            ),
            limit_prompt_keys=("read",),
            wait_kinds=(),
            transitions=(
                TransitionSpec(
                    trigger="<working_handle>",
                    next_step="execute_working_handle",
                    returns_to_role="local_agent",
                ),
                TransitionSpec(
                    trigger="answer",
                    next_step="return_to_orchestrator",
                    returns_to_role="orchestrator",
                ),
                TransitionSpec(
                    trigger="escalate",
                    next_step="return_to_orchestrator",
                    returns_to_role="orchestrator",
                ),
            ),
        ),
        "inspector": RoleSpec(
            role="inspector",
            graph="add",
            history_scope="inspection",
            history_boundary=HISTORY_BOUNDARIES["inspector"],
            allowed_inputs=(
                "admitted_form_projection",
                "inspection_checklist",
                "own_history",
                "handle_results",
                "own_thinking",
            ),
            projection_fields=("conn-ip", "conn-user", "description"),
            excluded_data=(
                "conn-ssh-key",
                "ssh_key",
                "existing_servers",
                "curator_history",
                "closed_chats",
                "technical_journal",
            ),
            role_actions=("ask-user", "submit"),
            branch_actions=MappingProxyType({"default": ("ask-user", "submit")}),
            uses_handle_catalog=True,
            handle_family="inspection",
            quotas=(
                QuotaSpec(
                    key="read",
                    limit=40,
                    actions=(),
                    exhaustion="normal_refusal",
                    applies_to_handles=True,
                ),
                QuotaSpec(
                    key="ask-user",
                    limit=10,
                    actions=("ask-user",),
                    exhaustion="normal_refusal",
                ),
            ),
            limit_prompt_keys=("read", "ask-user"),
            wait_kinds=("question",),
            transitions=(
                TransitionSpec(
                    trigger="<inspection_handle>",
                    next_step="execute_inspection_handle",
                    returns_to_role="inspector",
                ),
                TransitionSpec(
                    trigger="ask-user",
                    next_step="wait_question",
                    opens_wait="question",
                    returns_to_role="inspector",
                ),
                TransitionSpec(
                    trigger="submit",
                    next_step="curator",
                    returns_to_role="curator",
                ),
            ),
        ),
        "curator": RoleSpec(
            role="curator",
            graph="add",
            history_scope="curation",
            history_boundary=HISTORY_BOUNDARIES["curator"],
            allowed_inputs=(
                "inspector_artifact",
                "others_brief_projection",
                "own_history",
                "card_remarks",
                "own_thinking",
            ),
            projection_fields=(
                "artifact.full-desc",
                "artifact.tags",
                "artifact.tags-full-desc",
                "others.server-name",
                "others.tags",
                "others.short-desc",
            ),
            excluded_data=(
                "conn-ip",
                "conn-user",
                "conn-ssh-key",
                "ssh_key",
                "inspector_readings",
                "inspector_dialog",
                "inspector_thinking",
                "others_full_desc",
                "others_tags_full_desc",
                "others_tags_short_desc",
                "closed_chats",
                "technical_journal",
            ),
            role_actions=("QA", "confirmation", "deny"),
            branch_actions=MappingProxyType(
                {
                    "initial": ("QA", "confirmation", "deny"),
                    "after_third_card_remark": ("confirmation", "deny"),
                }
            ),
            uses_handle_catalog=False,
            handle_family=None,
            quotas=(
                QuotaSpec(
                    key="QA",
                    limit=5,
                    actions=("QA",),
                    exhaustion="normal_refusal",
                ),
                QuotaSpec(
                    key="confirmation",
                    limit=3,
                    actions=("confirmation",),
                    exhaustion="last_card",
                    tracks_delivered_separately=True,
                ),
            ),
            limit_prompt_keys=("QA", "confirmation"),
            wait_kinds=("question", "card"),
            transitions=(
                TransitionSpec(
                    trigger="QA",
                    next_step="wait_question",
                    opens_wait="question",
                    returns_to_role="curator",
                ),
                TransitionSpec(
                    trigger="confirmation",
                    next_step="wait_card_or_last_card",
                    opens_wait="card",
                    closes_session=True,
                    returns_to_role="curator",
                ),
                TransitionSpec(
                    trigger="deny",
                    next_step="close_deny",
                    closes_session=True,
                ),
                TransitionSpec(
                    trigger="confirm",
                    next_step="install_toolkit_then_save",
                    closes_session=True,
                ),
                TransitionSpec(
                    trigger="decline",
                    next_step="close_deny",
                    closes_session=True,
                ),
            ),
        ),
    }
)


WAIT_ALLOWED_INPUTS: Mapping[WaitKind, tuple[UserInputKind, ...]] = MappingProxyType(
    {
        "prompt": ("prompt", "stop"),
        "question": ("reply", "stop"),
        "card": ("confirm", "decline", "remark", "stop"),
    }
)

WAIT_VALID_TARGETS: Mapping[WaitKind, tuple[tuple[GraphMode, RoleName], ...]] = MappingProxyType(
    {
        "prompt": (("work", "orchestrator"),),
        "question": (("work", "orchestrator"), ("add", "inspector"), ("add", "curator")),
        "card": (("add", "curator"),),
    }
)


def get_graph_spec(mode: GraphMode) -> GraphSpec:
    """Return the A01 graph contract for `work` or `add`."""
    try:
        return GRAPH_SPECS[mode]
    except KeyError as exc:
        raise InvalidRoleTransitionError(f"Unknown graph mode: {mode!r}") from exc


def get_role_spec(role: RoleName) -> RoleSpec:
    """Return the A01 role contract for one of the four roles."""
    try:
        return ROLE_SPECS[role]
    except KeyError as exc:
        raise InvalidRoleTransitionError(f"Unknown role: {role!r}") from exc


def allowed_actions_for_role(
    role: RoleName,
    *,
    curator_branch: CuratorBranch = "initial",
) -> tuple[str, ...]:
    """Return the ordered role-level action names permitted by role and graph branch.

    Note: numeric quota exhaustion does NOT remove actions from this list; only graph branch
    rules (curator `after_third_card_remark` removing `QA`) narrow the role action catalog.
    """
    spec = get_role_spec(role)
    if role == "curator":
        if curator_branch not in spec.branch_actions:
            raise InvalidRoleTransitionError(f"Unknown curator branch: {curator_branch!r}")
        return spec.branch_actions[curator_branch]
    return spec.role_actions


def allowed_inputs_for_wait(
    wait_kind: WaitKind | None,
    *,
    can_stop: bool = True,
) -> tuple[UserInputKind, ...]:
    """Return user input kinds allowed by U03 for a given open wait state and `can_stop` flag."""
    if wait_kind is None:
        return ("stop",) if can_stop else ()
    try:
        allowed = WAIT_ALLOWED_INPUTS[wait_kind]
    except KeyError as exc:
        raise InvalidRoleTransitionError(f"Unknown wait kind: {wait_kind!r}") from exc
    if can_stop:
        return allowed
    return tuple(kind for kind in allowed if kind != "stop")


def is_valid_wait_target(
    mode: GraphMode,
    wait_kind: WaitKind,
    target_role: RoleName,
) -> bool:
    """Verify whether `(mode, wait_kind, target_role)` is a legal A01 wait combination."""
    if mode not in GRAPH_SPECS or wait_kind not in WAIT_VALID_TARGETS:
        return False
    return (mode, target_role) in WAIT_VALID_TARGETS[wait_kind]


def role_history_boundary(role: RoleName) -> HistoryBoundarySpec:
    """Return the explicit history boundary spec for E03 isolation checks and A02 assembly."""
    return get_role_spec(role).history_boundary


__all__ = [
    "GRAPH_SPECS",
    "HISTORY_BOUNDARIES",
    "ROLE_SPECS",
    "WAIT_ALLOWED_INPUTS",
    "WAIT_VALID_TARGETS",
    "GraphSpec",
    "HistoryBoundarySpec",
    "QuotaExhaustionPolicy",
    "QuotaSpec",
    "RoleSpec",
    "TransitionSpec",
    "allowed_actions_for_role",
    "allowed_inputs_for_wait",
    "get_graph_spec",
    "get_role_spec",
    "is_valid_wait_target",
    "role_history_boundary",
]
