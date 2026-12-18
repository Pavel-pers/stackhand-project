# Group A — Progress Journal

## Current Status
- **Active Wave:** **Wave `A-14` (CP-O1 Finding 4 / `O-01-T02`: Distinct `install_operation_id` vs `preflight_operation_id` in `add_graph.py`)** — **COMPLETED & ready for merge into `main`!**
- **Code Branch:** `group-A-code` @ `6505c99` (cleanly merged with `main@effe3bf`, incl. live `U-P13` `19e0ef7`)
- **Docs Branch:** `group-A-docs` (journals updated for Wave `A-14`)
- **Owned Paths:** `stackhand/agents/`, `pytests/agents/`

## Phase Roadmap & History (18/18 Planned Tasks + Post-A-07 & Observability Waves)

| Phase | Tasks | Status | Code Commit | Base `main` | Notes |
|---|---|---|---|---|---|
| `A-01` | A01, A02 | **Merged** (`4fdf7d4`) | `5fdf256` | `eb2e0c4` | 47/47 Group A, 151/151 repo, `ruff` & `mypy` clean |
| `A-02` | A03–A05 | **Merged** (`fdc647a`) | `0682512` | `dc498df` | 110/110 Group A, 383/383 repo, `ruff` & `mypy` clean; closed `DC-A01-02b` |
| `A-03` | A06, A09, A13 | **Merged** (`5a87d6b`) | `03d1c13` | `de44c12` | 144/144 Group A, 466/466 repo, `ruff` & `mypy` clean; closed `DC-A02-01` |
| `A-04` | A07, A08, A14 | **Merged** (`6ac1ce4`) | `abd0b89` | `4c7c1b8` | 170/170 Group A, full repo green, `ruff` & `mypy` clean; closed `DC-A03-03` & `DC-A02-02a` |
| `A-05` | A10, A11, A15, A16 | **Merged** (`11fd6ea`) | `c033749` | `d6dd5ad` | 201/201 Group A, 617/617 repo, `ruff` & `mypy` clean; closed `DC-A02-02b` |
| `A-06` | A12 | **Merged** (`0a71740`) | `c60678f` | `a385461` | 236/236 Group A, 710/710 repo, `ruff` & `mypy` clean; closed `DC-A05-01` + `H-P5` guard |
| `A-07` | A17, A18 | **Merged** (`68b70c2`) | `2cd33f7` | `b2564be` | 258/258 offline Group A + 4/4 live L40 (9/9 turns `format_valid=True`), 805/805 full repo offline, `ruff` & `mypy` clean; closed `DC-A04-02`, `DC-A03-02`, `DC-A04-01`, `DC-A05-02`, local real-`H-P6` `DC-A06-01` + `AD-016` |
| `A-E17-Opt` | `context.py` fix + `actions.py` + 3 candidates | **Merged** (`392d1bf`) | `392d1bf` | `deb7419` | 267/267 offline Group A, 913/913 full repo CPU-only, `ruff` & `mypy` clean (56 files); 3 candidate sets screened live in `E-F08` |
| `A-09` | Audit hygiene & dedup (`add_graph`, `executor`, `work_graph`, `__all__`, casts, logging) | **Merged** (`26ab274`) | `26ab274` | `8478929` | 278/278 offline Group A, 934/934 full repo CPU-only, `ruff` & `mypy` clean (57 files); 0 diff on prompts |
| `A-10` | Promote `cand_3_compact_zeroshot` + 3 cherry-picks; adopt public `build_manifest_for_intent` | **Merged** (`bd0c79a`) | `bd0c79a` | `17a1452` | 281/281 offline Group A + 153/153 `eval`+`integration`, `ruff` & `mypy` clean (57 files); default prompt tokens 6,023 → 4,479 (-25.6%); 0 `_build_manifest_for_intent` calls |
| `A-11` | Public `SessionBudgetRegistry.clear()` for `U-P10` / Group S eval sandbox reset | **Merged** (`6350c7c`) | `6350c7c` | `b6ab3aa` | 283/283 offline Group A + 26/26 cross-group consumer tests, `ruff` & `mypy` clean (57 files) |
| `A-12` | `O-02` & `O-03` (+ `04.6` replay sentinel) per `RD-008` / `OD-002` | **Merged** (`83fa4ab`) | `3bc503e` | `8dfd00b` | 296/296 offline Group A, 1235/1235 full repo CPU-only, `ruff` & `mypy` clean (59 files) |
| `A-13` | `O-04` LangGraph replay seams (`04.2`, `04.5`, `04.6`) + CP-O1 `O-03-T11` delegate span fix | **Merged** (`12dcc19`) | `a3d3455` | `0a4c91a` | 309/309 offline Group A, 115/115 cross-group replay/observability/app/integration, `ruff` & `mypy` clean (60 files); closed `DC-AObs-01` |
| `A-14` | CP-O1 Finding 4 (`O-01-T02`): distinct `install_operation_id` vs `preflight_operation_id` in `add_graph` + 19 `U-P13` test updates | **Completed (awaiting merge)** | `6505c99` | `effe3bf` | **313/313 offline Group A + 51/51 live `U-P13` cross-group (`install_u09`, `o01`, `outcomes_u11`, `cp2`)**, `ruff` & `mypy` clean (60 files) |

## Latest Wave Verification Summary (`A-14`, `6505c99` on `main@effe3bf`, CPU-only)
- **Strict Separation of `preflight_operation_id` vs `install_operation_id` (`stackhand/agents/add_graph.py`, `AD-025`):**
  - Added `preflight_operation_id: str | None` to `AddLangGraphState`, `AddGraphDeps`, `AddConsentPayload`, `create_initial_add_state(...)` (exported from `stackhand.agents`), and `if TYPE_CHECKING:` on `@runtime_checkable _AddRuntimeProtocol` (read via `getattr` so `isinstance` works pre- and post-`U-P13`).
  - `_resolve_preflight_operation_id` reads strictly from `state`/`runtime`/`deps` (NEVER copying `operation_id`); `_resolve_install_operation_id` & `_mint_distinct_install_operation_id` guarantee a stable `install_operation_id != preflight_operation_id` (via `deps.operation_id_factory` or `f"op-install-{uuid4().hex}"`) persisted across `init_session` -> `wait_card(confirm)` -> `install_toolkit` -> `save_server`, and `save_server` rejects forged `verified.operation_id == preflight_operation_id`.
  - Updated all 19 pre-existing `pytests/agents/` tests across 5 files (using `resolve_session_install_operation_id` in `helpers_a06.py`) + added 4 new `A-14 / O-01-T02` tests; verified live against merged `U-P13` (`main@effe3bf`) on first run!
- **Automated Verification (`6505c99` on `main@effe3bf`, 100% CPU-only):**
  - `git merge --no-edit main` → fast-forward to `effe3bf` (`U-P13`), clean
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 60 source files`
  - `pytest pytests/agents --disable-warnings -r s` → **`313 passed, 4 skipped in 31.87s`**
  - `pytest -q pytests/app/test_install_u09.py pytests/app/test_o01_observability.py pytests/app/test_outcomes_u11.py pytests/integration/test_cp2_fullstack_two_paths.py --disable-warnings -r s` → **`51 passed in 11s`**.

## Latest Wave Verification Summary (`A-13`, `a3d3455` on `main@0a4c91a`, CPU-only)
- **`04.2` Second-Prompt Work-Graph Seeding & Deterministic Factories (`work_graph.py`, `local_agent.py`, `add_graph.py`, `observability.py`, `dispatch.py`, `runtime.py`, `AD-024`):**
  - Added `SeededWaitPromptSnapshot` and `seed_work_graph_at_wait_prompt(graph, config, snapshot_state, *, expected_wait_id=None, enter_interrupt=False)` empirically verified on pinned `langgraph==1.3.1` (`aupdate_state(..., as_node="prepare_wait")` -> `next == ("wait_prompt",)`, verified `wait_kind`, `wait_id`, `quotas`, both direct `Command(resume=...)` and `enter_interrupt=True` pause-before-resume).
  - Added optional deterministic factories (`clock_fn`, `run_id_factory`, `turn_id_factory`, `model_call_id_factory`, `call_id_factory`, `wait_id_factory`, `operation_id_factory`, `server_id_factory`), `make_replay_sequence_factory` / `ReplaySequenceExhaustedError`, and `invoke_flexible_id_factory` verified live against `stackhand.observability.replay_bundle.{StrictReplayIdQueue,StrictSequenceClock}`.
- **`04.5` Context-Aware Handle Replay & `04.6` Full 4-Stage `ReplaySentinelCredentials` (`executor.py`, `local_agent.py`, `work_graph.py`, `add_graph.py`, `AD-024`):**
  - Added `HandleReplayCallContext` + `replay_handle_handler` / `FixtureHandleOverride.context_handler` across `LocalHandleDispatcher` and `InspectorHandleDispatcher`, propagating exact `(scope_kind, scope_id, run_id, call_id, parent_call_id, turn_id, model_call_id, server_id, role, handle_name, arguments)` AFTER `validate_handle_arguments` (`03.5`), NEVER falling back to live `HandleExecutor`, and propagating replay mismatch/exhaustion exceptions cleanly out of `executor.py` / `runtime.py` / `work_graph.py` (`is_replay_propagating_exception`).
  - Enabled offline `host_reader_factory` routing in `work_graph.py:execute_delegate` without requiring live SSH keys (`O-04-T04`: pre-launch `TransportFailure` -> `infra` + 0 child runs; success -> real `local_agent` subgraph) and full 4-stage `ReplaySentinelCredentials` flow in `add_graph.py` (`inspector_turn` -> `verify_manifest_rights` -> `install_toolkit` -> `save_server`, `O-04-T05`).
- **CP-O1 `O-03-T11` Delegate Span Fix (`work_graph.py:execute_delegate`, `AD-024`):**
  - Deferred `turn_sink.on_close_interrupted_tool_span(..., closed_event_id=None)` to standalone (`runtime is None`) runs so `SessionManager`-managed (`runtime is not None`) runs let `JournalStore._finalize_telemetry_after_append` stamp the exact `stackhand.closed_event_id == session_closed_ev.event_id` on the exported `delegate` TOOL span (verified live with `InMemorySpanExporter`).
- **Automated Verification (`a3d3455` on `main@0a4c91a`, 100% CPU-only):**
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 60 source files`
  - `pytest pytests/agents --disable-warnings -r s` → **`309 passed, 4 skipped in 29.73s`** (4 skipped = opt-in `STACKHAND_LIVE_L40=1`)
  - Cross-group (`test_o04_replay_seams.py`, `test_observability_o02_o03.py`, `pytests/observability`, `pytests/eval/test_replay.py`, `pytests/app/test_replay.py`, `pytests/app/test_o01_observability.py`, `pytests/integration`) → **`115 passed in 8.89s`**.

## Latest Wave Verification Summary (`A-12`, `3bc503e` on `main@8dfd00b`, CPU-only)
- **Role Turns, Parent Context & State Observations (`stackhand/agents/{observability,runtime,projections,work_graph,local_agent,add_graph}.py`, `AD-023`):**
  - Added `stackhand/agents/observability.py` directly importing `stackhand.observability.contracts` (`TelemetryParentContext`, `normalize_role_name`, `ReplaySentinelCredentials`, `SshAttemptRecord`, `ToolClass`) and `stackhand.handles.telemetry` (`collect_ssh_attempts`, `SshConnectAttempt`, `HandleTelemetryMeta`, `HandleExecutionOutcome`, `build_validation_error_meta`).
  - Extracted shared `begin_role_turn(...) -> RoleTurnHandle` (re-exported from `stackhand.agents`) called AFTER closed-session guard and BEFORE `assemble_*_input` (usable by both graphs and `eval/runner.py` `node-isolate`/`system`), emitting `turn.started`/`turn.finished`/`state.read`/`state.write` with normalized `"local"` role, zero SSH keys, and 1 turn + `system.error` + 0 POSTs on context-assembly failure (`O-02-T06`). `wait_*` nodes add 0 turns.
  - Added `InspectorArtifact.artifact_version` + `submit_call_id` (`02.2`), staged Curator `current_card` (`proposed` -> `applied`/`rejected`) with `confirmation_remaining` + `shown_cards` rollback until `verify_manifest_rights` passes, and `last_card` `rejected` state write (`O-02-T12`).
  - Strengthened `compose_turn_observers` / `compose_dispatch_sinks` / `compose_agent_run_sinks` / `compose_turn_event_sinks` to flatten nested composites and deduplicate by `id(item)` and `id(store)` (`02.3`).
- **Delegation, `wire_str`, SSH Telemetry, `03.5` Fix, `O-03-T08` Guard & `04.6` Sentinel (`executor.py`, `local_agent.py`, `work_graph.py`, `add_graph.py`, `AD-023`):**
  - Enriched `agent.finished` with top-level `outcome`, `escalation_kind`, `close_reason`, `closed_event_id`, `duration_ns`; on subgraph `model_limit` (`O-03-T11`), emits 0 synthetic `tool.finished`/escalations and calls `journal.close_interrupted_tool_span(...)`.
  - Captured exact pre-`_canonical_json` `wire_str` (`ExecutedActionEvent.result_content == ToolMessage.content == wire_str`), `tool_class` (5 classes), monotonic `duration_ns`, allowlisted `safe_input`/`safe_output`, and `H-P14` `telemetry_meta` + `SshConnectAttempt` forwarding (`collect_ssh_attempts(observer=...)`) with backward-compatible optional kwargs (`EvalJournalDispatchSink` safe).
  - Fixed `03.5` bug in `InspectorHandleDispatcher.execute` (early `invalid-param` now returns `is_fixture=False, fixture_ref=None`, 0 override calls — 100% parity with `LocalHandleDispatcher`).
  - Fixed critical `O-03-T08` bug in `add_graph.py:save_server`: compensation executes ONLY when `tx_completed and reconciled.status == "absent" and reconciled.can_compensate and intent_present and intent_server_id_matches and intent_operation_id_matches`, logging full `OD-002` `mandatory_inputs` & `commit_reconcile`/`commit_compensate` details in `add.step`.
  - Added `04.6` `ReplaySentinelCredentials` support ONLY when an offline replay adapter/installer is explicitly injected (strictly rejected on live `SystemToolkitInstaller`/`HostReader`; live `credentials=None` unchanged -> `internal_error`).
  - Updated `test_add_commit_reconcile_and_invariants_a12.py:502` per Senior U's heads-up to validate both pre-U and strict `SafeLogRecord` fallback logs cleanly.
- **Automated Verification (`3bc503e` on `main@8dfd00b`, 100% CPU-only):**
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 59 source files`
  - `pytest -v pytests/agents/test_observability_o02_o03.py --disable-warnings` → **`13 passed in 1.69s`**
  - `pytest pytests/agents --disable-warnings -r s` → **`296 passed, 4 skipped in 24.60s`** (4 skipped = opt-in `STACKHAND_LIVE_L40=1`)
  - `pytest -q --disable-warnings` (entire repo) → **`1235 passed, 6 skipped, 0 failed in 5m25s`**.

## Latest Wave Verification Summary (`A-11`, `6350c7c` on `main@b6ab3aa`, CPU-only)
- **Public Reset Contract (`stackhand/agents/runtime.py`, `AD-022`):**
  - Added public `SessionBudgetRegistry.clear(self) -> None` calling `self._budgets.clear()` (consistent with `SessionBudgetRegistry`'s lock-free single-threaded asyncio event-loop model shared with `SessionCallBudget`).
- **Automated Verification (`6350c7c`, 100% CPU-only):**
  - `git merge --no-edit main` → `Already up to date.` (`main@b6ab3aa`)
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 57 source files`
  - `pytest pytests/agents --disable-warnings` → **`283 passed, 4 skipped, 5 warnings in 22.47s`** (incl. 2 new tests in `test_budget_retry_preflight_a06.py`)
  - Cross-group consumers (`test_outcomes_u11.py`, `test_frontend_integration.py`, `test_cp1_vertical_slice.py`) → **`26 passed in 4.15s`**.

## Latest Wave Verification Summary (`A-10`, `bd0c79a` on `main@17a1452`, CPU-only)
- **Default Production Prompt Promotion (`stackhand/agents/prompts/{orchestrator,local_agent,inspector,curator}.md`, `AD-021`):**
  - Promoted `E-F08` empirical winner `cand_3_compact_zeroshot` (live L40 RB `20/21 = 95.2%` [+23.8 pp], Combined `23/38 = 60.5%`, 100% Axis 1 & Axis 2, `-13.9%` screening prompt tokens) merged with **only 3 surgical `cand_2_grounded` cherry-picks**: (a) user-facing hygiene (`ask-user`/replies free of internal server IDs, handle names, raw error codes), (b) strict grounding on empty/error/timeout handle returns (no fabrication/extrapolation, host reachability vs log permissions), (c) full delegation scope/windows + active Nginx/Apache HTTPS scope qualifier for TLS checks.
  - Real `Qwen3.8-27B` GGUF raw token counts (`ContextBudgetGate` `allowed=True` for all 4 roles):
    - `orchestrator`: `1,963 → 1,658` (-15.5%)
    - `local_agent`: `1,522 → 1,177` (-22.7%)
    - `inspector`: `1,013 → 810` (-20.0%)
    - `curator`: `1,525 → 834` (-45.3%)
    - **Total:** **`6,023 → 4,479` (-1,544 / -25.6% vs old baseline; -45.4% vs `cand_2_grounded`)**, 16/16 unique SHA-256 hashes, `candidates/**` untouched.
- **Public `H-P9` Manifest API Adoption (`stackhand/agents/add_graph.py`, `AD-021`):**
  - Replaced private `installer._build_manifest_for_intent(...)` (and private `_manifest_builder`/`_observation_profile_resolver` checks) with public `installer.build_manifest_for_intent(preview_intent)`. Verified **0** `_build_manifest_for_intent` references in `stackhand/agents/`.
- **Automated Verification (`bd0c79a`, 100% CPU-only):**
  - `git merge --no-edit main` → `Already up to date.` (`main@17a1452`)
  - `git diff main -- stackhand/agents/prompts/candidates/` → empty (0 changes)
  - `grep -rn "_build_manifest_for_intent" stackhand/agents/` → `0 matches`
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 57 source files`
  - `pytest -q pytests/agents --disable-warnings` → **`281 passed, 4 skipped, 0 failed`**
  - `pytest -q pytests/eval pytests/integration --disable-warnings` → **`153 passed, 0 failed`**.

## Latest Wave Verification Summary (`A-09`, `26ab274` on `main@8478929`, CPU-only)
- **Journal Safety & Secret Scrubbing (`stackhand/agents/add_graph.py`, `AD-020`):**
  - Unified all 10 pre-install `add.step` call sites onto `_safe_journal_add_step(..., credentials=_resolve_transport_credentials(deps, runtime), needs_reconciliation_on_failure=False)` with recursive `_scrub_value_for_credentials` and safe `JournalStorageError` handling; preserved `needs_reconciliation_on_failure=True` across all 16 A12 `install_toolkit`/`save_server` calls; removed duplicate `_record_add_step_safe`.
- **Sync/Async Dispatcher & Delegate Catch Dedup (`executor.py`, `work_graph.py`, `AD-020`):**
  - Extracted `_PreparedAdmittedExecution` + `_prepare_admitted_execution(...)` shared by `dispatch_turn` and `adispatch_turn`.
  - Extracted `_handle_delegate_exception(...)` shared by both `execute_delegate` exception branches (`custom_delegate_handler` & real A-04 subgraph), preserving `CancelledError` & `JournalStorageError` propagation.
- **Export & Type Hygiene (`actions.py`, `context.py`, `projections.py`, `roles.py`, `serialization.py`, `state.py`, `local_agent.py`, `acceptance.py`, `test_live_l40_prompts_a07.py`):**
  - Added explicit sorted `__all__` to all 6 submodules (verified 100% parity against AST definitions & `stackhand.agents` re-exports); removed 3 redundant `cast(...)` calls; replaced debug `print(...)` with `logging.getLogger(__name__).info(...)`.
- **Automated Verification (`26ab274`, 100% CPU-only):**
  - `git merge --no-edit main` → `Already up to date.` (`main@8478929`)
  - `git diff main -- stackhand/agents/prompts/` → empty (0 changes)
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 57 source files`
  - `pytest pytests/agents -v --disable-warnings` → **`278 passed, 4 skipped`** (incl. 11 new tests in `test_hygiene_and_dedup_a09.py`)
  - `pytest --disable-warnings` (entire repo) → **`934 passed, 4 skipped, 0 failed`** in `230.68s`.

## Latest Wave Verification Summary (`A-E17-Opt`, `392d1bf` on `main@deb7419`, CPU-only)
- **Bugfix (`stackhand/agents/context.py`, `AD-018`):**
  - Replaced JSON-serialized `RejectedAttemptEvent` in `AIMessage.content` (root cause of 100% of 27B orchestrator format failures and 41% of 35B-A3B format failures via JSON mimicking) with clean non-JSON Russian text via `format_rejected_attempt_summary(...)` (all 5 cases, escaped `<`/`>`/`&`/`{`/`}`, 0 `{`/`}`/`"arguments"`/`"count"`/`"name"`/`null`, 0 secret leaks).
  - Added recency-anchored tail diagnostic via `format_tail_rejection_marker(active_diagnostic)` (prefix `REJECTED_ACTION_MARKER`, compact summary without schema dump + `REJECTED_TAIL_INSTRUCTION`) ONLY on the tail rejected attempt while diagnostic is active; historical rejected attempts & post-acceptance turns revert cleanly to bare `REJECTED_ACTION_MARKER` (strict D1→D2→d3 isolation).
  - Coordinated proactively with Senior I (`group-I-code@0cb11f6`, merged in `main@deb7419`) on backwards-compatible `.startswith(REJECTED_ACTION_MARKER)` in `stand_check.py` & `test_scripted_and_interfaces.py`.
- **Action Descriptions (`stackhand/agents/actions.py`, `AD-019`):**
  - Strengthened all 11 `ROLE_ACTION_SPECS` descriptions to explicitly enforce native tool calling and warn that plain text outside a tool call is never delivered, with zero schema/parameter regressions.
- **3 Prompt Candidate Sets + Loader (`stackhand/agents/prompts/`, `AD-019`):**
  - Baseline `stackhand/agents/prompts/{orchestrator,local_agent,inspector,curator}.md` left **100% untouched**.
  - Created 12 candidate files under `stackhand/agents/prompts/candidates/{cand_1_bookended,cand_2_grounded,cand_3_compact_zeroshot}/` + `STACKHAND_PROMPT_CANDIDATE` env/kwarg loader (`load_prompt_set`, `list_prompt_candidates`, `resolve_prompt_candidate`, `AVAILABLE_PROMPT_CANDIDATES`).
  - Real `Qwen3.8-27B` GGUF `ContextBudgetGate` token counts across all 4 roles:
    - `baseline`: **6,023** (`orch=1963`, `local=1522`, `insp=1013`, `cur=1525`)
    - `cand_1_bookended`: **6,533** (`orch=2086`, `local=1764`, `insp=1282`, `cur=1401`)
    - `cand_2_grounded`: **8,198** (`orch=2805`, `local=2341`, `insp=1487`, `cur=1565`)
    - `cand_3_compact_zeroshot`: **3,641** (`orch=1328`, `local=938`, `insp=665`, `cur=710`) — **-55.6% vs `cand_2_grounded`**, **-39.5% vs `baseline`**.
- **Automated Verification (`392d1bf`, 100% CPU-only):**
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 56 source files`
  - `pytest pytests/agents -v --disable-warnings` → **`267 passed, 4 skipped`** (4 gated `STACKHAND_LIVE_L40=1` tests)
  - `pytest --disable-warnings` (entire repo) → **`913 passed, 4 skipped, 0 failed`** in `210.04s`.

## Final Verification Summary (Phase A-07)
- **Offline Automated Verification (`2cd33f7` on `main@b2564be`):**
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 55 source files`
  - `pytest pytests/agents -v --disable-warnings` → **`258 passed, 4 skipped`** (4 skips are strictly gated `STACKHAND_LIVE_L40=1` tests; 0 failed).
  - `pytest --disable-warnings` (entire repo: A-01..A-07, U-P1..U-P7, H-P1..H-P6, I-1..I-6 Pt1, E-F01..E-F05, CP1/CP2 integration) → **`805 passed, 4 skipped, 0 failed`**.
  - Covered all 15 check rows of `docs/plans/A/A-07.md`, `AD-016` out-of-the-box `SystemToolkitInstaller` auto-resolution, `WaitMismatchError` + all 5 wait-point kinds for Group E (`E11`/`E13`), `U14` replay export, and `build_i10_four_role_reference_inputs` for Group I (`I10`/`I11`, real `ContextBudgetGate` token counts: orchestrator `3,084`, local_agent `11,151`, local_agent+1-handle `11,220`, inspector `3,314`, curator `2,541` — all well under `57,344`).
- **Live L40 Ollama Verification (`STACKHAND_LIVE_L40=1`, `http://127.0.0.1:11434`, `stackhand-qwen38-27b:q8`, `think="low"`, Ollama `0.40.21`):**
  - **`4/4 passed` (9/9 live model turns `format_valid=True`, 0 prompt edits needed!)**:
    - `orchestrator.md` (`A13`): passport answer (0 `delegate`), `delegate("web-01")`, report turn preserving **both date and time** (`10 декабря 2026 в 06:15 UTC`, verifying CP1 UX fix live!), `24 %`, `worker`, 0 handle names.
    - `local_agent.md` (`A14`): valid `host.load_peaks` with `window` parsed as `dict` (live confirmation of `H-P4` `$ref` inlining on Ollama `0.40.21`!), then `answer` preserving date+time, 18:10–18:20 MSK, `87 %` / `94 %`, human source.
    - `inspector.md` (`A15`): turn-1 `ask-user` naming `/backup` & `/mnt/nas/pg/base.dump`, 0 internal `insp.*` names.
    - `curator.md` (`A16`): `QA` asking house number for Tverskaya 12 conflict; `confirmation` passing all word limits (3/6/6 words) & exact tag keys; `deny` on «Уберите тег docker».
- **VPS Mutex Respected & Remaining Stand-Level Scope:**
  - Zero SSH connections to `clean-probe` or the 6 DigitalOcean stand VMs during `A-07` (`H-P7` owns `clean-probe`, `E-F06` owns the 6 stand VMs). Full real `H-P6` `SystemToolkitInstaller` install, confirmed mid-install rollback (bit-exact inventory restoration with foreign files preserved), and `SystemServerRemover` deletion verified locally on embedded AsyncSSH `AcceptanceLifecycleHost`; live remote-VPS e2e & full-corpus baseline eval belong to CP3 / `H-P7` / `E-F06` / `I-6`.
