"""Internal top-level LangGraph node functions for the `add_graph` pre-install lifecycle.

Houses the 9 non-install nodes (`init_session`, `inspector_turn`, `handoff_to_curator`,
`curator_turn`, `verify_manifest_rights`, `prepare_wait`, `wait_question`, `wait_card`,
`handle_consent`) as top-level functions taking `deps` explicitly — eliminating the
3,454-LOC nested closure in `build_add_graph`.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import TYPE_CHECKING, Any, Literal, cast

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from stackhand.app.journal import INTERNAL_ERROR_USER_MESSAGE, JournalStorageError
from stackhand.handles import HandleError, HostRuntimeContext, TransportFailure

from ._add_install import (
    CARD_DECLINED_USER_MESSAGE,
    CONSENT_HANDOFF_A05_MESSAGE,
    FATAL_INSPECTION_INFRA_SUBCODES,
    _assert_no_secret_keys_in_state,
    _closed_add_update,
    _extract_raw_ssh_key,
    _extract_runtime,
    _extract_thread_id,
    _non_empty_str,
    _record_closed_reason_write,
    _resolve_admitted_form_and_op,
    _resolve_host_reader_and_context,
    _resolve_install_operation_id,
    _resolve_journal,
    _resolve_parent_context,
    _resolve_preflight_operation_id,
    _resolve_server_repo,
    _resolve_sinks_and_observer,
    _resolve_transport_credentials,
    _safe_journal_add_step,
    _scrub_secret_text,
    build_card_consent_text,
    supported_manifest_tags,
)
from .checkpoints import (
    AddConsentPayload,
    add_state_from_dict,
    add_state_to_dict,
    consent_payload_to_dict,
    pending_wait_call_from_dict,
    pending_wait_call_to_dict,
    wait_state_from_dict,
    wait_state_to_dict,
)
from .executor import (
    ActionExecutionRequest,
    HandleExecutionOutput,
    PendingWaitCall,
    TurnMetadata,
    apply_wait_resolution,
)
from .handle_dispatch import InspectorHandleDispatcher
from .observability import (
    collect_ssh_attempts_compat,
    emit_ssh_attempts_to_sink,
    is_replay_sentinel_credentials,
)
from .projections import project_curator_others
from .runtime import (
    DENY_CLOSE_MESSAGE,
    INSPECTION_ACCESS_LOST_MESSAGE,
    execute_role_turn,
    technical_message_for_close,
)
from .state import AddGraphState, WaitState
from .types import CloseReason, FormNotAdmittedError, InvalidStateError, RoleName

if TYPE_CHECKING:
    from .add_graph import AddGraphDeps, AddLangGraphState, AddRoute, ConsentHandoffResult


async def init_session(
    state: AddLangGraphState,
    config: RunnableConfig,
    *,
    deps: AddGraphDeps,
) -> dict[str, Any]:
    """Validate preflight admission gate and initialize JSON-native onboarding state."""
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
    *,
    deps: AddGraphDeps,
    handle_dispatcher: InspectorHandleDispatcher,
) -> dict[str, Any]:
    """Execute one inspector role turn (`insp.*` handle reads, `ask-user`, or `submit`)."""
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
            _record_closed_reason_write(
                turn_sink,
                session_id=add_state.thread_id,
                role="inspector",
                turn_id=turn_id,
                call_id=decision.call_id,
                close_reason="inspection_access_lost",
                transition_reason="inspection_access_lost",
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

    raise InvalidStateError(f"Unexpected inspector DispatchDecision.kind: {decision.kind!r}")


async def handoff_to_curator(
    state: AddLangGraphState,
    config: RunnableConfig,
    *,
    deps: AddGraphDeps,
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
    *,
    deps: AddGraphDeps,
) -> dict[str, Any]:
    """Execute one curator role turn (`QA`, `confirmation`, `deny`, or `last_card`)."""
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
    *,
    deps: AddGraphDeps,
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
            _record_closed_reason_write(
                turn_sink,
                session_id=add_state.thread_id,
                role="curator",
                turn_id=last_turn_id,
                call_id=pending_call.call_id,
                close_reason="inspection_access_lost",
                transition_reason="recheck_install_rights_access_lost",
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
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=last_turn_id,
            call_id=pending_call.call_id,
            close_reason="deny",
            transition_reason="recheck_install_rights_denied",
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
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=last_turn_id,
            call_id=pending_call.call_id,
            close_reason="internal_error",
            transition_reason="recheck_install_rights_error",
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
    *,
    deps: AddGraphDeps,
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
    *,
    deps: AddGraphDeps,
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
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role=prepared.wait_target_role,
            turn_id=state.get("last_turn_id") or prepared.wait_id,
            wait_id=prepared.wait_id,
            close_reason="stopped",
            transition_reason="user_stop",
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
    *,
    deps: AddGraphDeps,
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
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=state.get("last_turn_id") or prepared.wait_id,
            wait_id=prepared.wait_id,
            close_reason="stopped",
            transition_reason="user_stop",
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
        _record_closed_reason_write(
            turn_sink,
            session_id=add_state.thread_id,
            role="curator",
            turn_id=state.get("last_turn_id") or prepared.wait_id,
            wait_id=prepared.wait_id,
            close_reason="deny",
            transition_reason="card_decline",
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
    *,
    deps: AddGraphDeps,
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
