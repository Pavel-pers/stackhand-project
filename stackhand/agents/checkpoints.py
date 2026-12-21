"""Canonical pure JSON-native checkpoint serialization for StackHand LangGraph graphs.

Consolidates all checkpoint state, wait, card, artifact, consent, verified-install,
and role history event serialization across ``work_graph``, ``local_agent``, and
``add_graph`` into one strict-msgpack-safe module with zero graph cross-coupling.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal, cast

from .executor import PendingWaitCall
from .projections import (
    CardFields,
    InspectorArtifact,
    InspectorFormProjection,
    project_curator_other,
    project_inspector_artifact,
    project_inspector_form,
    project_local_agent_server,
    project_orchestrator_server,
)
from .state import (
    AddGraphState,
    ConsecutiveFailures,
    CuratorEvent,
    CuratorQuotas,
    DeliveredReplyEvent,
    ExecutedActionEvent,
    InspectorEvent,
    InspectorQuotas,
    LocalAgentEvent,
    LocalAgentQuotas,
    LocalAgentRunState,
    OrchestratorEvent,
    OrchestratorQuotas,
    RejectedAttemptEvent,
    RoleHistoryEvent,
    SubsequentPromptEvent,
    WaitResolutionEvent,
    WaitState,
    WorkGraphState,
)
from .types import (
    CloseReason,
    CuratorBranch,
    InvalidStateError,
    PreflightStatus,
    RoleName,
    WaitKind,
)

# ---------------------------------------------------------------------------
# Allowed History Event Kind Sets (Per Role / Graph)
# ---------------------------------------------------------------------------

ALL_HISTORY_EVENT_KINDS: frozenset[str] = frozenset(
    {
        "subsequent_prompt",
        "executed_action",
        "wait_resolution",
        "delivered_reply",
        "rejected_attempt",
    }
)
ORCHESTRATOR_EVENT_KINDS: frozenset[str] = ALL_HISTORY_EVENT_KINDS
LOCAL_AGENT_EVENT_KINDS: frozenset[str] = frozenset({"executed_action", "rejected_attempt"})
INSPECTOR_EVENT_KINDS: frozenset[str] = frozenset(
    {"executed_action", "wait_resolution", "rejected_attempt"}
)
CURATOR_EVENT_KINDS: frozenset[str] = frozenset({"wait_resolution", "rejected_attempt"})


# ---------------------------------------------------------------------------
# Shared Pure-Data Onboarding Checkpoint Value Objects (Zero SSH Secrets)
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
# Canonical Role History Event Serialization
# ---------------------------------------------------------------------------


def history_event_to_dict(
    event: RoleHistoryEvent,
    *,
    allowed_kinds: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Serialize any canonical ``RoleHistoryEvent`` into a pure JSON-native dict."""
    result: dict[str, Any]
    if isinstance(event, SubsequentPromptEvent):
        result = {
            "kind": "subsequent_prompt",
            "text": event.text,
            "received_at": event.received_at,
        }
    elif isinstance(event, ExecutedActionEvent):
        result = {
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
    elif isinstance(event, WaitResolutionEvent):
        result = {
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
    elif isinstance(event, DeliveredReplyEvent):
        result = {
            "kind": "delivered_reply",
            "action_name": event.action_name,
            "text": event.text,
            "thinking": event.thinking,
        }
    elif isinstance(event, RejectedAttemptEvent):
        result = {
            "kind": "rejected_attempt",
            "count": event.count,
            "name": event.name,
            "arguments": (
                deepcopy(dict(event.arguments)) if event.arguments is not None else None
            ),
            "thinking": event.thinking,
        }
    else:
        raise InvalidStateError(f"Unsupported history event type: {type(event).__name__}")

    if allowed_kinds is not None and result["kind"] not in allowed_kinds:
        raise InvalidStateError(
            f"History event kind {result['kind']!r} is not allowed for this role "
            f"(allowed={sorted(allowed_kinds)})"
        )
    return result


def history_event_from_dict(
    data: Mapping[str, Any],
    *,
    allowed_kinds: frozenset[str] | None = None,
) -> RoleHistoryEvent:
    """Reconstruct a canonical ``RoleHistoryEvent`` from a pure JSON-native dict."""
    kind = data.get("kind")
    if not isinstance(kind, str) or (allowed_kinds is not None and kind not in allowed_kinds):
        raise InvalidStateError(f"Unsupported serialized history event kind: {kind!r}")

    if kind == "subsequent_prompt":
        return SubsequentPromptEvent(
            text=str(data["text"]),
            received_at=str(data["received_at"]),
        )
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
    if kind == "delivered_reply":
        return DeliveredReplyEvent(
            action_name=cast(Literal["answer-user", "reject"], data["action_name"]),
            text=str(data["text"]),
            thinking=data.get("thinking"),
        )
    if kind == "rejected_attempt":
        args = data.get("arguments")
        return RejectedAttemptEvent(
            count=int(data["count"]),
            name=data.get("name"),
            arguments=deepcopy(dict(args)) if isinstance(args, Mapping) else None,
            thinking=data.get("thinking"),
        )
    raise InvalidStateError(f"Unsupported serialized history event kind: {kind!r}")


# ---------------------------------------------------------------------------
# Shared Wait / Card / Artifact / Consent / Verified Install Serialization
# ---------------------------------------------------------------------------


def wait_state_to_dict(wait: WaitState | None) -> dict[str, Any] | None:
    """Serialize ``WaitState`` into a pure JSON-native dict."""
    if wait is None:
        return None
    return {
        "wait_kind": wait.wait_kind,
        "wait_target_role": wait.wait_target_role,
        "wait_id": wait.wait_id,
        "wait_payload": deepcopy(dict(wait.wait_payload)),
    }


def wait_state_from_dict(data: Mapping[str, Any] | None) -> WaitState | None:
    """Reconstruct ``WaitState`` from a pure JSON-native dict."""
    if data is None:
        return None
    return WaitState(
        wait_kind=cast(WaitKind, data["wait_kind"]),
        wait_target_role=cast(RoleName, data["wait_target_role"]),
        wait_id=str(data["wait_id"]),
        wait_payload=deepcopy(dict(data.get("wait_payload", {}))),
    )


def inspector_artifact_to_dict(artifact: InspectorArtifact | None) -> dict[str, Any] | None:
    """Serialize ``InspectorArtifact`` into a pure JSON-native dict."""
    if artifact is None:
        return None
    data = artifact.to_wire_dict()
    data["artifact_version"] = artifact.artifact_version
    if artifact.submit_call_id is not None:
        data["submit_call_id"] = artifact.submit_call_id
    return data


def inspector_artifact_from_dict(data: Mapping[str, Any] | None) -> InspectorArtifact | None:
    """Reconstruct ``InspectorArtifact`` from a pure JSON-native dict."""
    if data is None:
        return None
    return project_inspector_artifact(data)


def card_fields_to_dict(card: CardFields | None) -> dict[str, Any] | None:
    """Serialize ``CardFields`` into a pure JSON-native dict."""
    if card is None:
        return None
    return card.to_wire_dict()


def card_fields_from_dict(data: Mapping[str, Any] | None) -> CardFields | None:
    """Reconstruct ``CardFields`` from a pure JSON-native dict."""
    if data is None:
        return None
    return CardFields(
        server_name=str(data["server-name"]),
        short_desc=str(data["short-desc"]),
        tags=tuple(str(t) for t in data["tags"]),
        tags_short_desc={str(k): str(v) for k, v in data["tags-short-desc"].items()},
    )


def pending_wait_call_to_dict(pending: PendingWaitCall | None) -> dict[str, Any] | None:
    """Serialize ``PendingWaitCall`` into a pure JSON-native dict."""
    if pending is None:
        return None
    data: dict[str, Any] = {
        "call_id": pending.call_id,
        "action_name": pending.action_name,
        "arguments": deepcopy(dict(pending.arguments)),
        "wait_kind": pending.wait_kind,
        "wait_target_role": pending.wait_target_role,
        "thinking": pending.thinking,
        "raw_ollama_tool_calls": (
            [deepcopy(item) for item in pending.raw_ollama_tool_calls]
            if pending.raw_ollama_tool_calls is not None
            else None
        ),
        "local_tool_call_ids": (
            dict(pending.local_tool_call_ids)
            if pending.local_tool_call_ids is not None
            else None
        ),
    }
    if pending.card is not None:
        data["card"] = pending.card.to_wire_dict()
    if pending.card_revision is not None:
        data["card_revision"] = pending.card_revision
    return data


def pending_wait_call_from_dict(data: Mapping[str, Any] | None) -> PendingWaitCall | None:
    """Reconstruct ``PendingWaitCall`` from a pure JSON-native dict."""
    if data is None:
        return None
    raw_calls = data.get("raw_ollama_tool_calls")
    local_ids = data.get("local_tool_call_ids")
    raw_card = data.get("card")
    card: CardFields | None = (
        card_fields_from_dict(raw_card) if isinstance(raw_card, Mapping) else None
    )
    raw_rev = data.get("card_revision")
    card_revision = int(raw_rev) if type(raw_rev) is int else None
    return PendingWaitCall(
        call_id=str(data["call_id"]),
        action_name=cast(Literal["ask-user", "QA", "confirmation"], data["action_name"]),
        arguments=deepcopy(dict(data["arguments"])),
        wait_kind=cast(WaitKind, data["wait_kind"]),
        wait_target_role=cast(RoleName, data["wait_target_role"]),
        thinking=data.get("thinking"),
        raw_ollama_tool_calls=(
            tuple(deepcopy(item) for item in raw_calls) if raw_calls is not None else None
        ),
        local_tool_call_ids=dict(local_ids) if local_ids is not None else None,
        card=card,
        card_revision=card_revision,
    )


def consent_payload_to_dict(payload: AddConsentPayload | None) -> dict[str, Any] | None:
    """Serialize ``AddConsentPayload`` into a pure JSON-native dict."""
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
    """Reconstruct ``AddConsentPayload`` from a pure JSON-native dict."""
    if data is None:
        return None
    card = card_fields_from_dict(data["card"])
    artifact = inspector_artifact_from_dict(data["artifact"])
    assert card is not None and artifact is not None
    raw_pf = data.get("preflight_operation_id")
    return AddConsentPayload(
        session_id=str(data["session_id"]),
        operation_id=str(data["operation_id"]),
        preflight_operation_id=(
            str(raw_pf).strip() if isinstance(raw_pf, str) and raw_pf.strip() else None
        ),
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
    """Serialize ``VerifiedInstallHandoff`` into a pure JSON-native dict."""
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
    """Reconstruct ``VerifiedInstallHandoff`` from a pure JSON-native dict."""
    if data is None:
        return None
    raw_applied = data.get("applied", ())
    applied = (
        tuple(str(step) for step in raw_applied)
        if isinstance(raw_applied, Sequence) and not isinstance(raw_applied, (str, bytes))
        else ()
    )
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


# ---------------------------------------------------------------------------
# Graph Domain State Serialization (Work, Local Agent, Add)
# ---------------------------------------------------------------------------


def work_state_to_dict(state: WorkGraphState) -> dict[str, Any]:
    """Serialize ``WorkGraphState`` into a pure JSON-native dict safe for LangGraph checkpointers."""
    return {
        "thread_id": state.thread_id,
        "initial_prompt": state.initial_prompt,
        "initial_prompt_received_at": state.initial_prompt_received_at,
        "servers": [s.to_wire_dict() for s in state.servers],
        "history": [
            history_event_to_dict(ev, allowed_kinds=ORCHESTRATOR_EVENT_KINDS)
            for ev in state.history
        ],
        "quotas": {
            "delegate_remaining": state.quotas.delegate_remaining,
            "ask_user_remaining": state.quotas.ask_user_remaining,
            "final_reply_remaining": state.quotas.final_reply_remaining,
            "delivered_final_replies": state.quotas.delivered_final_replies,
        },
        "consecutive_failures": {
            "consecutive_invalid": state.consecutive_failures.consecutive_invalid,
            "consecutive_quota_refusal": state.consecutive_failures.consecutive_quota_refusal,
        },
        "session_model_calls": state.session_model_calls,
        "wait": wait_state_to_dict(state.wait),
        "active_diagnostic": state.active_diagnostic,
        "closed_reason": state.closed_reason,
        "model_call_limit": state.model_call_limit,
    }


def work_state_from_dict(data: Mapping[str, Any]) -> WorkGraphState:
    """Reconstruct ``WorkGraphState`` losslessly from a pure JSON-native dict."""
    q = data["quotas"]
    cf = data["consecutive_failures"]
    return WorkGraphState(
        thread_id=str(data["thread_id"]),
        initial_prompt=str(data["initial_prompt"]),
        initial_prompt_received_at=str(data["initial_prompt_received_at"]),
        servers=tuple(project_orchestrator_server(item) for item in data.get("servers", ())),
        history=[
            cast(
                OrchestratorEvent,
                history_event_from_dict(ev, allowed_kinds=ORCHESTRATOR_EVENT_KINDS),
            )
            for ev in data.get("history", ())
        ],
        quotas=OrchestratorQuotas(
            delegate_remaining=int(q["delegate_remaining"]),
            ask_user_remaining=int(q["ask_user_remaining"]),
            final_reply_remaining=int(q["final_reply_remaining"]),
            delivered_final_replies=int(q["delivered_final_replies"]),
        ),
        consecutive_failures=ConsecutiveFailures(
            consecutive_invalid=int(cf["consecutive_invalid"]),
            consecutive_quota_refusal=int(cf["consecutive_quota_refusal"]),
        ),
        session_model_calls=int(data.get("session_model_calls", 0)),
        wait=wait_state_from_dict(data.get("wait")),
        active_diagnostic=data.get("active_diagnostic"),
        closed_reason=cast(CloseReason | None, data.get("closed_reason")),
        model_call_limit=int(data.get("model_call_limit", 100)),
    )


def local_agent_state_to_dict(state: LocalAgentRunState) -> dict[str, Any]:
    """Serialize ``LocalAgentRunState`` into a pure JSON-native dict safe for LangGraph checkpointers."""
    return {
        "thread_id": state.thread_id,
        "run_id": state.run_id,
        "parent_call_id": state.parent_call_id,
        "prompt": state.prompt,
        "server_projection": state.server_projection.to_wire_dict(),
        "server_tags": list(state.server_tags),
        "server_id": state.server_id,
        "history": [
            history_event_to_dict(ev, allowed_kinds=LOCAL_AGENT_EVENT_KINDS)
            for ev in state.history
        ],
        "read_remaining": state.quotas.read_remaining,
        "active_diagnostic": state.active_diagnostic,
    }


def local_agent_state_from_dict(data: Mapping[str, Any]) -> LocalAgentRunState:
    """Reconstruct ``LocalAgentRunState`` losslessly from a pure JSON-native dict."""
    return LocalAgentRunState(
        thread_id=str(data["thread_id"]),
        run_id=str(data["run_id"]),
        parent_call_id=str(data["parent_call_id"]),
        prompt=str(data["prompt"]),
        server_projection=project_local_agent_server(data["server_projection"]),
        server_tags=tuple(str(t) for t in data.get("server_tags", ())),
        server_id=data.get("server_id"),
        history=[
            cast(
                LocalAgentEvent,
                history_event_from_dict(ev, allowed_kinds=LOCAL_AGENT_EVENT_KINDS),
            )
            for ev in data.get("history", ())
        ],
        quotas=LocalAgentQuotas(read_remaining=int(data.get("read_remaining", 20))),
        active_diagnostic=data.get("active_diagnostic"),
    )


def add_state_to_dict(state: AddGraphState) -> dict[str, Any]:
    """Serialize ``AddGraphState`` into a pure JSON-native dict safe for LangGraph checkpointers."""
    return {
        "thread_id": state.thread_id,
        "preflight_status": state.preflight_status,
        "admitted_form": (
            state.admitted_form.to_wire_dict() if state.admitted_form is not None else None
        ),
        "preflight_rejection_reason": state.preflight_rejection_reason,
        "checklist": state.checklist,
        "active_role": state.active_role,
        "inspector_history": [
            history_event_to_dict(ev, allowed_kinds=INSPECTOR_EVENT_KINDS)
            for ev in state.inspector_history
        ],
        "inspector_quotas": {
            "read_remaining": state.inspector_quotas.read_remaining,
            "ask_user_remaining": state.inspector_quotas.ask_user_remaining,
        },
        "inspector_active_diagnostic": state.inspector_active_diagnostic,
        "artifact": inspector_artifact_to_dict(state.artifact),
        "others": [other.to_wire_dict() for other in state.others],
        "curator_history": [
            history_event_to_dict(ev, allowed_kinds=CURATOR_EVENT_KINDS)
            for ev in state.curator_history
        ],
        "curator_quotas": {
            "qa_remaining": state.curator_quotas.qa_remaining,
            "confirmation_remaining": state.curator_quotas.confirmation_remaining,
            "shown_cards": state.curator_quotas.shown_cards,
        },
        "curator_branch": state.curator_branch,
        "curator_fields": (
            deepcopy(state.curator_fields) if state.curator_fields is not None else None
        ),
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
            cast(
                InspectorEvent,
                history_event_from_dict(ev, allowed_kinds=INSPECTOR_EVENT_KINDS),
            )
            for ev in data.get("inspector_history", ())
        ],
        inspector_quotas=InspectorQuotas(
            read_remaining=int(iq["read_remaining"]),
            ask_user_remaining=int(iq["ask_user_remaining"]),
        ),
        inspector_active_diagnostic=data.get("inspector_active_diagnostic"),
        artifact=(
            inspector_artifact_from_dict(raw_artifact)
            if isinstance(raw_artifact, Mapping)
            else None
        ),
        others=tuple(project_curator_other(item) for item in data.get("others", ())),
        curator_history=[
            cast(
                CuratorEvent,
                history_event_from_dict(ev, allowed_kinds=CURATOR_EVENT_KINDS),
            )
            for ev in data.get("curator_history", ())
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


__all__ = [
    "ALL_HISTORY_EVENT_KINDS",
    "CURATOR_EVENT_KINDS",
    "INSPECTOR_EVENT_KINDS",
    "LOCAL_AGENT_EVENT_KINDS",
    "ORCHESTRATOR_EVENT_KINDS",
    "AddConsentPayload",
    "VerifiedInstallHandoff",
    "add_state_from_dict",
    "add_state_to_dict",
    "card_fields_from_dict",
    "card_fields_to_dict",
    "consent_payload_from_dict",
    "consent_payload_to_dict",
    "history_event_from_dict",
    "history_event_to_dict",
    "inspector_artifact_from_dict",
    "inspector_artifact_to_dict",
    "local_agent_state_from_dict",
    "local_agent_state_to_dict",
    "pending_wait_call_from_dict",
    "pending_wait_call_to_dict",
    "verified_install_from_dict",
    "verified_install_to_dict",
    "wait_state_from_dict",
    "wait_state_to_dict",
    "work_state_from_dict",
    "work_state_to_dict",
]
