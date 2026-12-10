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
