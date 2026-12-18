# Group A — Technical & Contract Decisions

## AD-001 · Phase A-01 Parallel Contract Alignment (Decoupled Protocols + Canon Exactness)
- **Date:** 2026-12-10
- **Phase:** `A-01`
- **Context:** Phases `A-01`, `U-P1`, `H-P1`, and `I-1` started concurrently from `main@89cda70`. Group A consumes U01 server/form projections, H01 handle catalog & schemas, and I01 `ModelInput`/message contracts.
- **Decision:** Implemented `stackhand/agents/` types and protocols strictly matching frozen canon (`roles-context.md`, `context-assembly.md`, `graphs.md`, `server-record.md`, `handles.md`, `inference-client.md`, `graph-session.md`) using LangChain `BaseMessage` types and structural protocols (`HandleSpecProtocol`, `HandleCatalogProtocol`, `HandleLookupCallable`). Once `I-1` (`main@2493df8`) and `H-P1` (`main@eb2e0c4`) merged during `A-01`, dropped the temporary `ModelInput` fallback in favor of direct `from stackhand.inference import ModelInput` and verified live compatibility with `stackhand.handles.available` without needing adapters.
- **Rationale:** Preserves conflict-free parallel execution under RD-004 and immediately closes I-1/H-P1 integration risks.

## AD-002 · Branch Restrictions vs Numeric Quotas in `tools`
- **Date:** 2026-12-10
- **Phase:** `A-01`
- **Context:** `context-assembly.md` distinguishes role/tag/branch tool catalogs from exhausted numeric budgets.
- **Decision:**
  1. Exhausted numeric budgets (e.g., `read == 0`, `delegate == 0`, `QA == 0` in initial branch) **never remove** schemas from `ModelInput.tools`, so A-02 dispatcher continues to recognize valid tool names and return quota-refusal diagnostics rather than unknown-tool errors.
  2. Graph branch restrictions DO shape `ModelInput.tools`: specifically, in Curator's `after_third_card_remark` branch, `QA` is excluded from `tools` (leaving `confirmation` and `deny`) and the system limits block appends the exact line `Доступны deny и confirmation. Новая карточка не показывается.`.
- **Rationale:** Explicitly required by `context-assembly.md` (L20), `roles-context.md` (L14), `graphs.md` (L56), and `A-01.md` (Invariants & Check rows 6 & 9).

## AD-003 · `SystemMessage` Limits Block Formatting & `ModelInput` Ownership
- **Date:** 2026-12-10
- **Phase:** `A-01`
- **Context:** Clarified exact formatting for Curator's post-3rd-card line inside `SystemMessage` and `ModelInput` re-export strategy.
- **Decision:**
  1. `SystemMessage.content` joins its 4 logical sections `[static_instruction, rules_addendum, limits_block, active_diagnostic?]` by `"\n\n"` (omitting empty diagnostic). Inside `limits_block`, Curator's `after_third_card_remark` notice is appended via single `"\n"`: `f"Осталось попыток — {limits_json}\nДоступны deny и confirmation. Новая карточка не показывается."`.
  2. `stackhand.agents` imports and re-exports canonical `stackhand.inference.ModelInput` directly (merged in `I-1` @ `2493df8`).
- **Rationale:** Matches `context-assembly.md` (L14, L20) literally and ensures single source of truth for `ModelInput`.

## AD-004 · Canonical Role Naming (`local_agent` with H01 `"local"` Compatibility) & Clean Action Schemas
- **Date:** 2026-12-10
- **Phase:** `A-01`
- **Context:** Earlier prototype patches (`stackhand-a-interfaces.patch`, `stackhand-H01-H04.patch`) used role string `"local"`, while current `stackhand.handles.available(role, tags)` accepts `role="local"`. Also Pydantic automatically emits class docstrings into root `parameters["description"]` if present.
- **Decision:**
  1. Keep canonical `RoleName = Literal["orchestrator", "local_agent", "inspector", "curator"]` in `stackhand.agents`, with `_query_handle_catalog` automatically handling H01's `"local"` role key so `stackhand.handles.available` works out-of-the-box as a `HandleCatalogSource`.
  2. Omit Python class docstrings and angle brackets `<...>` on Pydantic `ActionArguments` subclasses so `role_action_schemas(...)` emits clean Russian JSON Schema `parameters` with exact hyphenated aliases (`server-name`, `full-desc`, `tags-full-desc`, `short-desc`, `tags-short-desc`) and `additionalProperties: false`.
  3. Avoid `MappingProxyType` inside graph state dataclasses (use defensive copies of `dict`) so `WorkGraphState`, `LocalAgentRunState`, and `AddGraphState` remain 100% compatible with `copy.deepcopy` and LangGraph `InMemorySaver`.
- **Rationale:** Eliminates serialization hazards in LangGraph checkpointers, prevents English docstring leakage into Russian LLM prompts, and ensures zero-adapter interoperability with `stackhand.handles`.

## AD-005 · JSON Schema Strict Validation Layer Paired with Pydantic (`A-02`)
- **Date:** 2026-12-10
- **Phase:** `A-02`
- **Context:** `validation-feedback.md` requires validating against the *exact* `function.parameters` JSON Schema passed in `ModelInput.tools` (preserving property declaration order depth-first, local `$ref`/`$defs`, type-filtered `anyOf`/`oneOf`, raw JSON type classification before SDK coercion including rejecting `1e2`/`502.0`/`true` for strict `integer`, `[extra:N]`/`[key:N]` path numbering without leaking unknown keys, and exact `rule` keys).
- **Decision:** Implemented a dedicated JSON Schema strict raw-JSON validator (`stackhand/agents/schema_validation.py`) operating directly on the turn's `function.parameters` snapshot and raw JSON arguments, paired with optional Pydantic hydration/validation (`Handle.arguments` or `ActionArguments`) and `stackhand.handles.parse_iso_datetime` for `date-time` format validation.
- **Rationale:** Guarantees deterministic depth-first error ordering, exact 13 constraint `rule` keys, exact union type-branch filtering, and compatibility with both dynamic test schemas (e.g., `confirmation` with required `web` vs general map schema) and real `H-P1` schemas without losing strictness.

## AD-006 · `JournalStoreDispatchSink` Bridge & Secret Redaction (`A-02` ↔ `U-P1`)
- **Date:** 2026-12-10
- **Phase:** `A-02`
- **Context:** Merged `stackhand.app.journal.JournalStore` (`U-P1`) defines `VALID_ROLES = {"orchestrator", "local", "inspector", "curator"}`, enforces single terminal outcome per `(scope, run_id, call_id)` across `tool.finished` & `tool.rejected`, maintains append-only `ModelDispatchValidationRow`, and runs `assert_no_secrets` before persistence.
- **Decision:** Implemented `DispatchEventSink` protocol with `InMemoryDispatchEventSink` (for fast isolated tests) and `JournalStoreDispatchSink` (for live SQLite `JournalStore`), bridging `"local_agent" -> "local"`, sanitizing `args`/`first_problem`/`detail` via `redact_secrets(...)` prior to persistence, and recording `record_dispatch_validation` for both rejected and executed turns (including `count=0` text replies and Priority 7 quota refusals).
- **Rationale:** Ensures `SecretLeakageError` can never break error journaling if an LLM hallucinates key-like tokens in invalid arguments, while keeping SLI (`format_valid`, `fmt_json`, `fmt_schema`, `executed`) 100% accurate in SQLite views.

## AD-007 · JSON-Native LangGraph State Serialization (`A-03` / `LANGGRAPH_STRICT_MSGPACK`)
- **Date:** 2026-12-10
- **Phase:** `A-03`
- **Context:** LangGraph 1.3.1 `InMemorySaver` warns on custom dataclass types (`Deserializing unregistered type ... from checkpoint`) and fails under `LANGGRAPH_STRICT_MSGPACK=true`.
- **Decision:** Store graph state (`WorkGraphState`, `WaitState`, `PendingWaitCall`, `PendingDelegateCall`) as pure JSON-native dicts inside `WorkLangGraphState` via dedicated reversible converters (`work_state_to_dict`/`from_dict`, etc.).
- **Rationale:** Zero msgpack warnings, 100% compatibility with `LANGGRAPH_STRICT_MSGPACK=true`, and direct compatibility with `U-P2`'s stock `LangGraphSessionRunner(checkpointer=InMemorySaver())`.

## AD-008 · Separated `prepare_wait` vs Pure `interrupt()` Nodes & Cycle-Free Runtime Protocol (`A-03` ↔ `U-P2`)
- **Date:** 2026-12-10
- **Phase:** `A-03`
- **Context:** LangGraph re-executes the `interrupt()` node from line 1 upon `Command(resume=...)`. Also `stackhand.app.__init__` → `api` → `graph_adapter` → `stackhand.agents` creates an import cycle if `work_graph.py` imports `SessionRuntimeContext` at runtime.
- **Decision:**
  1. Separate `prepare_wait` (which persists `wait_kind`, `wait_target_role`, fresh `wait_id`, display payload, quota deduction, and published message/question events) from pure `wait_question` and `wait_prompt` nodes that ONLY read already-persisted state and call `interrupt(...)`.
  2. Guard `SessionRuntimeContext` in `work_graph.py` under `TYPE_CHECKING` and depend on structural `_WorkRuntimeProtocol` at runtime.
  3. Extract shared `execute_role_turn(...)` + `TrackedAttemptAdmission` + `SessionBudgetRegistry` into `stackhand/agents/runtime.py` so `A-04` (`local_agent` subgraph) and `A-05` (`inspector`/`curator` `add` graph, 400-call ceiling) reuse the exact same turn/admission/ceiling/Stop engine.
- **Rationale:** Prevents duplicate question publication / double quota deduction on `Command(resume=...)`, eliminates circular imports in all 4 import orders, and gives all 4 roles one single-sourced turn execution path.

## AD-009 · Versioned Prompt Storage & `hash_prompt_instruction` (`A13`)
- **Date:** 2026-12-10
- **Phase:** `A-03`
- **Context:** `design_doc.md` §4.4 / §9.1 and `A-03.md` require role prompts stored as separate tracked Russian files in Git with their version hash recorded in journal `model.started`/`model.finished` events.
- **Decision:** Store tracked prompt files under `stackhand/agents/prompts/` (starting with `orchestrator.md`, with `local_agent.md`, `inspector.md`, `curator.md` to follow in `A-04`/`A-05`) loaded via `load_orchestrator_prompt()` / `load_role_prompt()` computing `version_hash = stackhand.inference.hash_prompt_instruction(text)`. Enforce via automated regex test that `orchestrator.md` never references internal handle names (`host.*`, `web.*`, `docker.*`, `insp.*`).
- **Rationale:** Deterministic prompt version tracking shared identically with Group I (`TurnContext.prompt_version_hash`) and Group E (`runs/<id>/manifest`).

## AD-010 · Per-Invocation Local Agent Subgraph, `HandleExecutionOutput` & Mid-Subgraph SLI Accounting (`A-04`)
- **Date:** 2026-12-10
- **Phase:** `A-04`
- **Context:** Connecting `delegate` in `work_graph.py` to real `H-P2` SSH preflight (`HostReader.before_delegate`), `HandleExecutor`, per-invocation LangGraph subgraphs, `U02` `JournalStore` (`agent.started`/`agent.finished`, `ModelDispatchValidationRow`), and `Group E` `scoring.py` (`evaluate_orch_clarify_b`/`c`).
- **Decision:**
  1. Compile `local_agent` subgraph with `checkpointer=None, name="local_agent"` and JSON-native `LocalAgentLangGraphState`, invoked per-invocation from `execute_delegate` so it inherits the parent's `InMemorySaver` under an isolated per-invocation namespace while passing `LANGGRAPH_STRICT_MSGPACK=true` with 0 warnings.
  2. Introduce `HandleExecutionOutput(result, is_fixture, fixture_ref)` in `executor.py` + `LocalHandleDispatcher` in `local_agent.py` so real `H-P2` Type B executions record `is_fixture=False` while Type A fixture hooks record `is_fixture=True` (and always run real `validate_handle_arguments` before any fixture hook!).
  3. On terminal session close inside the subgraph (e.g., 100th POST `model_limit`, `tool_limit`, `internal_error`), immediately propagate the close to the parent work graph (0 partial answers, 0 handle executions) AND backfill `journal.record_dispatch_validation` for the parent `delegate`'s `model_call_id` so U02 SLI coverage remains 100%.
  4. Format `format_delegate_outcome` with structured `result["kind"]` for escalations and wire `HandleError` for pre-launch SSH `infra` so Group E's `scoring.py` evaluates `wrong_addressee`, `no_template`, `ambiguous`, and `infra` unambiguously.
- **Rationale:** Preserves exact canon isolation, 100% SLI completeness, strict msgpack checkpointer hygiene, and zero-adapter interoperability with `H-P2`, `U-P1..U-P4`, `I-4`, and `E-F03`.

## AD-011 · Date + Time + Timezone Preservation in `orchestrator.md` (`A13`) & `local_agent.md` (`A14`)
- **Date:** 2026-12-10
- **Phase:** `A-04`
- **Context:** Root Agent's live CP1 probe on L40 `stackhand-qwen38-27b:q8` + Codex CLI judge (`judge-orch-report`) scored 5/6 on `orchestrator.md` — the single UX catch was summarizing `2026-12-10T06:15:00Z` as «в 06:15 UTC» without the date, hurting readability of archived chats.
- **Decision:** Explicitly instruct both `stackhand/agents/prompts/local_agent.md` (`A14`) and `stackhand/agents/prompts/orchestrator.md` (`A13`) to always report **both date and time with timezone/offset** (never time-only) for observation moments and period boundaries, locked in with automated prompt assertions.
- **Rationale:** Directly improves end-user clarity in both live responses and read-only chat archives without changing any contract or schema.

## AD-012 · `add` Graph Post-Inspection Rights Refusal & A-05 → A-06 Consent Handoff Seam (`A-05`)
- **Date:** 2026-12-10
- **Phase:** `A-05`
- **Context:** Needed exact `CloseReason` semantics when `HostReader.recheck_install_rights` fails before card publication, and a clean A-05 → A-06 handoff boundary at `confirm` compatible with `U-P2` `SessionManager` (`VALID_CLOSE_REASONS`).
- **Decision:**
  1. Execute `HostReader.recheck_install_rights(supported_manifest_tags, ...)` **before** incrementing `cards_shown` or generating `wait_id`, recording `add.step(step="recheck_install_rights", ...)`. Map profile-rights refusal (`permission-denied`/`source-missing`/`command-failed`) to `close_reason="deny"` with an explicit Russian reason (install never started, not an SLO crash), and SSH connectivity loss (`unreachable`/`auth-rejected`/`timeout`) to `close_reason="inspection_access_lost"`.
  2. Separate `handle_consent` from the pure `wait_card` (`interrupt()`) node. On `confirm`, `handle_consent` passes `AddConsentPayload` (validated `CardFields`, `revision`, `wait_id`, `operation_id`, `session_id`, `command_id`, `artifact`, `supported_manifest_tags`, `consent_text`, `form_projection` without SSH key) to an injectable `ConsentReceiver` returning `ConsentHandoffResult(close_reason, final_message, ...)`. In `A-05`, direct runs keep `close_reason=None` and `SessionManager` tests verify the live protected snapshot (`pending=None, can_stop=False, closed=None`) before releasing with non-`added` `"stopped"`; in `A-06`, the same seam executes `H13` + `U09` and returns `added` / `install_failed` / `internal_error`.
- **Rationale:** Strictly preserves canon guarantees (no card on unconfirmed rights, no host mutation or `added` in A-05) while giving A-06 a zero-churn drop-in hook.

## AD-013 · `add_graph.py` Cycle-Free Imports, Secret Guard & `$defs`-Agnostic `Window` Validation (`A-05`)
- **Date:** 2026-12-10
- **Phase:** `A-05`
- **Context:** (1) `stackhand.app.preflight` → `graph_adapter` → `stackhand.agents` would form an import cycle if `add_graph.py` imported `stackhand.app.preflight` or `graph_adapter` at runtime. (2) LangGraph `StateGraph(AddLangGraphState)` silently drops undeclared top-level fields before `init_session`. (3) Group H plans to inline `#/$defs/Window` in `Arguments.model_json_schema()` / `Handle.tool_schema()` for Ollama `v0.40.21` `qwen3.5` parser compatibility.
- **Decision:**
  1. Keep `add_graph.py` free of runtime imports from `stackhand.app.preflight` / `stackhand.app.graph_adapter` (using `TYPE_CHECKING` + structural `_AddRuntimeProtocol` + local `DEFAULT_ADD_INSTALL_POLICIES`), enforced by a 4-order subprocess import test.
  2. Enforce `stackhand.app.journal.assert_no_secrets(state)` at `init_session` to catch any SSH key or PEM block embedded inside form/state fields.
  3. Update `dispatch.py::_resolve_model_for_validation` to compare `parameters_schema` against `HANDLES_BY_NAME[name].tool_schema()["function"]["parameters"]` (fallback to `model_json_schema(by_alias=True)`) and make `test_handles_integration_a02.py` `$defs`-agnostic so Group H's `Window` inlining merges with zero failures in `pytests/agents/`.
- **Rationale:** Guarantees import safety, defense-in-depth SSH secret hygiene, and zero-friction cross-group schema evolution.

## AD-014 · Two Separate Protected LangGraph Nodes (`install_toolkit` → `save_server`) over `U09` Primitives (`A-06`)
- **Date:** 2026-12-10
- **Phase:** `A-06`
- **Context:** `A-06.md` and `graphs.md` require `wait_card` (`interrupt()`), protected toolkit installation, and SQLite server persistence to live in **separate** `StateGraph` nodes (both with 0 model calls), while `U-P5`'s `InstallCommitCoordinator.execute_confirmed_install` combines install and commit in a single helper method.
- **Decision:**
  1. Keep `wait_card(confirm)` → `handle_consent` when explicit `deps.consent_receiver` is supplied (100% backwards-compatible with A-05 tests), and route the production path (`deps.consent_receiver is None`) through two distinct `StateGraph` nodes: `install_toolkit` → `save_server` → `END`.
  2. Directly reuse all `stackhand.app.install` (`U09`) primitives via lazy/guarded imports (preserving cycle-free module loading): `InstallManifestSpec` / `build_default_manifest_spec`, `validate_install_receipt`, `RightsRechecker` / `H04RightsRechecker`, `ReconcilableToolkitInstaller`, `DEFAULT_INSTALL_TIMEOUT_S = 120.0`, `DEFAULT_ROLLBACK_TIMEOUT_S = 60.0` (`RD-005`), `ServerRepository.create_install_intent` / `commit_server_from_intent` / `reconcile_commit`, `UnsettledCommitTransactionError`, `record_system_error_safe`, and identical `add.step` names & intent payload schema verified against `InstallCommitCoordinator.reconcile_interrupted_intent`.
  3. Pass only JSON-native `verified_install` (`operation_id`, `server_id`, `manifest_version`, `server_name`, `ip`, `ready_verified=True` — zero SSH keys!) between `install_toolkit` and `save_server`, strictly gated on a validated `ready` receipt.
- **Rationale:** Satisfies exact LangGraph node separation and zero-duplication contract alignment with `U09` and `H13` without modifying sibling packages.

## AD-015 · Explicit `type_a_handler` Precedence Guard in `LocalHandleDispatcher` (`H-P5` Readiness)
- **Date:** 2026-12-10
- **Phase:** `A-06`
- **Context:** Coordinated proactively with Senior H ahead of `H-P5` registering all 14 Type-A history handles into `IMPLEMENTED_HANDLES`: previously `LocalHandleDispatcher.execute` checked `self._executor.is_implemented(handle_name)` before `self._type_a_handler`, which would have silently bypassed explicit fixture `type_a_handler` hooks in 8 Group A tests + 2 Group U (`test_outcomes_u11.py`) tests once `H-P5` lands.
- **Decision:** Reordered `LocalHandleDispatcher.execute` to run: (1) `self._overrides.get(handle_name)` (after real `validate_handle_arguments`, `is_fixture=True`), (2) `if self._type_a_handler is not None and handle.kind == "A":` (after real `validate_handle_arguments`, `is_fixture=True`), (3) `self._executor.execute(...)` (`is_fixture=False` for all Type-B handles always, and for all 14 real Type-A handles whenever `type_a_handler is None`).
- **Rationale:** Preserves real production execution across all 36 handles while keeping all explicit Type-A fixture tests across Group A and Group U 100% green both before and after `H-P5` merges.

## AD-016 · Automatic `H-P6` `manifest_to_install_spec` Resolution in `add_graph.py` (`A-07` / CP2 Full-Stack Seam)
- **Date:** 2026-12-10
- **Phase:** `A-07`
- **Context:** Root's CP2 full-stack test wiring `build_add_graph` directly with `H-P6` `SystemToolkitInstaller` and `U-P5` `validate_install_receipt` caught a default mismatch: `AddGraphDeps` defaulted to `U-P5`'s placeholder `build_default_manifest_spec` (`kind="periodic", v="v0.4-min"`), whereas `SystemToolkitInstaller` emits real Telegraf evidence (`kind="metric"|"event", v="1"`) matching `stackhand.handles.manifest_to_install_spec(build_toolkit_manifest(...))`.
- **Decision:** In `add_graph.py`'s `install_toolkit` manifest resolver, when neither explicit `manifest_spec` nor `manifest_spec_factory` is passed AND `deps.installer` is a real `SystemToolkitInstaller` (or provides a manifest spec builder), automatically build the `InstallManifestSpec` via `stackhand.handles.manifest_to_install_spec(build_toolkit_manifest(...))` matching the installer's real version and supported tags/targets; keep `build_default_manifest_spec(...)` fallback for scripted test doubles.
- **Rationale:** Makes `build_add_graph(AddGraphDeps(installer=SystemToolkitInstaller(...)))` work cleanly out-of-the-box for CP2/CP3/production with zero boilerplate while keeping all 236 A-01..A-06 tests 100% green.

## AD-017 · Strict Wait-Point Handoff Contract (`acceptance.py`) for Group E & `I10` Reference Inputs (`A-07`)
- **Date:** 2026-12-10
- **Phase:** `A-07`
- **Context:** `A-07.md` requires (a) failing immediately on first wait-point divergence without sending a command (`E11`/`E13`), (b) resolving waiting author role from `JournalStore` since SSE payloads may omit role, and (c) providing reproducible 4-role `ModelInput`s plus the A-04 single-handle scenario for `I10`/`I11` length & cost measurement.
- **Decision:** Added `stackhand/agents/acceptance.py` (re-exported from `stackhand.agents`) exposing `WaitPointSnapshot`, `WaitMismatchError`, `extract_wait_point` / `extract_wait_point_from_snapshot`, `assert_expected_wait`, `ScriptedInputStep`, `drive_wait_step`, `summarize_wait_points`, `make_system_manifest_spec_factory`, and `build_i10_four_role_reference_inputs(...)` validated against real `ContextBudgetGate(QWEN38_27B_PROFILE)` and `prepare_request`.
- **Rationale:** Gives Group E and Group I clean, typed, single-sourced helpers over real Group A & U session primitives without duplicating graph internals.

## AD-018 · Non-JSON `RejectedAttemptEvent` Summary & Recency-Anchored Tail Diagnostic (`A-E17-Opt`)
- **Date:** 2026-12-10
- **Phase:** `A-E17-Opt` (Post-`A-07` E17 Root-Cause Bugfix)
- **Context:** Root-cause analysis of live `E17` runs (`qwen38-27b` and `qwen36-35b-a3b-r38`) revealed that serializing `RejectedAttemptEvent` as raw JSON `AIMessage(content='{"arguments":...,"count":...,"name":...}', tool_calls=[])` caused **100%** of 27B orchestrator format failures and **41%** of all 35B-A3B format failures: models copied that raw JSON literally into `content` without `tool_calls`, spiraling into `call_count_zero` cascades (up to 8 failures in a row). Meanwhile, placing A04 diagnostics solely at the end of `SystemMessage` reduced recency salience after long histories.
- **Decision:**
  1. Replace raw JSON serialization in `stackhand/agents/context.py` with `format_rejected_attempt_summary(event: RejectedAttemptEvent) -> str` emitting clean, deterministic Russian text across all 5 event cases (0 `{`/`}`, 0 `"arguments"`/`"count"`/`"name"`/`null`, escaping `<`/`>`/`&`/`{`/`}`, omitting raw invalid argument values/secrets, preserving `reasoning_content`, `tool_calls=[]`, `invalid_tool_calls=[]`, no `ollama_tool_calls`, no `ToolMessage`).
  2. Add `format_tail_rejection_marker(active_diagnostic: str | None) -> str` and `REJECTED_TAIL_INSTRUCTION` so ONLY the tail `RejectedAttemptEvent` while `active_diagnostic` is active carries `[Граф] Действие отклонено.` + a concise diagnostic summary (stripping `Схема аргументов — {...}`) + explicit native-call instruction; all earlier rejected attempts and all post-acceptance turns revert strictly to bare `REJECTED_ACTION_MARKER` (guaranteeing 0 occurrences of D1 anywhere in `ModelInput` once D2 replaces D1 or `d3` is accepted).
  3. Coordinated proactively with Senior I (`group-I-code@0cb11f6`, merged in `main@deb7419`) so Group I's marker checks use `.startswith(REJECTED_ACTION_MARKER)` for backwards compatibility.
- **Rationale:** Eliminates the proven JSON-mimicking failure attractor and anchors rejection feedback at the tail recency boundary without breaking A02–A06 isolation, Group I wire/budget invariants, or any sibling tests. (Follow-up canon sync for `docs/canon/design/context-assembly.md` tracked in `plan-notes.md` post-screening.)

## AD-019 · Three Distinct Prompt Candidate Sets, `STACKHAND_PROMPT_CANDIDATE` Loader & Reinforced Action Descriptions (`A-E17-Opt`)
- **Date:** 2026-12-10
- **Phase:** `A-E17-Opt` (Post-`A-07` Structured Prompt Tuning)
- **Context:** Live `E17` failure clusters showed distinct failure axes across dense (`qwen38-27b`) and MoE (`qwen36-35b-a3b-r38`) thinking models: `extra_text` / `call_count_zero` format drift, literal example mimicking (`Тверской, 12`, fenced ```` ```json ````), missing grounding rules (metric completeness, `server-name` exact copying, `reject` vs `delegate` on 1C/DB internals, `unsupported:db`/`unsupported:provider-hv`, `wrong_addressee` escalation), and potential prompt-length sensitivity on thinking models. Fair A/B/C screening requires preserving `baseline` untouched while switching full 4-role prompt sets via a single knob.
- **Decision:**
  1. Leave `stackhand/agents/prompts/{orchestrator,local_agent,inspector,curator}.md` 100% untouched as `baseline`.
  2. Ship 3 distinct candidate sets (12 files) under `stackhand/agents/prompts/candidates/`:
     - `cand_1_bookended` (Axis A1: XML sections, bookended `<output_contract>` top & bottom, prompt hygiene — 6,533 GGUF tokens).
     - `cand_2_grounded` (Axis A1 + B: all targeted E17 failure-cluster fixes across all 4 roles — 8,198 GGUF tokens).
     - `cand_3_compact_zeroshot` (Axis A2 + B: compact zero-shot bullets retaining all `cand_2_grounded` rules without verbose examples — 3,641 GGUF tokens, -55.6% vs `cand_2_grounded`, -39.5% vs `baseline`).
  3. Expose `PROMPT_CANDIDATE_ENV_VAR = "STACKHAND_PROMPT_CANDIDATE"`, `AVAILABLE_PROMPT_CANDIDATES`, `list_prompt_candidates()`, `resolve_prompt_candidate()`, `load_prompt_set(candidate=None)`, and `candidate: str | None = None` on all 5 `load_*_prompt` helpers (with distinct SHA-256 `version_hash` per file and automatic pickup in `WorkGraphDeps`/`AddGraphDeps`).
  4. Reinforce all 11 `ROLE_ACTION_SPECS` descriptions in `stackhand/agents/actions.py` to emphasize mandatory native tool calling and non-delivery of plain text, without altering any JSON Schema parameters.
- **Rationale:** Gives Group E clean single-variable A/B/C screening across `baseline`, `cand_1_bookended`, `cand_2_grounded`, and `cand_3_compact_zeroshot` while automatically recording exact candidate prompt hashes in `JournalStore` and eval manifests.

## AD-020 · Unified Credential-Scrubbed `add.step` Journaling, Sync/Async Dispatch & Delegate Catch Dedup, and Explicit `__all__` (`A-09`)
- **Date:** 2026-12-10
- **Phase:** `A-09` (Targeted Post-Audit Code Hygiene & Reliability Refactoring)
- **Context:** Independent tree & code audit (vetted by Root; deliberately excluding any large split of `add_graph.py` pre-release) flagged 4 targeted reliability & maintainability improvements: (1) duplicate `_record_add_step_safe` in `add_graph.py` lacking `JournalStorageError` catch and raw SSH-key scrubbing, (2) ~85 duplicated lines between `dispatch_turn` and `adispatch_turn` in `executor.py`, (3) duplicated 18-line delegation catch blocks in `work_graph.py`, and (4) missing explicit `__all__` in 6 submodules, 3 redundant `cast(...)` calls, and stdout `print(...)` in `test_live_l40_prompts_a07.py`.
- **Decision:**
  1. Unified all 26 `add.step` writes in `add_graph.py` onto `_safe_journal_add_step(..., credentials=..., needs_reconciliation_on_failure=...)` backed by recursive `_scrub_value_for_credentials` (10 pre-install call sites pass `needs_reconciliation_on_failure=False`; all 16 A12 `install_toolkit`/`save_server` call sites retain default `needs_reconciliation_on_failure=True`), and deleted `_record_add_step_safe`.
  2. Extracted `_PreparedAdmittedExecution` and `_prepare_admitted_execution(...)` in `executor.py` so sync `dispatch_turn` and async `adispatch_turn` share a single pre-execution admission/quota/validation/event path with identical exception boundaries.
  3. Extracted `_handle_delegate_exception(...)` in `work_graph.py` shared across both `execute_delegate` exception branches (`custom_delegate_handler` and real A-04 subgraph), keeping `CancelledError` & `JournalStorageError` propagation unchanged.
  4. Added explicit sorted `__all__` to `actions.py`, `context.py`, `projections.py`, `roles.py`, `serialization.py`, and `state.py` (100% parity verified via AST + re-export audit), removed 3 redundant `cast(...)` calls (`local_agent.py`, `acceptance.py`), and switched `test_live_l40_prompts_a07.py` to `logging.getLogger(__name__).info(...)`.
- **Rationale:** Closes a real pre-install secret-scrubbing & storage-fault resilience gap while removing sync/async and exception-handling drift risks with zero behavioral regressions and zero diff to prompt baselines or screening candidates.

## AD-021 · Promotion of `cand_3_compact_zeroshot` + 3 `cand_2_grounded` Cherry-Picks & Public `build_manifest_for_intent` (`A-10`)
- **Date:** 2026-12-10
- **Phase:** `A-10` (Final Production Prompt Promotion & `H-P9` Public API Adoption)
- **Context:** Group E's live 24-variant L40 screening shootout (`E-F08` Stage 2, `runs/exp-screening-comparison.md`, `single_factor_clean=True`, 100% HW GPU) established `cand_3_compact_zeroshot` as the decisive winner: **RB 20/21 = 95.2% (+23.8 pp)**, **100% Axis 1 (5/5) & Axis 2 (9/9)**, **Combined 23/38 = 60.5% (#1)**, lowest prompt tokens (-13.9% screening), and 3/3 (100%) on MoE; while `cand_2_grounded` achieved 2× higher Codex Judge (`4/17 = 23.5%`) via 3 specific grounding/hygiene clauses. Simultaneously, `H-P9` exposed public `SystemToolkitInstaller.build_manifest_for_intent(...)`.
- **Decision:**
  1. Promoted `cand_3_compact_zeroshot` into default production `stackhand/agents/prompts/{orchestrator,local_agent,inspector,curator}.md` with **only** the 3 surgical `cand_2_grounded` cherry-picks: (a) user-facing hygiene in `ask-user`/replies (no internal server IDs, handle names, or raw error codes while preserving verbatim `server-name` in `delegate`), (b) strict grounding on empty/error/timeout handle returns (zero fabrication/extrapolation, explicit host-reachability vs log-permission separation), and (c) full user scope/windows in `delegate` + active Nginx/Apache HTTPS scope qualifier for TLS certificate checks. Total raw GGUF tokens dropped **6,023 → 4,479 (-25.6% vs old baseline; -45.4% vs `cand_2_grounded`)** while keeping `stackhand/agents/prompts/candidates/**` 100% untouched.
  2. Replaced private `installer._build_manifest_for_intent(...)` (plus private `_manifest_builder`/`_observation_profile_resolver` checks) in `stackhand/agents/add_graph.py` with public `installer.build_manifest_for_intent(preview_intent)` (0 private calls remaining in `stackhand/agents/`).
- **Rationale:** Ships empirically proven +23.8 pp RB / -25.6% prompt-token gains plus Judge grounding fixes directly into default production prompts and removes the last cross-group private-method coupling to Group H.

## AD-022 · Public `SessionBudgetRegistry.clear()` for Eval Sandbox Reset (`A-11`)
- **Date:** 2026-12-10
- **Phase:** `A-11` (Prerequisite for `U-P10` & Group S Sandbox Control Plane)
- **Context:** Group U (`U-P10`) needs to reset accumulated per-session model-call budgets during `--env eval` sandbox reset without reaching into Group A's private `SessionBudgetRegistry._budgets` dict.
- **Decision:** Exposed public `SessionBudgetRegistry.clear(self) -> None` in `stackhand/agents/runtime.py` (`self._budgets.clear()`), matching the class's single-threaded asyncio event-loop ownership (identical to `SessionCallBudget`) without mutating previously returned `all_budgets()` shallow copies.
- **Rationale:** Keeps cross-group encapsulation clean while guaranteeing reused session IDs (including across `work`/`add` modes) start from zero after sandbox reset.

## AD-023 · Group A `O-02`/`O-03` Observability Instrumentation, `O-03-T08` Guard, `03.5` Parity & `04.6` Replay Sentinel (`A-12`)
- **Date:** 2026-12-18
- **Phase:** `A-12` (Observability Batch `RD-008` / `OD-002`: Group A deliverables for `O-02`, `O-03`, and `04.6`)
- **Context:** Under `RD-008` and Senior O's frozen `OD-002` contract (`journals/O/decisions.md`), Group A needed to expose shared role-turn boundaries, state read/write observations, pre-`_canonical_json` `wire_str` capture, Group H `H-P14` SSH/handle telemetry forwarding, `O-03-T11` subgraph `model_limit` span closing, `03.5` early `invalid-param` parity, `O-03-T08` `save_server` compensation safety, and `04.6` offline replay sentinel support while remaining zero-conflict with concurrent Group U (`stackhand/app/`) changes.
- **Decision:**
  1. Added `stackhand/agents/observability.py` integrating directly with merged `stackhand.observability.contracts` (`O-01`) and `stackhand.handles.telemetry` (`H-P14`), providing `classify_tool_name`, allowlisted `build_safe_tool_input`/`build_safe_tool_output`, `RoleTurnEventSink` (`InMemory`/`JournalStore`/`Composite`), `collect_ssh_attempts_compat` (using immediate `observer=` callback so attempts are never lost on exceptions), and `call_method_with_supported_kwargs` (inspecting class signatures safely even under `monkeypatch` `(*args, **kwargs)` wrappers) to bridge pre-merge and post-merge `JournalStore` seamlessly.
  2. Extracted shared `begin_role_turn(...) -> RoleTurnHandle` in `stackhand/agents/runtime.py` invoked AFTER open-session guard and BEFORE `assemble_*_input` (usable by both LangGraph nodes and `eval/runner.py` direct paths), propagating `TelemetryParentContext` strictly separately from child `trace_id`/`span_id` (preventing `start_model_span`/`start_tool_span` suppression) and flattening/deduplicating nested composites in all 4 `compose_*` helpers.
  3. Added deterministic `InspectorArtifact.artifact_version` + `submit_call_id` (`projections.py`); rolled back `confirmation_remaining` alongside `shown_cards`/`current_card`/`curator_fields` in `curator_turn` until `verify_manifest_rights` confirms rights (recording `proposed` vs `applied`/`rejected` `state.write` and `last_card` rejection on 3rd remark).
  4. Captured exact `wire_str` in `executor.py` before `_canonical_json` sorting (`ExecutedActionEvent.result_content == ToolMessage.content == wire_str`), keeping all new `on_tool_started`/`on_tool_finished` kwargs optional (`None` default) for `EvalJournalDispatchSink` compatibility; fixed `InspectorHandleDispatcher.execute` (`03.5`) to return `is_fixture=False, fixture_ref=None` with 0 override calls on early `invalid-param`.
  5. Fixed `save_server` (`O-03-T08`): compensation executes ONLY when `tx_completed and reconciled.status == "absent" and reconciled.can_compensate and intent_present and intent_server_id_matches and intent_operation_id_matches`; enriched `add.step` with `mandatory_inputs`, `card_revision`, `manifest_version`, `operation_id`, `server_id`, `preflight_operation_id`, and `commit_reconcile`/`commit_compensate` verdicts; accepted `ReplaySentinelCredentials` (`04.6`) ONLY when an offline replay adapter/installer is explicitly injected (strictly rejected on live `SystemToolkitInstaller`/`HostReader`; live `credentials=None` remains `internal_error`).
- **Rationale:** Satisfies every Group A requirement of `O-02`, `O-03`, and `04.6` with zero schema drift against `OD-002`, fixes two real product safety/attribution bugs (`O-03-T08` wrong-`server_id` compensation and `03.5` inspector `is_fixture=True`), and keeps 1235/1235 repo tests green alongside concurrent Group U work.

## AD-024 · `O-04` LangGraph Replay Seams (`04.2`/`04.5`/`04.6`) & `O-03-T11` `SessionManager` Delegate Span Fix (`A-13`)
- **Date:** 2026-12-18
- **Phase:** `A-13` (`O-04` LangGraph Replay Seams + CP-O1 `O-03-T11` Seam Fix)
- **Context:** `O-04` Part 2 (`replay_bundle.py`) requires: (a) seeding a clean `InMemorySaver` at `prepare_wait` -> `wait_prompt` to replay ONLY prompt 2 of a multi-prompt session with deterministic zero-arg clock & ID queues (`StrictSequenceClock`, `StrictReplayIdQueue`, `04.2`), (b) context-aware handle replay receiving `(scope_id, run_id, call_id, parent_call_id, arguments)` with strict exception propagation and zero fallback to live `HandleExecutor` (`04.5`), (c) offline `before_delegate` & full 4-stage `ReplaySentinelCredentials` flow (`04.5`/`04.6`), and (d) fixing CP-O1 Finding 1 (`work_graph.py:execute_delegate` closing `delegate` TOOL span prematurely before `SessionManager`'s `session.closed`, dropping `stackhand.closed_event_id`).
- **Decision:**
  1. Added `seed_work_graph_at_wait_prompt(...) -> SeededWaitPromptSnapshot` verified on pinned `langgraph==1.3.1` (accepting full `WorkLangGraphState` or raw `work_state` dict, asserting `next == ("wait_prompt",)`, `wait_kind == "prompt"`, `wait_id`, and preserved quotas, supporting both direct `Command(resume=...)` and `enter_interrupt=True`), plus optional deterministic `clock_fn` & ID factories (`run_id_factory`, `turn_id_factory`, `model_call_id_factory`, `call_id_factory`, `wait_id_factory`, `operation_id_factory`, `server_id_factory`) invoked via `invoke_flexible_id_factory` (checking required positional parameters so `StrictReplayIdQueue.__call__(purpose=None)` works without argument-count collision).
  2. Added `HandleReplayCallContext` + `replay_handle_handler` / `FixtureHandleOverride.context_handler` across `LocalHandleDispatcher` and `InspectorHandleDispatcher` (`04.5`), running `validate_handle_arguments` BEFORE invoking the replay handler (`03.5`), blocking fallback to live `HandleExecutor`, and marking replay handler exceptions via `mark_replay_propagating_exception` so `executor.py`/`runtime.py`/`work_graph.py` propagate mismatch/exhaustion errors cleanly to `O-04` instead of swallowing them into `internal_error`.
  3. Enabled offline `host_reader_factory` routing in `work_graph.py:execute_delegate` (no live SSH key required, `O-04-T04`) and full 4-stage `ReplaySentinelCredentials` support across `add_graph.py` (`verify_manifest_rights` with `rights_rechecker` or `host_reader_factory`, `InspectorHandleDispatcher` with `reader=None` when `replay_handle_handler` is set; live `credentials=None` remains `internal_error`).
  4. Guarded `turn_sink.on_close_interrupted_tool_span(..., closed_event_id=None)` in `work_graph.py:execute_delegate` with `if runtime is None:` so `SessionManager`-managed runs let `JournalStore._finalize_telemetry_after_append` stamp the real `stackhand.closed_event_id` on `session.closed` (`O-03-T11`), and added non-empty `turn_id` fallback (`last_turn_id or f"wait:{wait_id}"`) on wait-node `state.write` events for Group U's strict `JournalStore` validation.
- **Rationale:** Plugs `O-04` Part 2 directly onto Group A's real LangGraph graphs with zero glue code or mocks, closes `DC-AObs-01` against live Group U `JournalStore` + `TelemetryRecorder`, and resolves CP-O1 Finding 1 cleanly.

## AD-025 · Strict Separation of `preflight_operation_id` vs `install_operation_id` in `add_graph.py` (`A-14` / `O-01-T02`)
- **Date:** 2026-12-18
- **Phase:** `A-14` (CP-O1 Finding 4, coordinated 1-to-1 with Group U `U-P13` `UD-018`)
- **Context:** `O-01.md:16` and `OD-002` require the `add` session's preflight reference (`preflight_operation_id = admission.operation_id`) to be strictly distinct from its toolkit installation identity (`install_operation_id` used for `InstallIntent.operation_id`, `installer.install`, `VerifiedInstallHandoff`, `commit_server_from_intent`, `reconcile_commit`, and `add.step.operation_id`). Previously `add_graph.py` copied `operation_id` into `preflight_operation_id` and reused `admission.operation_id` for install.
- **Decision:**
  1. Added `preflight_operation_id: str | None` to `AddLangGraphState`, `AddGraphDeps`, `AddConsentPayload`, exported `create_initial_add_state(...)`, and `if TYPE_CHECKING:` on `@runtime_checkable _AddRuntimeProtocol` (read safely via `getattr(runtime, "preflight_operation_id", None)` so Python 3.12 runtime `isinstance` stays compatible with both pre- and post-`U-P13` runtimes).
  2. `_resolve_preflight_operation_id` reads strictly from `state`/`runtime`/`deps` (never copying `operation_id`); `_resolve_install_operation_id` + `_mint_distinct_install_operation_id` persist a stable distinct `install_operation_id` (via `deps.operation_id_factory` when provided and distinct, else `f"op-install-{uuid4().hex}"`) whenever `preflight_operation_id` is present and `operation_id` is missing or collides, while `save_server` rejects forged `verified.operation_id == preflight_operation_id` (`commit_precondition`). Legacy callers with `preflight_operation_id=None` preserve their explicit `operation_id` with `preflight_operation_id=None`.
  3. Updated all 19 pre-existing `pytests/agents/` assertions across 5 files (via `resolve_session_install_operation_id` in `helpers_a06.py`) to verify end-to-end consistency and strict `install_operation_id != preflight_operation_id` directly against live merged `U-P13` (`main@effe3bf`).
- **Rationale:** Closes the final CP-O1 cross-group finding (`O-01-T02`) cleanly with 100% live `U-P13` parity and zero regressions across 313 Group A + 51 cross-group tests.
