"""Wave 3 Group A unit & compiled-graph tests for AG-06, AG-05, AG-07, and AG-01.

Runs 100% offline with zero local TCP socket binding so every extracted module,
re-export contract, AST boundary, handle-dispatch pipeline branch, sink-composition
invariant, and decomposed `add_graph` (`_add_nodes.py` + `_add_install.py`) path
is verified deterministically in sandboxed and unsandboxed environments alike.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import SecretStr

import stackhand.agents.add_graph as add_graph_mod
import stackhand.agents.checkpoints as checkpoints_mod
import stackhand.agents.handle_dispatch as handle_dispatch_mod
import stackhand.agents.local_agent as local_agent_mod
import stackhand.agents.work_graph as work_graph_mod
from stackhand.agents import (
    ActionExecutionRequest,
    AddConsentPayload,
    AddGraphDeps,
    AddGraphState,
    CardFields,
    CompositeAgentRunSink,
    CompositeDispatchEventSink,
    CompositeRoleTurnEventSink,
    CompositeTurnObserver,
    DeliveredReplyEvent,
    ExecutedActionEvent,
    FixtureHandleOverride,
    InMemoryAgentRunSink,
    InMemoryDispatchEventSink,
    InMemoryRoleTurnEventSink,
    InspectorArtifact,
    InspectorHandleDispatcher,
    InvalidStateError,
    JournalStoreAgentRunSink,
    JournalStoreDispatchSink,
    JournalStoreRoleTurnEventSink,
    LocalAgentRunState,
    LocalHandleDispatcher,
    PendingWaitCall,
    RejectedAttemptEvent,
    ReplayHandleError,
    RoleHistoryEvent,
    SubsequentPromptEvent,
    VerifiedInstallHandoff,
    WaitResolutionEvent,
    WaitState,
    WorkGraphState,
    build_add_graph,
    compile_add_graph,
    compose_agent_run_sinks,
    compose_dispatch_sinks,
    compose_turn_event_sinks,
    compose_turn_observers,
    is_replay_propagating_exception,
    project_inspector_form,
    project_orchestrator_servers,
)
from stackhand.agents.checkpoints import (
    CURATOR_EVENT_KINDS,
    INSPECTOR_EVENT_KINDS,
    LOCAL_AGENT_EVENT_KINDS,
    ORCHESTRATOR_EVENT_KINDS,
    add_state_from_dict,
    add_state_to_dict,
    card_fields_from_dict,
    card_fields_to_dict,
    consent_payload_from_dict,
    consent_payload_to_dict,
    history_event_from_dict,
    history_event_to_dict,
    inspector_artifact_from_dict,
    inspector_artifact_to_dict,
    local_agent_state_from_dict,
    local_agent_state_to_dict,
    pending_wait_call_from_dict,
    pending_wait_call_to_dict,
    verified_install_from_dict,
    verified_install_to_dict,
    wait_state_from_dict,
    wait_state_to_dict,
    work_state_from_dict,
    work_state_to_dict,
)
from stackhand.agents.handle_dispatch import (
    BaseHandleDispatcher,
    build_replay_call_context,
    normalize_context_handler_output,
)
from stackhand.app.graph_adapter import InstallReceipt
from stackhand.app.install import (
    CompensationReceipt,
    RightsRecheckResult,
    UnsettledCommitTransactionError,
    build_default_manifest_spec,
)
from stackhand.app.journal import JournalStore, assert_no_secrets
from stackhand.app.servers import (
    DuplicateServerIPError,
    InstallIntent,
    ServerRepository,
    StorageUnavailableError,
    TransportCredentials,
)
from stackhand.handles import (
    HandleError,
    HostRuntimeContext,
    Observation,
    TransportFailure,
)
from stackhand.inference import JournalStoreTurnObserver, TurnRunner

from .helpers_a03 import (
    ScriptedAttemptClient,
    get_real_qwen38_gate,
    make_sqlite_env,
    step_utc_clock,
    tool_reply,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = REPO_ROOT / "stackhand" / "agents"

_TEST_SSH_KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    "WAVE3-TEST-SECRET-KEY-LINE-DO-NOT-LEAK-445566\n"
    "-----END OPENSSH PRIVATE KEY-----"
)


def _make_creds(ip: str = "192.0.2.77", user: str = "stackhand") -> TransportCredentials:
    return TransportCredentials(ip=ip, user=user, _ssh_key=SecretStr(_TEST_SSH_KEY))


def _make_ready_receipt(intent: InstallIntent) -> InstallReceipt:
    spec = build_default_manifest_spec(intent.manifest_version, list(intent.tags))
    records = [
        {
            "profile": req.profile,
            "src": req.src,
            "kind": req.kind,
            "v": req.v,
            "site": req.site,
            "target": req.target,
            **({"input": req.input} if req.input is not None else {}),
            "observed": "2026-12-10T10:00:00Z",
            "new_write": True,
        }
        for req in spec.required_sources
    ]
    return InstallReceipt(
        operation_id=intent.operation_id,
        server_id=intent.server_id,
        outcome="ready",
        applied=tuple(f"apply:{tag}" for tag in spec.supported_tags),
        records=tuple(records),
    )


class _DummyHostReader:
    """Offline HostReader stub supporting `recheck_install_rights` without sockets."""

    def __init__(self, *, recheck_error: Exception | None = None) -> None:
        self.recheck_calls: list[tuple[tuple[str, ...], float]] = []
        self._recheck_error = recheck_error

    async def recheck_install_rights(
        self,
        tags: Sequence[str],
        policies: Any,
        *,
        timeout_s: float = 30.0,
    ) -> None:
        self.recheck_calls.append((tuple(tags), timeout_s))
        if self._recheck_error is not None:
            raise self._recheck_error


class _FakeRightsRechecker:
    def __init__(self, result: RightsRecheckResult | None = None) -> None:
        self.result = result or RightsRecheckResult(ok=True, detail="", code=None)
        self.calls: list[tuple[str, ...]] = []

    async def recheck(self, credentials: Any, supported_tags: Sequence[str]) -> RightsRecheckResult:
        self.calls.append(tuple(supported_tags))
        return self.result


class _FakeInstaller:
    def __init__(
        self,
        *,
        install_fn: Any = None,
        reconcile_fn: Any = None,
        compensate_fn: Any = None,
    ) -> None:
        self.install_calls: list[InstallIntent] = []
        self.reconcile_calls: list[InstallIntent] = []
        self.compensate_calls: list[InstallIntent] = []
        self._install_fn = install_fn
        self._reconcile_fn = reconcile_fn
        self._compensate_fn = compensate_fn

    async def install(self, *, intent: InstallIntent, credentials: Any) -> InstallReceipt:
        self.install_calls.append(intent)
        if self._install_fn is not None:
            return await self._install_fn(intent, credentials)
        return _make_ready_receipt(intent)

    async def reconcile_install(
        self,
        *,
        intent: InstallIntent,
        credentials: Any,
    ) -> InstallReceipt | None:
        self.reconcile_calls.append(intent)
        if self._reconcile_fn is not None:
            return await self._reconcile_fn(intent, credentials)
        return None

    async def compensate_install(
        self,
        *,
        intent: InstallIntent,
        credentials: Any,
    ) -> CompensationReceipt:
        self.compensate_calls.append(intent)
        if self._compensate_fn is not None:
            return await self._compensate_fn(intent, credentials)
        return CompensationReceipt(outcome="cleaned", residual=(), detail="clean")

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: Any,
    ) -> tuple[str, tuple[str, ...]]:
        comp = await self.compensate_install(intent=intent, credentials=credentials)
        return comp.outcome, comp.residual


# ---------------------------------------------------------------------------
# 1. AG-06: Canonical Checkpoint Serialization & Zero work_graph Coupling
# ---------------------------------------------------------------------------


def test_ag06_history_event_roundtrip_all_kinds_and_role_guards() -> None:
    """`history_event_to_dict`/`history_event_from_dict` round-trip all 5 event types & enforce role kinds."""
    events: list[RoleHistoryEvent] = [
        SubsequentPromptEvent(text="Проверь диск", received_at="2026-12-10T10:00:00Z"),
        ExecutedActionEvent(
            call_id="c1",
            name="host.now_resources",
            arguments={"metrics": ["cpu"]},
            result_content='{"ok": true}',
            thinking="смотрим CPU",
            raw_ollama_tool_calls=({"function": {"name": "host.now_resources"}},),
            local_tool_call_ids={"c1": 0},
        ),
        WaitResolutionEvent(
            call_id="c2",
            action_name="ask-user",
            action_arguments={"question": "Какой хост?"},
            input_kind="reply",
            text="web-01",
            received_at="2026-12-10T10:01:00Z",
            thinking="уточнение",
        ),
        DeliveredReplyEvent(
            action_name="answer-user",
            text="Нагрузка в норме.",
            thinking="ответ готов",
        ),
        RejectedAttemptEvent(
            count=1,
            name="delegate",
            arguments={"server-name": "web-01"},
            thinking="retry",
        ),
    ]

    for ev in events:
        wire = json.loads(json.dumps(history_event_to_dict(ev, allowed_kinds=ORCHESTRATOR_EVENT_KINDS)))
        restored = history_event_from_dict(wire, allowed_kinds=ORCHESTRATOR_EVENT_KINDS)
        assert restored == ev

    # Role guards reject out-of-scope kinds during both serialization and deserialization.
    with pytest.raises(InvalidStateError):
        history_event_to_dict(events[0], allowed_kinds=LOCAL_AGENT_EVENT_KINDS)
    with pytest.raises(InvalidStateError):
        history_event_from_dict({"kind": "delivered_reply", "action_name": "reject", "text": "x"}, allowed_kinds=INSPECTOR_EVENT_KINDS)
    with pytest.raises(InvalidStateError):
        history_event_from_dict({"kind": "executed_action"}, allowed_kinds=CURATOR_EVENT_KINDS)


def test_ag06_all_checkpoint_helpers_roundtrip_strict_json_and_reexport_identity() -> None:
    """Every extracted checkpoint helper round-trips strictly through JSON and keeps re-export identity."""
    card = CardFields(
        server_name="web-prod",
        short_desc="Веб-сервер приложения",
        tags=("host", "web"),
        tags_short_desc={"host": "Ubuntu 24.04", "web": "nginx"},
    )
    artifact = InspectorArtifact(
        full_desc="Ubuntu 24.04 LTS с nginx",
        tags=("host", "web"),
        tags_full_desc={"host": "4 vCPU, 8 GB RAM", "web": "nginx 1.24"},
        artifact_version="v1",
        submit_call_id="call-sub-1",
    )
    form = project_inspector_form(
        {"conn-ip": "192.0.2.77", "conn-user": "stackhand", "description": "Веб-сервер"}
    )
    wait = WaitState(
        wait_kind="card",
        wait_target_role="curator",
        wait_id="wait-1",
        wait_payload={"kind": "card", "revision": 1},
    )
    pending = PendingWaitCall(
        call_id="c-conf-1",
        action_name="confirmation",
        arguments={"server-name": "web-prod"},
        wait_kind="card",
        wait_target_role="curator",
        card=card,
        card_revision=1,
    )
    consent = AddConsentPayload(
        session_id="sess-1",
        operation_id="op-install-1",
        preflight_operation_id="op-pf-1",
        command_id="cmd-1",
        wait_id="wait-1",
        revision=1,
        card=card,
        artifact=artifact,
        supported_manifest_tags=("host", "web"),
        consent_text="Согласие",
        form=form,
    )
    verified = VerifiedInstallHandoff(
        operation_id="op-install-1",
        server_id="srv-1",
        manifest_version="v0.4-min",
        server_name="web-prod",
        ip="192.0.2.77",
        card_revision=1,
        applied=("apply:host", "apply:web"),
        records_count=4,
        ready_verified=True,
    )

    assert wait_state_from_dict(json.loads(json.dumps(wait_state_to_dict(wait)))) == wait
    assert pending_wait_call_from_dict(json.loads(json.dumps(pending_wait_call_to_dict(pending)))) == pending
    assert card_fields_from_dict(json.loads(json.dumps(card_fields_to_dict(card)))) == card
    assert inspector_artifact_from_dict(json.loads(json.dumps(inspector_artifact_to_dict(artifact)))) == artifact
    restored_consent = consent_payload_from_dict(json.loads(json.dumps(consent_payload_to_dict(consent))))
    assert restored_consent is not None
    assert restored_consent.operation_id == consent.operation_id
    assert restored_consent.preflight_operation_id == consent.preflight_operation_id
    assert restored_consent.card == card
    assert verified_install_from_dict(json.loads(json.dumps(verified_install_to_dict(verified)))) == verified

    # Full graph domain states round-trip losslessly.
    ws = WorkGraphState.start(
        thread_id="w1",
        prompt="Что с нагрузкой?",
        received_at="2026-12-10T10:00:00Z",
        servers=project_orchestrator_servers(
            [
                {
                    "server-name": "web-prod",
                    "ip": "192.0.2.77",
                    "user": "stackhand",
                    "tags": ["host"],
                    "short-desc": "Веб",
                    "tags-short-desc": {"host": "Ubuntu"},
                }
            ]
        ),
    )
    assert work_state_from_dict(json.loads(json.dumps(work_state_to_dict(ws)))) == ws

    ls = LocalAgentRunState.new_run(
        thread_id="w1",
        run_id="r1",
        parent_call_id="c1",
        prompt="Проверь CPU",
        server_record={"full-desc": "Ubuntu", "tags-full-desc": {"host": "4 vCPU"}},
        server_tags=("host",),
        server_id="srv-1",
    )
    assert local_agent_state_from_dict(json.loads(json.dumps(local_agent_state_to_dict(ls)))) == ls

    ags = AddGraphState.from_admitted_form(thread_id="a1", form=form, checklist="1. CPU")
    assert add_state_from_dict(json.loads(json.dumps(add_state_to_dict(ags)))) == ags

    # Exact identity of re-exports from original modules.
    assert work_graph_mod.wait_state_to_dict is checkpoints_mod.wait_state_to_dict
    assert work_graph_mod.wait_state_from_dict is checkpoints_mod.wait_state_from_dict
    assert work_graph_mod.pending_wait_call_to_dict is checkpoints_mod.pending_wait_call_to_dict
    assert work_graph_mod.pending_wait_call_from_dict is checkpoints_mod.pending_wait_call_from_dict
    assert work_graph_mod.work_state_to_dict is checkpoints_mod.work_state_to_dict
    assert work_graph_mod.work_state_from_dict is checkpoints_mod.work_state_from_dict
    assert local_agent_mod.local_agent_state_to_dict is checkpoints_mod.local_agent_state_to_dict
    assert local_agent_mod.local_agent_state_from_dict is checkpoints_mod.local_agent_state_from_dict
    assert add_graph_mod.AddConsentPayload is checkpoints_mod.AddConsentPayload
    assert add_graph_mod.VerifiedInstallHandoff is checkpoints_mod.VerifiedInstallHandoff
    assert add_graph_mod.add_state_to_dict is checkpoints_mod.add_state_to_dict
    assert add_graph_mod.add_state_from_dict is checkpoints_mod.add_state_from_dict
    assert add_graph_mod.card_fields_to_dict is checkpoints_mod.card_fields_to_dict
    assert add_graph_mod.inspector_artifact_to_dict is checkpoints_mod.inspector_artifact_to_dict
    assert add_graph_mod.consent_payload_to_dict is checkpoints_mod.consent_payload_to_dict
    assert add_graph_mod.verified_install_to_dict is checkpoints_mod.verified_install_to_dict


def test_ag06_and_ag05_add_graph_breaks_work_graph_and_local_agent_coupling() -> None:
    """`add_graph.py`, `_add_install.py`, and `_add_nodes.py` import ZERO symbols from `work_graph` or `local_agent`."""
    for rel_name in ("add_graph.py", "_add_install.py", "_add_nodes.py"):
        tree = ast.parse((AGENTS_DIR / rel_name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert "work_graph" not in node.module, f"{rel_name} must not import from work_graph"
                assert "local_agent" not in node.module, f"{rel_name} must not import from local_agent"


# ---------------------------------------------------------------------------
# 2. AG-05: Shared Handle Dispatch Pipeline (`handle_dispatch.py`)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ag05_reexport_identity_and_shared_dispatch_pipeline_parity() -> None:
    """`LocalHandleDispatcher` & `InspectorHandleDispatcher` share `BaseHandleDispatcher` with full parity."""
    assert local_agent_mod.FixtureHandleOverride is handle_dispatch_mod.FixtureHandleOverride
    assert local_agent_mod.LocalHandleDispatcher is handle_dispatch_mod.LocalHandleDispatcher
    assert add_graph_mod.InspectorHandleDispatcher is handle_dispatch_mod.InspectorHandleDispatcher
    assert issubclass(LocalHandleDispatcher, BaseHandleDispatcher)
    assert issubclass(InspectorHandleDispatcher, BaseHandleDispatcher)

    req_local = ActionExecutionRequest(
        role="local_agent",
        name="host.now_resources",
        call_id="c-loc-1",
        arguments={},
        session_id="s-1",
        run_id="r-1",
        parent_call_id="p-1",
        turn_id="t-1",
        model_call_id="mc-1",
        server_id="srv-1",
    )
    replay_ctx = build_replay_call_context(req_local, handle_name="host.now_resources")
    assert replay_ctx.role == "local"
    assert replay_ctx.handle_name == "host.now_resources"

    norm_out = normalize_context_handler_output(
        Observation(observed_at="2026-12-10T10:00:00Z", data=[{"cpu": 12.5}]),
        handle_name="host.now_resources",
        default_fixture_ref="fixture://test",
    )
    assert norm_out.is_fixture is True
    assert norm_out.fixture_ref == "fixture://test"

    # PermissionError role/tag gate on both dispatchers.
    loc_disp = LocalHandleDispatcher()
    insp_disp = InspectorHandleDispatcher()
    with pytest.raises(PermissionError):
        await loc_disp.execute(
            ActionExecutionRequest(role="local_agent", name="web.errors", call_id="c-p1", arguments={}),
            reader=None,
            context=HostRuntimeContext(),
            server_tags=("host",),
        )
    with pytest.raises(PermissionError):
        await insp_disp.execute(
            ActionExecutionRequest(role="inspector", name="host.now_resources", call_id="c-p2", arguments={}),
            reader=None,
            host_context=HostRuntimeContext(),
        )

    # Replay handler propagates marked exception without falling back.
    def _boom_replay(_ctx: Any) -> Any:
        raise ReplayHandleError("offline cursor exhausted")

    loc_replay = LocalHandleDispatcher(replay_handle_handler=_boom_replay)
    with pytest.raises(ReplayHandleError) as exc_info:
        await loc_replay.execute(
            req_local,
            reader=None,
            context=HostRuntimeContext(),
            server_tags=("host",),
        )
    assert is_replay_propagating_exception(exc_info.value)

    # Fixture override maps TransportFailure and runs pre-SSH NUL-byte validation (0 override calls).
    override_calls = 0

    async def _tf_override(_args: Any, _reader: Any, _ctx: Any, _timeout: float) -> Observation:
        nonlocal override_calls
        override_calls += 1
        raise TransportFailure("unreachable", "host down", "check network")

    insp_ov = InspectorHandleDispatcher(
        fixture_handle_overrides={
            "insp.path_check": FixtureHandleOverride(handler=_tf_override, fixture_ref="fixture://insp"),
        }
    )
    bad_path_req = ActionExecutionRequest(
        role="inspector",
        name="insp.path_check",
        call_id="c-bad-path",
        arguments={"path": "/etc/\x00bad"},
    )
    bad_out = await insp_ov.execute(bad_path_req, reader=None, host_context=HostRuntimeContext())
    assert override_calls == 0
    assert bad_out.is_fixture is False
    assert isinstance(bad_out.result, HandleError)
    assert bad_out.result.code == "invalid-param"

    good_path_req = ActionExecutionRequest(
        role="inspector",
        name="insp.path_check",
        call_id="c-good-path",
        arguments={"path": "/etc/nginx"},
    )
    tf_out = await insp_ov.execute(good_path_req, reader=None, host_context=HostRuntimeContext())
    assert override_calls == 1
    assert tf_out.is_fixture is True
    assert isinstance(tf_out.result, HandleError)
    assert tf_out.result.code == "infra" and tf_out.result.subcode == "unreachable"


# ---------------------------------------------------------------------------
# 3. AG-07: Unified `_compose_sinks` Deduplication & Clock Preference
# ---------------------------------------------------------------------------


def test_ag07_compose_sinks_flattening_dedup_and_clock_preference(tmp_path: Path) -> None:
    """All 4 `compose_*` helpers flatten nested composites, dedup stores, and prefer non-None `clock_fn`."""
    _, _, journal = make_sqlite_env(tmp_path, "ag07_sinks.sqlite")
    clock = step_utc_clock()

    # 1. compose_turn_observers (JournalStoreTurnObserver has no clock_fn; first wins).
    obs_a = JournalStoreTurnObserver(journal)
    obs_b = JournalStoreTurnObserver(journal)
    assert compose_turn_observers(None, None) is None
    assert compose_turn_observers(None, obs_a) is obs_a
    assert compose_turn_observers(obs_a, obs_b) is obs_a
    obs_other = JournalStoreTurnObserver(JournalStore(journal.engine))
    comp_obs = compose_turn_observers(CompositeTurnObserver((obs_a,)), obs_b, obs_other)
    assert isinstance(comp_obs, CompositeTurnObserver)
    assert len(comp_obs._observers) == 2

    # 2. compose_dispatch_sinks (upgrades clock_fn=None -> clock_fn!=None for same JournalStore).
    d_no_clock = JournalStoreDispatchSink(journal, clock_fn=None)
    d_with_clock = JournalStoreDispatchSink(journal, clock_fn=clock)
    d_mem = InMemoryDispatchEventSink()
    assert compose_dispatch_sinks(None) is None
    assert compose_dispatch_sinks(d_no_clock, d_with_clock) is d_with_clock
    assert compose_dispatch_sinks(d_with_clock, d_no_clock) is d_with_clock
    comp_disp = compose_dispatch_sinks(CompositeDispatchEventSink((d_no_clock, d_mem)), d_with_clock, d_mem)
    assert isinstance(comp_disp, CompositeDispatchEventSink)
    assert comp_disp._sinks == (d_with_clock, d_mem)

    # 3. compose_agent_run_sinks (same clock_fn upgrade + composite flattening).
    a_no_clock = JournalStoreAgentRunSink(journal, clock_fn=None)
    a_with_clock = JournalStoreAgentRunSink(journal, clock_fn=clock)
    a_mem = InMemoryAgentRunSink()
    assert compose_agent_run_sinks(None) is None
    assert compose_agent_run_sinks(a_no_clock, a_with_clock) is a_with_clock
    comp_agent = compose_agent_run_sinks(CompositeAgentRunSink((a_no_clock, a_mem)), a_with_clock, a_mem)
    assert isinstance(comp_agent, CompositeAgentRunSink)
    assert comp_agent._sinks == (a_with_clock, a_mem)

    # 4. compose_turn_event_sinks (same clock_fn upgrade + composite flattening).
    t_no_clock = JournalStoreRoleTurnEventSink(journal, clock_fn=None)
    t_with_clock = JournalStoreRoleTurnEventSink(journal, clock_fn=clock)
    t_mem = InMemoryRoleTurnEventSink()
    assert compose_turn_event_sinks(None) is None
    assert compose_turn_event_sinks(t_no_clock, t_with_clock) is t_with_clock
    comp_turn = compose_turn_event_sinks(CompositeRoleTurnEventSink((t_no_clock, t_mem)), t_with_clock, t_mem)
    assert isinstance(comp_turn, CompositeRoleTurnEventSink)
    assert comp_turn._sinks == (t_with_clock, t_mem)


# ---------------------------------------------------------------------------
# 4. AG-01: `add_graph.py` Facade & Full Offline End-to-End Lifecycle
# ---------------------------------------------------------------------------


def test_ag01_facade_no_nested_closures_and_36_public_exports() -> None:
    """`add_graph.py` keeps exact 36 `__all__` exports and zero nested async node closures in `build_add_graph`."""
    assert len(add_graph_mod.__all__) == 36
    assert len(set(add_graph_mod.__all__)) == 36
    for sym in add_graph_mod.__all__:
        assert hasattr(add_graph_mod, sym), f"Missing export {sym!r} on add_graph"

    tree = ast.parse((AGENTS_DIR / "add_graph.py").read_text(encoding="utf-8"))
    build_fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "build_add_graph"
    )
    nested_async_defs = [
        node.name
        for node in ast.walk(build_fn)
        if isinstance(node, ast.AsyncFunctionDef)
    ]
    assert nested_async_defs == [], f"Unexpected nested async node closures: {nested_async_defs}"

    client = ScriptedAttemptClient([])
    deps = AddGraphDeps(turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0))
    graph = build_add_graph(deps)
    expected_nodes = {
        "init_session",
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
    }
    assert set(graph.nodes) == expected_nodes


@pytest.mark.asyncio
async def test_ag01_compiled_add_graph_full_lifecycle_install_and_commit_offline(
    tmp_path: Path,
) -> None:
    """End-to-end offline compiled `add_graph`: inspector -> curator (QA + remark + rev2) -> install -> commit."""
    _, repo, journal = make_sqlite_env(tmp_path, "ag01_e2e.sqlite")
    creds = _make_creds()
    reader = _DummyHostReader()
    installer = _FakeInstaller()
    rechecker = _FakeRightsRechecker()
    entered_nodes: list[str] = []

    client = ScriptedAttemptClient(
        [
            # Inspector turn 1: read hardware
            tool_reply("insp.hardware", {}, call_id="c-insp-1"),
            # Inspector turn 2: ask-user
            tool_reply("ask-user", {"question": "Какое назначение сервера?"}, call_id="c-insp-2"),
            # Inspector turn 3: submit artifact
            tool_reply(
                "submit",
                {
                    "full-desc": "Linux сервер Ubuntu 24.04 с nginx.",
                    "tags": ["host", "web"],
                    "tags-full-desc": {
                        "host": "4 vCPU, 8 GB RAM, Ubuntu 24.04 LTS.",
                        "web": "nginx 1.24 обслуживает HTTPS.",
                    },
                },
                call_id="c-insp-3",
            ),
            # Curator turn 1: QA
            tool_reply("QA", {"question": "Подтвердите желаемое имя сервера."}, call_id="c-cur-1"),
            # Curator turn 2: confirmation rev 1
            tool_reply(
                "confirmation",
                {
                    "server-name": "web-01",
                    "short-desc": "Веб-сервер приложения",
                    "tags-short-desc": {"host": "Ubuntu 24.04", "web": "nginx HTTPS"},
                },
                call_id="c-cur-2",
            ),
            # Curator turn 3: confirmation rev 2 after remark
            tool_reply(
                "confirmation",
                {
                    "server-name": "web-prod-01",
                    "short-desc": "Продакшен веб-сервер приложения",
                    "tags-short-desc": {"host": "Ubuntu 24.04", "web": "nginx HTTPS"},
                },
                call_id="c-cur-3",
            ),
        ]
    )
    runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)

    async def _hw_override(_args: Any, _reader: Any, _ctx: Any, _timeout: float) -> Observation:
        return Observation(observed_at="2026-12-10T10:00:00Z", data=[{"cpus": 4, "ram_gb": 8}])

    deps = AddGraphDeps(
        turn_runner=runner,
        server_repo=repo,
        journal=journal,
        installer=installer,
        rights_rechecker=rechecker,
        transport_credentials=creds,
        host_reader_factory=lambda _form, _creds: reader,  # type: ignore[arg-type,return-value]
        fixture_handle_overrides={"insp.hardware": _hw_override},
        utc_now=step_utc_clock(),
        is_fixture=True,
        fixture_ref="ag01-e2e",
        on_node_entered=lambda name, _st: entered_nodes.append(name),
    )
    cp = InMemorySaver()
    graph = compile_add_graph(deps, checkpointer=cp)
    cfg = {"configurable": {"thread_id": "sess-ag01-e2e"}}

    with client.strict_queue():
        # 1. Runs to inspector ask-user wait_question
        r1 = await graph.ainvoke(
            {
                "session_id": "sess-ag01-e2e",
                "operation_id": "op-install-ag01-1",
                "preflight_operation_id": "op-pf-ag01-1",
                "preflight_status": "admitted",
                "form_ip": "192.0.2.77",
                "form_user": "stackhand",
                "form_description": "Продакшен веб-сервер",
            },
            config=cfg,
        )
        assert "__interrupt__" in r1
        w1 = r1["__interrupt__"][0].value
        assert w1["kind"] == "question" and w1["role"] == "inspector"

        # 2. Reply to inspector -> submit -> handoff -> curator QA wait_question
        r2 = await graph.ainvoke(
            Command(resume={"type": "reply", "wait_id": w1["wait_id"], "text": "Веб-фронт"}),
            config=cfg,
        )
        assert "__interrupt__" in r2
        w2 = r2["__interrupt__"][0].value
        assert w2["kind"] == "question" and w2["role"] == "curator"

        # 3. Reply to curator QA -> verify_manifest_rights -> wait_card rev 1
        r3 = await graph.ainvoke(
            Command(resume={"type": "reply", "wait_id": w2["wait_id"], "text": "Назови web-01"}),
            config=cfg,
        )
        assert "__interrupt__" in r3
        w3 = r3["__interrupt__"][0].value
        assert w3["kind"] == "card" and w3["revision"] == 1

        # 4. Remark on rev 1 -> curator rev 2 -> wait_card rev 2
        r4 = await graph.ainvoke(
            Command(resume={"type": "remark", "wait_id": w3["wait_id"], "text": "Переименуй в web-prod-01"}),
            config=cfg,
        )
        assert "__interrupt__" in r4
        w4 = r4["__interrupt__"][0].value
        assert w4["kind"] == "card" and w4["revision"] == 2

        # 5. Confirm rev 2 -> install_toolkit -> save_server -> added!
        final = await graph.ainvoke(
            Command(resume={"type": "confirm", "wait_id": w4["wait_id"], "command_id": "cmd-confirm-1"}),
            config=cfg,
        )

    assert final["close_reason"] == "added"
    assert final["needs_reconciliation"] is False
    assert final["card_revision"] == 2
    assert final["prepare_wait_count"] == 4
    assert entered_nodes == ["install_toolkit", "save_server"]
    assert len(installer.install_calls) == 1
    assert len(rechecker.calls) == 1
    assert len(reader.recheck_calls) == 2

    # Server persisted in SQLite with exact rev-2 name and zero SSH leakage in checkpoints/journal.
    servers = repo.list_servers_public()
    assert len(servers) == 1
    assert servers[0]["server_name"] == "web-prod-01"
    assert_no_secrets(final)
    for ev in journal.list_events(scope_kind="session", scope_id="sess-ag01-e2e"):
        assert_no_secrets(ev.payload)
        assert "WAVE3-TEST-SECRET-KEY-LINE" not in str(ev.payload)


@pytest.mark.asyncio
async def test_ag01_install_reconcile_and_save_server_compensation_matrix_offline(
    tmp_path: Path,
) -> None:
    """Verify decomposed `_add_install.py` paths: unknown->reconcile->ready, unsettled tx, absent->compensate, foreign_conflict."""

    async def _run_to_confirm(
        *,
        db_name: str,
        session_id: str,
        op_id: str,
        installer: _FakeInstaller,
        commit_hook: Any = None,
    ) -> tuple[dict[str, Any], ServerRepository, JournalStore, list[str]]:
        _, repo, journal = make_sqlite_env(tmp_path, db_name)
        creds = _make_creds()
        reader = _DummyHostReader()
        rechecker = _FakeRightsRechecker()
        entered: list[str] = []

        client = ScriptedAttemptClient(
            [
                tool_reply(
                    "submit",
                    {
                        "full-desc": "Ubuntu 24.04 сервер.",
                        "tags": ["host"],
                        "tags-full-desc": {"host": "4 vCPU, 8 GB RAM."},
                    },
                    call_id="c-sub",
                ),
                tool_reply(
                    "confirmation",
                    {
                        "server-name": "app-01",
                        "short-desc": "Сервер приложения",
                        "tags-short-desc": {"host": "Ubuntu 24.04"},
                    },
                    call_id="c-conf",
                ),
            ]
        )
        deps = AddGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0),
            server_repo=repo,
            journal=journal,
            installer=installer,
            rights_rechecker=rechecker,
            commit_hook=commit_hook,
            transport_credentials=creds,
            host_reader_factory=lambda _form, _creds: reader,  # type: ignore[arg-type,return-value]
            utc_now=step_utc_clock(),
            is_fixture=True,
            on_node_entered=lambda name, _st: entered.append(name),
        )
        graph = compile_add_graph(deps)
        cfg = {"configurable": {"thread_id": session_id}}
        with client.strict_queue():
            r1 = await graph.ainvoke(
                {
                    "session_id": session_id,
                    "operation_id": op_id,
                    "preflight_status": "admitted",
                    "form_ip": "192.0.2.77",
                    "form_user": "stackhand",
                    "form_description": "Сервер приложения",
                },
                config=cfg,
            )
            w_card = r1["__interrupt__"][0].value
            final = await graph.ainvoke(
                Command(resume={"type": "confirm", "wait_id": w_card["wait_id"]}),
                config=cfg,
            )
        return final, repo, journal, entered

    # Case 1: Lost install response (exception) -> reconcile returns valid ready -> save_server -> added!
    async def _lost_install(_intent: InstallIntent, _creds: Any) -> InstallReceipt:
        raise RuntimeError(f"SSH dropped with {_TEST_SSH_KEY}")

    async def _reconcile_ready(intent: InstallIntent, _creds: Any) -> InstallReceipt:
        return _make_ready_receipt(intent)

    inst_rec = _FakeInstaller(install_fn=_lost_install, reconcile_fn=_reconcile_ready)
    res1, repo1, _j1, entered1 = await _run_to_confirm(
        db_name="ag01_case1.sqlite",
        session_id="sess-c1",
        op_id="op-c1",
        installer=inst_rec,
    )
    assert res1["close_reason"] == "added"
    assert res1["needs_reconciliation"] is False
    assert entered1 == ["install_toolkit", "save_server"]
    assert len(inst_rec.install_calls) == 1
    assert len(inst_rec.reconcile_calls) == 1
    assert len(repo1.list_servers_public()) == 1

    # Case 2: UnsettledCommitTransactionError -> ZERO compensation, needs_reconciliation=True!
    def _unsettled_commit(_repo: ServerRepository, _intent: InstallIntent) -> None:
        raise UnsettledCommitTransactionError("tx still in-flight")

    inst_unsettled = _FakeInstaller()
    res2, repo2, _j2, entered2 = await _run_to_confirm(
        db_name="ag01_case2.sqlite",
        session_id="sess-c2",
        op_id="op-c2",
        installer=inst_unsettled,
        commit_hook=_unsettled_commit,
    )
    assert res2["close_reason"] == "internal_error"
    assert res2["needs_reconciliation"] is True
    assert res2["install_compensated"] is False
    assert entered2 == ["install_toolkit", "save_server"]
    assert inst_unsettled.compensate_calls == []
    assert repo2.list_servers_public() == []

    # Case 3: Finished commit tx rolled back (StorageUnavailableError, row absent) -> compensates cleanly!
    def _rolled_back_commit(_repo: ServerRepository, _intent: InstallIntent) -> None:
        raise StorageUnavailableError("disk hiccup after rollback")

    inst_comp = _FakeInstaller()
    res3, repo3, _j3, _entered3 = await _run_to_confirm(
        db_name="ag01_case3.sqlite",
        session_id="sess-c3",
        op_id="op-c3",
        installer=inst_comp,
        commit_hook=_rolled_back_commit,
    )
    assert res3["close_reason"] == "internal_error"
    assert res3["install_compensated"] is True
    assert res3["install_compensation_outcome"] == "cleaned"
    assert res3["needs_reconciliation"] is False
    assert len(inst_comp.compensate_calls) == 1
    assert repo3.list_servers_public() == []

    # Case 4: Foreign row commits concurrently for same canonical IP before save_server -> ZERO compensation!
    def _dup_ip_commit(commit_repo: ServerRepository, _intent: InstallIntent) -> None:
        foreign_intent = commit_repo.create_install_intent(
            operation_id="op-foreign-owner",
            session_id="sess-foreign",
            card_revision=1,
            manifest_version="v0.4-min",
            conn_ip="192.0.2.77",
            conn_user="other",
            ssh_key=_TEST_SSH_KEY,
            server_name="foreign-srv",
            short_desc="Чужой сервер",
            full_desc="Чужой сервер",
            tags=["host"],
            tags_short_desc={"host": "Linux"},
            tags_full_desc={"host": "Linux"},
            inspected_on=datetime(2026, 12, 10, tzinfo=UTC).date(),
        )
        commit_repo.commit_server_from_intent(
            foreign_intent.operation_id,
            foreign_intent.server_id,
            ready_verified=True,
        )
        raise DuplicateServerIPError("duplicate canonical ip")

    inst_foreign = _FakeInstaller()
    res4, repo4, _j4, entered4 = await _run_to_confirm(
        db_name="ag01_case4.sqlite",
        session_id="sess-c4",
        op_id="op-c4",
        installer=inst_foreign,
        commit_hook=_dup_ip_commit,
    )
    assert entered4 == ["install_toolkit", "save_server"]
    assert res4["close_reason"] == "internal_error"
    assert res4["install_compensated"] is False
    assert res4["needs_reconciliation"] is True
    assert inst_foreign.compensate_calls == []
    assert len(repo4.list_servers_public()) == 1
    assert repo4.list_servers_public()[0]["server_name"] == "foreign-srv"
