"""Wave A-09 targeted unit & graph tests for refactoring, secret scrubbing, and export hygiene.

Verifies all Wave A-09 business invariants:
1. `_record_add_step_safe` is completely removed from `add_graph.py`; `_safe_journal_add_step`
   scrubs raw SSH keys (including raw key body lines and nested structures), catches
   `JournalStorageError` safely without crashing pre-install steps (`needs_reconciliation=False`),
   and preserves `needs_reconciliation=True` on A12 `install_toolkit` / `save_server` calls.
2. `dispatch_turn` (sync) and `adispatch_turn` (async) share `_prepare_admitted_execution` and
   maintain strict parity across admitted execution, validation refusal, quota exhaustion,
   executor exceptions, `InvalidStateError`, and `ModelDispatchValidationRow` SLI records.
3. `_handle_delegate_exception` in `work_graph.py` gives uniform secret-redacted `system.error`
   and `internal_error` closure across both delegation paths (custom `delegate_handler` and
   real A-04 delegation subgraph), while still propagating `CancelledError` and
   `JournalStorageError`.
4. Explicit, duplicate-free `__all__` declarations exist in all 6 core submodules (`actions`,
   `context`, `projections`, `roles`, `serialization`, `state`) covering 100% of public symbols
   and `stackhand.agents` re-exports without private `_` helpers, and `test_live_l40_prompts_a07.py`
   uses `logging` rather than raw `print(...)`.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

import stackhand.agents as agents_pkg
import stackhand.agents.add_graph as add_graph_mod
from stackhand.agents import (
    ActionExecutionRequest,
    AddGraphDeps,
    ConsecutiveFailures,
    InMemoryDispatchEventSink,
    InvalidStateError,
    JournalStoreDispatchSink,
    LocalAgentRunState,
    PendingDelegateCall,
    ResolvedDelegateTarget,
    TurnMetadata,
    WorkGraphDeps,
    WorkGraphState,
    adispatch_turn,
    build_tools,
    compile_add_graph,
    compile_work_graph,
    dispatch_turn,
    project_orchestrator_servers,
)
from stackhand.agents.add_graph import _safe_journal_add_step
from stackhand.agents.work_graph import _handle_delegate_exception
from stackhand.app.journal import JournalStorageError, assert_no_secrets
from stackhand.app.servers import TransportCredentials
from stackhand.handles import HandleError, Observation, available
from stackhand.inference import TurnRunner

from .helpers_a03 import (
    ScriptedAttemptClient,
    get_real_qwen38_gate,
    make_sqlite_env,
    read_dispatch_validations,
    step_utc_clock,
    tool_reply,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = REPO_ROOT / "stackhand" / "agents"

RAW_KEY_SECRET_LINE = "RAW-SSH-KEY-BODY-SECRET-TOKEN-A09-DO-NOT-LEAK-998877"
MULTI_LINE_SSH_KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    f"{RAW_KEY_SECRET_LINE}\n"
    "-----END OPENSSH PRIVATE KEY-----"
)


def _make_credentials(ip: str = "192.0.2.55", user: str = "stackhand") -> TransportCredentials:
    return TransportCredentials(
        ip=ip,
        user=user,
        _ssh_key=SecretStr(MULTI_LINE_SSH_KEY),
    )


def _sample_servers() -> list[dict[str, Any]]:
    return [
        {
            "server-name": "web-01",
            "ip": "192.0.2.10",
            "user": "reader",
            "tags": ["host", "web"],
            "short-desc": "Веб-сервер сайта",
            "tags-short-desc": {
                "host": "Ubuntu 24.04",
                "web": "nginx HTTPS",
            },
        }
    ]


# ---------------------------------------------------------------------------
# 1. Unified `add.step` secret scrubbing & `JournalStorageError` protection
# ---------------------------------------------------------------------------


def test_record_add_step_safe_removed_and_all_callsites_audited() -> None:
    """Verify `_record_add_step_safe` is gone and A12 vs pre-install reconciliation flags match canon."""
    assert not hasattr(add_graph_mod, "_record_add_step_safe")

    add_graph_files = ("add_graph.py", "_add_install.py", "_add_nodes.py")
    pre_install_calls: list[tuple[str, ast.Call]] = []
    a12_calls: list[tuple[str, ast.Call]] = []

    for rel_name in add_graph_files:
        source = (AGENTS_DIR / rel_name).read_text(encoding="utf-8")
        tree = ast.parse(source)

        # Zero definitions or calls to `_record_add_step_safe` anywhere in add-graph modules.
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.name != "_record_add_step_safe", (
                    f"Forbidden _record_add_step_safe definition in {rel_name}"
                )
            if isinstance(node, ast.Name):
                assert node.id != "_record_add_step_safe", (
                    f"Forbidden _record_add_step_safe reference in {rel_name}"
                )

        # Locate every call to `_safe_journal_add_step` across add_graph, _add_install, and _add_nodes.
        is_a12_module = rel_name == "_add_install.py"

        def _visit(
            node: ast.AST,
            current_fn: str | None,
            *,
            _rel: str = rel_name,
            _is_a12: bool = is_a12_module,
        ) -> None:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                current_fn = node.name
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "_safe_journal_add_step"
                and current_fn is not None
            ):
                label = f"{_rel}:{current_fn}"
                if _is_a12 or current_fn in {"install_toolkit", "save_server"}:
                    a12_calls.append((label, node))
                else:
                    pre_install_calls.append((label, node))
            for child in ast.iter_child_nodes(node):
                _visit(child, current_fn, _rel=_rel, _is_a12=_is_a12)

        _visit(tree, None)

    assert len(pre_install_calls) == 10, f"Expected 10 migrated pre-install calls, got {len(pre_install_calls)}"
    assert len(a12_calls) == 16, f"Expected 16 A12 calls, got {len(a12_calls)}"

    for fn_name, call in pre_install_calls:
        kw = {k.arg: k.value for k in call.keywords if k.arg is not None}
        assert "credentials" in kw, f"{fn_name} must pass credentials= to _safe_journal_add_step"
        assert "needs_reconciliation_on_failure" in kw, (
            f"{fn_name} must explicitly pass needs_reconciliation_on_failure=False"
        )
        flag_val = kw["needs_reconciliation_on_failure"]
        assert isinstance(flag_val, ast.Constant) and flag_val.value is False, (
            f"{fn_name} must pass needs_reconciliation_on_failure=False"
        )

    for fn_name, call in a12_calls:
        kw = {k.arg: k.value for k in call.keywords if k.arg is not None}
        assert "credentials" in kw, f"A12 {fn_name} must pass credentials="
        if "needs_reconciliation_on_failure" in kw:
            flag_val = kw["needs_reconciliation_on_failure"]
            assert isinstance(flag_val, ast.Constant) and flag_val.value is True, (
                f"A12 {fn_name} must preserve needs_reconciliation_on_failure=True"
            )


def test_safe_journal_add_step_scrubs_raw_ssh_key_and_nested_details(tmp_path: Path) -> None:
    """Raw SSH keys (PEM blocks, raw key body lines, nested lists/dicts, forbidden keys) never enter SQLite."""
    _, _, journal = make_sqlite_env(tmp_path, "a09_scrub.sqlite")
    creds = _make_credentials()
    session_id = "sess-a09-scrub"

    _safe_journal_add_step(
        journal,
        session_id=session_id,
        operation_id="op-a09-1",
        step="inspection",
        outcome="access_lost",
        details={
            "reason": f"Auth failed with raw line {RAW_KEY_SECRET_LINE} and pem {MULTI_LINE_SSH_KEY}",
            "nested": {
                "lines": [f"echo {RAW_KEY_SECRET_LINE}", "safe-line"],
                "ssh_key": MULTI_LINE_SSH_KEY,
            },
            "conn-ssh-key": MULTI_LINE_SSH_KEY,
        },
        role="inspector",
        credentials=creds,
        needs_reconciliation_on_failure=False,
    )

    events = journal.list_events(scope_kind="session", scope_id=session_id, kind="add.step")
    assert len(events) == 1
    payload = events[0].payload
    assert_no_secrets(payload)
    serialized = str(payload)
    assert RAW_KEY_SECRET_LINE not in serialized
    assert "BEGIN OPENSSH PRIVATE KEY" not in serialized
    assert "conn-ssh-key" not in payload
    assert "ssh_key" not in payload["nested"]
    assert "[REDACTED]" in payload["reason"]
    assert "[REDACTED]" in payload["nested"]["lines"][0]


def test_safe_journal_add_step_storage_error_reconciliation_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """JournalStorageError falls back to `record_system_error_safe` honoring `needs_reconciliation_on_failure`."""
    _, _, journal = make_sqlite_env(tmp_path, "a09_storage_err.sqlite")
    creds = _make_credentials()

    def _boom_record_add_step(*args: Any, **kwargs: Any) -> Any:
        raise JournalStorageError(f"SQLite busy while writing key {RAW_KEY_SECRET_LINE}")

    monkeypatch.setattr(journal, "record_add_step", _boom_record_add_step)

    # 1. Pre-install call (`needs_reconciliation_on_failure=False`): no crash, needs_reconciliation=False.
    _safe_journal_add_step(
        journal,
        session_id="sess-preinstall",
        operation_id="op-pre",
        step="inspection",
        outcome="started",
        details={"note": f"leak {RAW_KEY_SECRET_LINE}"},
        role="inspector",
        credentials=creds,
        needs_reconciliation_on_failure=False,
    )
    pre_errs = journal.list_events(scope_kind="session", scope_id="sess-preinstall", kind="system.error")
    assert len(pre_errs) == 1
    pre_payload = pre_errs[0].payload
    assert pre_payload["needs_reconciliation"] is False
    assert pre_payload["step"] == "inspection"
    assert RAW_KEY_SECRET_LINE not in str(pre_payload)
    assert "[REDACTED]" in pre_payload["detail"]
    assert_no_secrets(pre_payload)

    # 2. A12 call (default `needs_reconciliation_on_failure=True`): preserves needs_reconciliation=True!
    _safe_journal_add_step(
        journal,
        session_id="sess-a12",
        operation_id="op-a12",
        server_id="srv-1",
        step="commit",
        outcome="committed",
        details={"manifest_version": "v0.4-min"},
        credentials=creds,
    )
    a12_errs = journal.list_events(scope_kind="session", scope_id="sess-a12", kind="system.error")
    assert len(a12_errs) == 1
    a12_payload = a12_errs[0].payload
    assert a12_payload["needs_reconciliation"] is True
    assert a12_payload["step"] == "commit"
    assert RAW_KEY_SECRET_LINE not in str(a12_payload)
    assert_no_secrets(a12_payload)


@pytest.mark.asyncio
async def test_add_graph_preinstall_journal_failure_and_access_lost_scrubbing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end compiled add_graph: transient JournalStorageError on init_session does not crash,
    and raw SSH key in inspector `access_lost` HandleError comment is scrubbed before persisting `add.step`.
    """
    _, _, journal = make_sqlite_env(tmp_path, "a09_add_graph.sqlite")
    creds = _make_credentials(ip="192.0.2.55", user="stackhand")

    # Fail ONLY the first `record_add_step` (`inspection=started` in init_session), then succeed.
    real_record_add_step = journal.record_add_step
    call_count = {"n": 0}

    def _flaky_record_add_step(*args: Any, **kwargs: Any) -> Any:
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise JournalStorageError(f"transient lock {RAW_KEY_SECRET_LINE}")
        return real_record_add_step(*args, **kwargs)

    monkeypatch.setattr(journal, "record_add_step", _flaky_record_add_step)

    client = ScriptedAttemptClient(
        [
            tool_reply("insp.hardware", {}, call_id="c-insp-1"),
        ]
    )
    runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)

    async def _leaking_unreachable_override(
        _spec: Any,
        _reader: Any,
        _args: Any,
        _ctx: Any,
    ) -> HandleError:
        return HandleError(
            code="infra",
            subcode="unreachable",
            comment=f"SSH lost with secret {RAW_KEY_SECRET_LINE} and {MULTI_LINE_SSH_KEY}",
            example="Host unreachable",
        )

    deps = AddGraphDeps(
        turn_runner=runner,
        journal=journal,
        transport_credentials=creds,
        host_reader_factory=lambda _form, _creds: object(),  # type: ignore[arg-type,return-value]
        fixture_handle_overrides={"insp.hardware": _leaking_unreachable_override},
        utc_now=step_utc_clock(),
        is_fixture=True,
        fixture_ref="a09-add-scrub",
    )
    graph = compile_add_graph(deps)

    with client.strict_queue():
        result = await graph.ainvoke(
            {
                "session_id": "sess-a09-add",
                "operation_id": "op-a09-add",
                "preflight_status": "admitted",
                "admitted_form": {
                    "conn-ip": "192.0.2.55",
                    "conn-user": "stackhand",
                    "description": "Тестовый веб-сервер",
                },
            },
            config={"configurable": {"thread_id": "sess-a09-add"}},
        )

    # Graph survived init_session JournalStorageError and cleanly closed on access_lost.
    assert result["close_reason"] == "inspection_access_lost"
    assert result["needs_reconciliation"] is False

    # First step failure logged system.error with needs_reconciliation=False and scrubbed key.
    sys_errs = journal.list_events(scope_kind="session", scope_id="sess-a09-add", kind="system.error")
    assert len(sys_errs) == 1
    assert sys_errs[0].payload["needs_reconciliation"] is False
    assert sys_errs[0].payload["step"] == "inspection"
    assert RAW_KEY_SECRET_LINE not in str(sys_errs[0].payload)

    # Second step (`inspection=access_lost`) persisted with scrubbed raw SSH key.
    add_steps = journal.list_events(scope_kind="session", scope_id="sess-a09-add", kind="add.step")
    assert len(add_steps) == 1
    assert add_steps[0].payload["step"] == "inspection"
    assert add_steps[0].payload["outcome"] == "access_lost"
    assert_no_secrets(add_steps[0].payload)
    assert RAW_KEY_SECRET_LINE not in str(add_steps[0].payload)
    assert "[REDACTED]" in add_steps[0].payload["reason"]


# ---------------------------------------------------------------------------
# 2. Parity of `dispatch_turn` (sync) and `adispatch_turn` (async)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dispatch_and_adispatch_parity_admitted_validation_quota_and_errors(
    tmp_path: Path,
) -> None:
    """Sync `dispatch_turn` and async `adispatch_turn` match identically across all dispatch paths."""
    engine, _, journal = make_sqlite_env(tmp_path, "a09_dispatch_parity.sqlite")
    servers = project_orchestrator_servers(_sample_servers())
    orch_tools = build_tools("orchestrator")
    local_tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    fixed_ts = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)

    def _new_work_state(sid: str) -> WorkGraphState:
        return WorkGraphState.start(
            thread_id=sid,
            prompt="Что с сервером?",
            received_at=fixed_ts,
            servers=servers,
        )

    def _new_local_state(sid: str) -> LocalAgentRunState:
        return LocalAgentRunState.new_run(
            thread_id=sid,
            run_id=f"run-{sid}",
            parent_call_id="c-parent-1",
            prompt="Проверь нагрузку",
            server_record={
                "full-desc": "Linux сервер",
                "tags-full-desc": {"host": "Ubuntu 24.04"},
            },
            server_tags=("host",),
            server_id="srv-1",
        )

    # --- Case A: Admitted role action (`answer-user`) ---
    ws_sync = _new_work_state("sess-parity-admitted-sync")
    ws_async = _new_work_state("sess-parity-admitted-async")
    sink_sync = InMemoryDispatchEventSink()
    sink_async = InMemoryDispatchEventSink()
    reply_ok = tool_reply("answer-user", {"text": "Нагрузка в норме."}, call_id="c-ok-1")

    dec_sync = dispatch_turn(
        reply_ok,
        state=ws_sync,
        tools=orch_tools,
        servers=servers,
        event_sink=sink_sync,
        meta=TurnMetadata(session_id=ws_sync.thread_id, turn_id="t1", model_call_id="mc-1", ts=fixed_ts),
    )
    dec_async = await adispatch_turn(
        reply_ok,
        state=ws_async,
        tools=orch_tools,
        servers=servers,
        event_sink=sink_async,
        meta=TurnMetadata(session_id=ws_async.thread_id, turn_id="t1", model_call_id="mc-1", ts=fixed_ts),
    )
    assert dec_sync.kind == dec_async.kind == "wait"
    assert dec_sync.wait_kind == dec_async.wait_kind == "prompt"
    assert dec_sync.action_name == dec_async.action_name == "answer-user"
    assert dec_sync.quota_deducted == dec_async.quota_deducted is True
    assert dec_sync.consecutive_failures == dec_async.consecutive_failures == ConsecutiveFailures(0, 0)
    assert ws_sync.quotas == ws_async.quotas
    assert [e.kind for e in sink_sync.events] == [e.kind for e in sink_async.events] == [
        "tool.started",
        "tool.finished",
    ]

    # --- Case B: Validation refusal (invalid schema args) + JournalStore SLI parity ---
    ws_val_sync = _new_work_state("sess-parity-val-sync")
    ws_val_async = _new_work_state("sess-parity-val-async")
    reply_bad = tool_reply("answer-user", {"text": ""}, call_id="c-bad-1")

    dec_val_sync = dispatch_turn(
        reply_bad,
        state=ws_val_sync,
        tools=orch_tools,
        servers=servers,
        event_sink=JournalStoreDispatchSink(journal),
        meta=TurnMetadata(
            session_id=ws_val_sync.thread_id,
            turn_id="t-val",
            model_call_id="mc-val-sync",
            ts=fixed_ts,
        ),
    )
    dec_val_async = await adispatch_turn(
        reply_bad,
        state=ws_val_async,
        tools=orch_tools,
        servers=servers,
        event_sink=JournalStoreDispatchSink(journal),
        meta=TurnMetadata(
            session_id=ws_val_async.thread_id,
            turn_id="t-val",
            model_call_id="mc-val-async",
            ts=fixed_ts,
        ),
    )
    assert dec_val_sync.kind == dec_val_async.kind == "retry"
    assert dec_val_sync.format_valid == dec_val_async.format_valid is False
    assert dec_val_sync.fmt_json == dec_val_async.fmt_json is True
    assert dec_val_sync.fmt_schema == dec_val_async.fmt_schema is False
    assert dec_val_sync.diagnostic == dec_val_async.diagnostic
    assert dec_val_sync.problem == dec_val_async.problem
    assert dec_val_sync.consecutive_failures == dec_val_async.consecutive_failures == ConsecutiveFailures(1, 0)
    assert ws_val_sync.active_diagnostic == ws_val_async.active_diagnostic

    sli_sync = read_dispatch_validations(engine, ws_val_sync.thread_id)
    sli_async = read_dispatch_validations(engine, ws_val_async.thread_id)
    assert len(sli_sync) == len(sli_async) == 1
    assert (
        sli_sync[0].format_valid,
        sli_sync[0].fmt_json,
        sli_sync[0].fmt_schema,
        sli_sync[0].executed,
        sli_sync[0].first_problem,
    ) == (
        sli_async[0].format_valid,
        sli_async[0].fmt_json,
        sli_async[0].fmt_schema,
        sli_async[0].executed,
        sli_async[0].first_problem,
    )

    # --- Case C: Quota refusal (`delegate_remaining == 0`) + JournalStore SLI parity ---
    ws_q_sync = _new_work_state("sess-parity-quota-sync")
    ws_q_async = _new_work_state("sess-parity-quota-async")
    ws_q_sync.quotas.delegate_remaining = 0
    ws_q_async.quotas.delegate_remaining = 0
    reply_del = tool_reply(
        "delegate",
        {"server-name": "web-01", "prompt": "Проверь CPU"},
        call_id="c-del-q",
    )

    dec_q_sync = dispatch_turn(
        reply_del,
        state=ws_q_sync,
        tools=orch_tools,
        servers=servers,
        event_sink=JournalStoreDispatchSink(journal),
        meta=TurnMetadata(
            session_id=ws_q_sync.thread_id,
            turn_id="t-q",
            model_call_id="mc-q-sync",
            ts=fixed_ts,
        ),
    )
    dec_q_async = await adispatch_turn(
        reply_del,
        state=ws_q_async,
        tools=orch_tools,
        servers=servers,
        event_sink=JournalStoreDispatchSink(journal),
        meta=TurnMetadata(
            session_id=ws_q_async.thread_id,
            turn_id="t-q",
            model_call_id="mc-q-async",
            ts=fixed_ts,
        ),
    )
    assert dec_q_sync.kind == dec_q_async.kind == "retry"
    assert dec_q_sync.format_valid == dec_q_async.format_valid is True
    assert dec_q_sync.executed == dec_q_async.executed is False
    assert dec_q_sync.diagnostic == dec_q_async.diagnostic
    assert dec_q_sync.problem == dec_q_async.problem
    assert dec_q_sync.consecutive_failures == dec_q_async.consecutive_failures == ConsecutiveFailures(0, 1)

    sli_q_sync = read_dispatch_validations(engine, ws_q_sync.thread_id)
    sli_q_async = read_dispatch_validations(engine, ws_q_async.thread_id)
    assert len(sli_q_sync) == len(sli_q_async) == 1
    assert (
        sli_q_sync[0].format_valid,
        sli_q_sync[0].executed,
        sli_q_sync[0].first_problem,
    ) == (
        sli_q_async[0].format_valid,
        sli_q_async[0].executed,
        sli_q_async[0].first_problem,
    )

    # --- Case D: Admitted handle call (sync vs async executor) & missing executor precondition ---
    ls_sync = _new_local_state("sess-parity-handle-sync")
    ls_async = _new_local_state("sess-parity-handle-async")
    reply_handle = tool_reply("host.now_resources", {}, call_id="c-h-1")
    obs = Observation(
        data=[{"cpu_pct": 12.5, "ram_pct": 44.0}],
        observed_at="2026-12-10T12:00:00Z",
        truncated=False,
    )

    def _sync_exec(_req: ActionExecutionRequest) -> Observation:
        return obs

    async def _async_exec(_req: ActionExecutionRequest) -> Observation:
        return obs

    dec_h_sync = dispatch_turn(
        reply_handle,
        state=ls_sync,
        tools=local_tools,
        executor=_sync_exec,
    )
    dec_h_async = await adispatch_turn(
        reply_handle,
        state=ls_async,
        tools=local_tools,
        executor=_async_exec,
    )
    assert dec_h_sync.kind == dec_h_async.kind == "continue"
    assert dec_h_sync.result_content == dec_h_async.result_content
    assert ls_sync.quotas.read_remaining == ls_async.quotas.read_remaining == 19

    # Missing executor raises InvalidStateError BEFORE quota deduction or tool.started.
    ls_no_exec_sync = _new_local_state("sess-no-exec-sync")
    ls_no_exec_async = _new_local_state("sess-no-exec-async")
    no_exec_sink = InMemoryDispatchEventSink()
    with pytest.raises(InvalidStateError):
        dispatch_turn(reply_handle, state=ls_no_exec_sync, tools=local_tools, executor=None, event_sink=no_exec_sink)
    with pytest.raises(InvalidStateError):
        await adispatch_turn(
            reply_handle, state=ls_no_exec_async, tools=local_tools, executor=None, event_sink=no_exec_sink
        )
    assert ls_no_exec_sync.quotas.read_remaining == 20
    assert ls_no_exec_async.quotas.read_remaining == 20
    assert no_exec_sink.events == []

    # --- Case E: Unexpected executor exception & CancelledError / JournalStorageError propagation ---
    ls_err_sync = _new_local_state("sess-err-sync")
    ls_err_async = _new_local_state("sess-err-async")
    err_sink_sync = InMemoryDispatchEventSink()
    err_sink_async = InMemoryDispatchEventSink()

    def _boom_sync(_req: ActionExecutionRequest) -> Observation:
        raise RuntimeError(f"executor crash {MULTI_LINE_SSH_KEY}")

    async def _boom_async(_req: ActionExecutionRequest) -> Observation:
        raise RuntimeError(f"executor crash {MULTI_LINE_SSH_KEY}")

    dec_e_sync = dispatch_turn(
        reply_handle, state=ls_err_sync, tools=local_tools, executor=_boom_sync, event_sink=err_sink_sync
    )
    dec_e_async = await adispatch_turn(
        reply_handle, state=ls_err_async, tools=local_tools, executor=_boom_async, event_sink=err_sink_async
    )
    assert dec_e_sync.kind == dec_e_async.kind == "close"
    assert dec_e_sync.close_reason == dec_e_async.close_reason == "internal_error"
    assert dec_e_sync.system_error_step == dec_e_async.system_error_step == "execute:host.now_resources"
    assert dec_e_sync.system_error_detail == dec_e_async.system_error_detail
    assert "BEGIN OPENSSH PRIVATE KEY" not in (dec_e_sync.system_error_detail or "")
    assert [e.kind for e in err_sink_sync.events] == [e.kind for e in err_sink_async.events] == [
        "tool.started",
        "system.error",
    ]

    async def _cancelled_exec(_req: ActionExecutionRequest) -> Observation:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await adispatch_turn(
            reply_handle,
            state=_new_local_state("sess-cancel"),
            tools=local_tools,
            executor=_cancelled_exec,
        )

    def _journal_boom(_req: ActionExecutionRequest) -> Observation:
        raise JournalStorageError("db down")

    with pytest.raises(JournalStorageError):
        dispatch_turn(reply_handle, state=_new_local_state("sess-jerr-sync"), tools=local_tools, executor=_journal_boom)
    with pytest.raises(JournalStorageError):
        await adispatch_turn(
            reply_handle, state=_new_local_state("sess-jerr-async"), tools=local_tools, executor=_journal_boom
        )


# ---------------------------------------------------------------------------
# 3. Unified `_handle_delegate_exception` in `work_graph.py`
# ---------------------------------------------------------------------------


def test_handle_delegate_exception_direct_unit() -> None:
    """Direct unit verification of `_handle_delegate_exception` redaction, event emission, and close state."""
    servers = project_orchestrator_servers(_sample_servers())
    fixed_ts = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    ws = WorkGraphState.start(
        thread_id="sess-del-unit",
        prompt="Проверь веб",
        received_at=fixed_ts,
        servers=servers,
    )
    target = ResolvedDelegateTarget(
        server_name="web-01",
        ip="192.0.2.10",
        tags=("host", "web"),
        raw_prompt="Проверь CPU",
        delegation_prompt="Проверь CPU",
        server_id="srv-web-01",
    )
    pending = PendingDelegateCall(
        call_id="c-del-1",
        turn_id="turn-1",
        model_call_id="mc-1",
        arguments={"server-name": "web-01", "prompt": "Проверь CPU"},
        target=target,
        quota_deducted=True,
    )
    sink = InMemoryDispatchEventSink()
    meta = TurnMetadata(
        session_id=ws.thread_id,
        turn_id=pending.turn_id,
        model_call_id=pending.model_call_id,
        server_id=target.server_id,
        ts=fixed_ts,
    )

    update = _handle_delegate_exception(
        RuntimeError(f"boom with key {MULTI_LINE_SSH_KEY}"),
        ws=ws,
        pending=pending,
        event_sink=sink,
        meta=meta,
    )

    assert ws.closed_reason == "internal_error"
    assert update["close_reason"] == "internal_error"
    assert update["step_name"] == "execute:delegate"
    assert update["next_route"] == "end"
    assert update["pending_delegate"] is None
    assert len(sink.events) == 1
    ev = sink.events[0]
    assert ev.kind == "system.error"
    assert ev.role == "orchestrator"
    assert ev.call_id == "c-del-1"
    assert ev.payload["step"] == "execute:delegate"
    assert ev.payload["exception_type"] == "RuntimeError"
    assert "BEGIN OPENSSH PRIVATE KEY" not in ev.payload["detail"]
    assert "[REDACTED_PRIVATE_KEY]" in ev.payload["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize("path_kind", ["custom_delegate_handler", "real_subgraph_path"])
async def test_work_graph_delegate_exception_parity_across_both_branches(
    tmp_path: Path,
    path_kind: str,
) -> None:
    """Both delegation branches (Path A custom handler & Path B real A-04 subgraph) degrade identically."""
    _, _, journal = make_sqlite_env(tmp_path, f"a09_del_{path_kind}.sqlite")
    client = ScriptedAttemptClient(
        [
            tool_reply(
                "delegate",
                {"server-name": "web-01", "prompt": "Проверь CPU"},
                call_id="c-del-branch",
            )
        ]
    )
    runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)

    if path_kind == "custom_delegate_handler":
        def _failing_handler(_req: Any) -> Any:
            raise RuntimeError(f"custom delegate crash {MULTI_LINE_SSH_KEY}")

        deps = WorkGraphDeps(
            turn_runner=runner,
            journal=journal,
            delegate_handler=_failing_handler,
            utc_now=step_utc_clock(),
            is_fixture=True,
            fixture_ref="a09-del-path-a",
        )
    else:
        def _failing_projection_loader(_target: Any) -> Any:
            raise RuntimeError(f"subgraph resolve crash {MULTI_LINE_SSH_KEY}")

        deps = WorkGraphDeps(
            turn_runner=runner,
            journal=journal,
            local_agent_projection_loader=_failing_projection_loader,
            utc_now=step_utc_clock(),
            is_fixture=True,
            fixture_ref="a09-del-path-b",
        )

    graph = compile_work_graph(deps)
    session_id = f"sess-del-{path_kind}"
    with client.strict_queue():
        result = await graph.ainvoke(
            {
                "session_id": session_id,
                "initial_prompt": "Проверь CPU на web-01",
                "initial_prompt_received_at": "2026-12-10T12:00:00Z",
                "servers": _sample_servers(),
            },
            config={"configurable": {"thread_id": session_id}},
        )

    assert result["close_reason"] == "internal_error"
    assert result["step_name"] == "execute:delegate"
    assert result["next_route"] == "end"
    assert result["pending_delegate"] is None

    sys_errs = journal.list_events(scope_kind="session", scope_id=session_id, kind="system.error")
    assert len(sys_errs) == 1
    payload = sys_errs[0].payload
    assert payload["step"] == "execute:delegate"
    assert payload["exception_type"] == "RuntimeError"
    assert_no_secrets(payload)
    assert "BEGIN OPENSSH PRIVATE KEY" not in str(payload)
    assert "[REDACTED_PRIVATE_KEY]" in payload["detail"]


@pytest.mark.asyncio
async def test_work_graph_delegate_propagates_journal_storage_error_and_cancellation(
    tmp_path: Path,
) -> None:
    """`JournalStorageError` and task cancellation propagate untouched out of both `execute_delegate` paths."""
    _, _, journal = make_sqlite_env(tmp_path, "a09_prop.sqlite")

    # 1. `JournalStorageError` propagates out of both Path A (custom handler) and Path B (subgraph path).
    for use_custom_handler in (True, False):
        client = ScriptedAttemptClient(
            [
                tool_reply(
                    "delegate",
                    {"server-name": "web-01", "prompt": "Проверь CPU"},
                    call_id="c-del-prop",
                )
            ]
        )
        runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)

        def _raise_jerr(_arg: Any) -> Any:
            raise JournalStorageError("db locked")

        deps = WorkGraphDeps(
            turn_runner=runner,
            journal=journal,
            delegate_handler=_raise_jerr if use_custom_handler else None,
            local_agent_projection_loader=None if use_custom_handler else _raise_jerr,
            utc_now=step_utc_clock(),
            is_fixture=True,
        )
        graph = compile_work_graph(deps)
        sid = f"sess-prop-jerr-{use_custom_handler}"
        with pytest.raises(JournalStorageError):
            await graph.ainvoke(
                {
                    "session_id": sid,
                    "initial_prompt": "Проверь CPU на web-01",
                    "initial_prompt_received_at": "2026-12-10T12:00:00Z",
                    "servers": _sample_servers(),
                },
                config={"configurable": {"thread_id": sid}},
            )
        assert journal.list_events(scope_kind="session", scope_id=sid, kind="system.error") == []

    # 2. Real asyncio task cancellation propagates `asyncio.CancelledError` without emitting `system.error`.
    for use_custom_handler in (True, False):
        entered = asyncio.Event()
        gate = asyncio.Event()

        client = ScriptedAttemptClient(
            [
                tool_reply(
                    "delegate",
                    {"server-name": "web-01", "prompt": "Проверь CPU"},
                    call_id="c-del-cancel",
                )
            ]
        )
        runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)

        async def _blocking_delegate(
            _req: Any,
            *,
            _entered: asyncio.Event = entered,
            _gate: asyncio.Event = gate,
        ) -> str:
            _entered.set()
            await _gate.wait()
            return "unreachable"

        class _BlockingReader:
            def __init__(self, entered_ev: asyncio.Event, gate_ev: asyncio.Event) -> None:
                self._entered = entered_ev
                self._gate = gate_ev

            async def before_delegate(self, *, timeout_s: float = 30.0) -> None:
                self._entered.set()
                await self._gate.wait()

        blocking_reader = _BlockingReader(entered, gate)
        deps = WorkGraphDeps(
            turn_runner=runner,
            journal=journal,
            delegate_handler=_blocking_delegate if use_custom_handler else None,
            local_agent_projection_loader=(
                None
                if use_custom_handler
                else lambda _t: {
                    "full-desc": "Linux сервер",
                    "tags-full-desc": {"host": "Ubuntu 24.04"},
                    "tags": ["host"],
                }
            ),
            host_reader_factory=None if use_custom_handler else (lambda _t, _c, r=blocking_reader: r),  # type: ignore[arg-type,misc,return-value]
            utc_now=step_utc_clock(),
            is_fixture=True,
        )
        graph = compile_work_graph(deps)
        sid = f"sess-prop-cancel-{use_custom_handler}"
        task = asyncio.create_task(
            graph.ainvoke(
                {
                    "session_id": sid,
                    "initial_prompt": "Проверь CPU на web-01",
                    "initial_prompt_received_at": "2026-12-10T12:00:00Z",
                    "servers": _sample_servers(),
                },
                config={"configurable": {"thread_id": sid}},
            )
        )
        await asyncio.wait_for(entered.wait(), timeout=5.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert journal.list_events(scope_kind="session", scope_id=sid, kind="system.error") == []


# ---------------------------------------------------------------------------
# 4. Explicit `__all__` export hygiene & logging hygiene
# ---------------------------------------------------------------------------


SIX_SUBMODULES = ("actions", "context", "projections", "roles", "serialization", "state")


def test_six_submodules_explicit_all_hygiene() -> None:
    """All 6 core submodules expose explicit, complete, duplicate-free `__all__` without `_` helpers.

    Also enforces the AG-02 PEP 562 lazy export invariant on `stackhand/agents/__init__.py`:
    zero eager relative submodule imports at top level, and 100% parity between `_EXPORTS`,
    `__all__`, and `if TYPE_CHECKING:` stubs.
    """
    init_source = (AGENTS_DIR / "__init__.py").read_text(encoding="utf-8")
    init_tree = ast.parse(init_source)

    # Zero eager relative submodule imports at module top level (PEP 562 lazy package barrel).
    eager_relative = [
        node.module
        for node in init_tree.body
        if isinstance(node, ast.ImportFrom) and node.level >= 1
    ]
    assert not eager_relative, (
        f"stackhand/agents/__init__.py must not eagerly import submodules: {eager_relative}"
    )

    # Extract `if TYPE_CHECKING:` stubs and verify 100% parity with `_EXPORTS` and `__all__`.
    tc_exports: dict[str, tuple[str, str]] = {}
    for node in init_tree.body:
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "TYPE_CHECKING"
        ):
            for stmt in node.body:
                if isinstance(stmt, ast.ImportFrom) and stmt.level == 1 and stmt.module:
                    for alias in stmt.names:
                        export_name = alias.asname or alias.name
                        tc_exports[export_name] = (f".{stmt.module}", alias.name)

    lazy_exports: dict[str, tuple[str, str]] = agents_pkg._EXPORTS
    assert isinstance(lazy_exports, dict) and lazy_exports
    assert lazy_exports == tc_exports, (
        "stackhand/agents/__init__.py `_EXPORTS` and `if TYPE_CHECKING:` stubs drifted: "
        f"only_in_exports={sorted(set(lazy_exports) - set(tc_exports))}, "
        f"only_in_tc={sorted(set(tc_exports) - set(lazy_exports))}"
    )
    assert set(agents_pkg.__all__) == set(lazy_exports), (
        "stackhand/agents/__init__.py `__all__` and `_EXPORTS` keys drifted"
    )

    reexports_by_mod: dict[str, set[str]] = {mod: set() for mod in SIX_SUBMODULES}
    for export_name, (rel_mod, attr_name) in lazy_exports.items():
        mod_short = rel_mod.lstrip(".")
        if mod_short in reexports_by_mod:
            assert export_name == attr_name
            reexports_by_mod[mod_short].add(attr_name)

    for mod_name in SIX_SUBMODULES:
        assert reexports_by_mod[mod_name], f"Expected re-exports from stackhand.agents.{mod_name}"
        mod = importlib.import_module(f"stackhand.agents.{mod_name}")
        assert hasattr(mod, "__all__"), f"stackhand.agents.{mod_name} must define __all__"
        exported = mod.__all__
        assert isinstance(exported, list), f"{mod_name}.__all__ must be a list"
        assert len(exported) == len(set(exported)), f"{mod_name}.__all__ contains duplicates"

        # Every symbol in __all__ exists on the module and is public (not leading underscore).
        for sym in exported:
            assert isinstance(sym, str) and sym
            assert not sym.startswith("_"), f"Private symbol {sym!r} must not be in {mod_name}.__all__"
            assert hasattr(mod, sym), f"{mod_name}.__all__ lists missing symbol {sym!r}"

        # 100% of top-level public AST definitions in the module are exported in __all__.
        mod_tree = ast.parse((AGENTS_DIR / f"{mod_name}.py").read_text(encoding="utf-8"))
        ast_public: set[str] = set()
        for node in mod_tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not node.name.startswith("_"):
                    ast_public.add(node.name)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and not target.id.startswith("_"):
                        ast_public.add(target.id)
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and not node.target.id.startswith("_")
            ):
                ast_public.add(node.target.id)

        assert set(exported) == ast_public, (
            f"{mod_name}.__all__ mismatch vs public AST symbols: "
            f"missing={sorted(ast_public - set(exported))}, extra={sorted(set(exported) - ast_public)}"
        )

        # 100% of symbols re-exported by `stackhand.agents.__init__` are in submodule's `__all__`.
        missing_reexports = reexports_by_mod[mod_name] - set(exported)
        assert not missing_reexports, (
            f"{mod_name}.__all__ missing symbols re-exported by stackhand.agents: {sorted(missing_reexports)}"
        )
        for sym in reexports_by_mod[mod_name]:
            assert hasattr(agents_pkg, sym), f"stackhand.agents missing re-export {sym!r}"


def test_live_l40_prompts_uses_logging_not_print() -> None:
    """`test_live_l40_prompts_a07.py` must use `logging` instead of raw `print(...)`."""
    path = REPO_ROOT / "pytests" / "agents" / "test_live_l40_prompts_a07.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    print_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "print"
    ]
    assert not print_calls, f"Found forbidden print() call(s) in {path.name}"

    has_get_logger = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "getLogger"
        for node in ast.walk(tree)
    )
    has_logger_info = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "info"
        for node in ast.walk(tree)
    )
    assert has_get_logger and has_logger_info
