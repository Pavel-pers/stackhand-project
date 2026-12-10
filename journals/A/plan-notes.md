# Group A — Plan Notes, Dependencies & Deferred Checks

## Phase Completion Summary
- **All 7 Group A phases (`A-01..A-07`, tasks `A01..A18`) + `A-E17-Opt` + `A-09` are MERGED on `main`!**
  - `A-01` (`4fdf7d4`), `A-02` (`fdc647a`), `A-03` (`5a87d6b`), `A-04` (`6ac1ce4`), `A-05` (`11fd6ea`), `A-06` (`0a71740`), `A-07` (`68b70c2`), `A-E17-Opt` (`392d1bf`), `A-09` (`26ab274`).
- **Final Wave `A-10` (Winning Prompt Promotion + `H-P9` Public `build_manifest_for_intent`, `group-A-code@bd0c79a` on `main@17a1452`):** Completed CPU-only (281/281 Group A + 153/153 `eval`+`integration`, `ruff`/`mypy` clean, 0 diff on `candidates/`) and awaiting final merge into `main`.

## Closure Ledger of All Group A Promises & Deferred Checks

| ID | Description | Status | Resolution / Remaining Trigger |
|---|---|---|---|
| `DC-A01-01` | Live Ollama render check (A-01 row 10: `/api/show` `thinking.values`, `low`, thinking retention after `[Граф]` & `reply`) | **CLOSED (`I-5`)** | PASS 5/5 on `stackhand-qwen38-27b:q8` (`RENDERER qwen3.8`) |
| `DC-A01-02a` | A02 context assembly with real `stackhand.inference` (`I-1`) & `stackhand.handles` (`H-P1`) | **CLOSED (`A-01`)** | Verified |
| `DC-A01-02b` | A02 allowlist projections with real SQLAlchemy `U-P1` `ServerRepository` & `deferred_raiseload=True` | **CLOSED (`A-02`)** | Verified |
| `DC-A02-01` | A-02 dispatcher wired into LangGraph `StateGraph` (`run_turn`, 100/400 POST, `interrupt()`/Stop, `I-4` `ScriptedAttemptClient`) | **CLOSED (`A-03`)** | Verified |
| `DC-A02-02a` | Real SSH preflight (`H-P2` `before_delegate`), `per-invocation` local agent subgraph & Type B `HandleExecutor` in work graph | **CLOSED (`A-04`)** | Verified on AsyncSSH `FixtureHost` |
| `DC-A02-02b` | Real `insp.*` `HandleExecutor` & `recheck_install_rights` (`H-P2`) inside `add` graph | **CLOSED (`A-05`)** | Verified on AsyncSSH `FixtureHost` |
| `DC-A03-01` | Live L40 Ollama `I05` calibration (A-03 row 14: `57,344 == 57,344`, 0-char render diff) | **CLOSED (`I-5`)** | Verified 12/12 calls on `stackhand-qwen38-27b:q8` |
| `DC-A03-03` | `LangGraphSessionRunner` default `recursion_limit=1000` verified on 15-delegate chain | **CLOSED (`A-04`)** | Verified via `SessionManager` + `LangGraphSessionRunner` |
| `DC-A05-01` | Wire `add_graph.py` to protected `install_toolkit` → `save_server` over `U-P5` `U09` primitives (`RD-005` 120s/60s) | **CLOSED (`A-06`)** | Verified + enhanced in `A-07` with `AD-016` out-of-the-box `SystemToolkitInstaller` auto-resolution |
| `DC-A04-02` | Replace Type A `FixtureHandleOverride` (`host.load_peaks`, `host.sched_jobs`, `host.backup_files`) with real `H-P5` Telegraf history handles (`type_a_handler=None`) | **CLOSED (`A-07`, `2cd33f7`)** | Verified live in A17 (`host.load_profile`) & A18 (`host.backup_files`) with `type_a_handler=None`, `is_fixture=False` |
| `DC-A03-02` / `DC-A04-01` / `DC-A05-02` | Live L40 `stackhand-qwen38-27b:q8` prompt verification across all 4 tracked prompts (`orchestrator.md`, `local_agent.md`, `inspector.md`, `curator.md`) | **CLOSED (`A-07`, `2cd33f7`)** | 4/4 passed (9/9 live turns `format_valid=True`, live date+time retention & live `H-P4` inlined `window` dict confirmed!) |
| `DC-A06-01` | Real `H-P6` `SystemToolkitInstaller` full install, confirmed mid-install rollback (bit-exact inventory restoration), and `SystemServerRemover` uninstall | **Verified locally on real `H-P6` + AsyncSSH (`A-07`); live remote-VPS run handed to CP3 / `H-P7` / `E-F06`** | Respecting VPS mutex (`clean-probe` locked by `H-P7`; 6 stand VMs owned by `E-F06`); available for 2-min `clean-probe` run if Root requests after `H-P7` releases lock |
| `DC-AOpt-01` | Live L40 A/B/C screening (`baseline` vs `cand_1_bookended` vs `cand_2_grounded` vs `cand_3_compact_zeroshot`) + live verification of `context.py` non-JSON rejection fix on `qwen38-27b` & `qwen36-35b-a3b-r38` | **CLOSED (`E-F08` Stage 2, `17a1452`)** | `cand_3_compact_zeroshot` decisive winner: RB `20/21 = 95.2%` (+23.8 pp), Combined `60.5%`, `-13.9%` prompt tokens, `3/3` on MoE (`runs/exp-screening-comparison.md`) |
| `DC-AOpt-02` | Promote screening-winning candidate into default `stackhand/agents/prompts/{orchestrator,local_agent,inspector,curator}.md` (and update any prompt-structure tests if needed) | **CLOSED (`A-10`, `bd0c79a`)** | Promoted `cand_3_compact_zeroshot` + 3 `cand_2_grounded` cherry-picks (`6,023 → 4,479` GGUF raw tokens, `-25.6%`); `candidates/**` untouched |
| `DC-AOpt-03` | Sync Group A-owned canon `docs/canon/design/context-assembly.md` (L58, L62–64, L79–84) to document non-JSON `RejectedAttemptEvent` summary & tail diagnostic marker (`AD-018`) | **OPEN (post-release housekeeping)** | Trigger: whenever Root schedules a formal canon-sync pass (`canon-A-rejection-format` → `canon-reviewer` → Senior I agreement → Root approval) |

## Handoffs Ready for Downstream / E17 Screening & CP4 Consumers
- **Group E (`E17` Live A/B/C Screening):** Set `STACKHAND_PROMPT_CANDIDATE=cand_1_bookended` / `cand_2_grounded` / `cand_3_compact_zeroshot` (or unset / `"baseline"` for untouched baseline), or call `stackhand.agents.load_prompt_set(candidate=...)` / `load_role_prompt(role, candidate=...)`. `WorkGraphDeps` and `AddGraphDeps` automatically pick up `STACKHAND_PROMPT_CANDIDATE` and record distinct per-file SHA-256 `version_hash` in `JournalStore` and eval manifests.
- **Group E (`E11`, `E13`, `E14`, `E-F06`):** `stackhand.agents.acceptance` (`WaitPointSnapshot`, `WaitMismatchError`, `extract_wait_point`, `assert_expected_wait`, `ScriptedInputStep`, `drive_wait_step`, `summarize_wait_points`) + `U14` replay verification.
- **Group I (`I10`, `I11`, `I-6`):** `build_i10_four_role_reference_inputs(...)` + backwards-compatible `REJECTED_ACTION_MARKER` prefix contract (`AD-018`).
- **Group U (`U15` / `stackhand.app.production`):** `add_graph.py` auto-resolves `H-P6` `SystemToolkitInstaller` manifests out-of-the-box via `manifest_to_install_spec` (`AD-016`).
