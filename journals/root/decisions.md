# Root Agent — Decisions Log

## RD-001 · LLM-Judge Provider Replacement (Codex CLI replacing Claude/LiteLLM)
- **Date:** 2026-12-10
- **Authority:** User directive + Root Agent architectural decision.
- **Decision:** Replace external Claude API via LiteLLM with local authenticated `codex exec` CLI (`codex-cli 0.172.0`, model `gpt-6.2-astra`, `model_reasoning_effort="low"`, `--ephemeral --sandbox read-only --ignore-user-config --skip-git-repo-check`).
- **Impact on User Vision:** Zero impact on end-user product (LLM-judge is strictly stand-side eval infrastructure; client product remains 100% self-hosted on Ollama with zero external LLM calls).
- **Canon/Contract Impact:** Group E (`docs/canon/prompts/judge.md`, `docs/canon/design/scoring.md`, `docs/canon/contracts/eval-results.md`) records `codex-cli` + `gpt-6.2-astra` + `low` + `codex_cli_version` in `runs/<id>/manifest` while keeping exact binary rubric format, structured schema validation, and manual first-pass spot verification.

## RD-002 · Stand VM Topology and Non-API Reset Strategy
- **Date:** 2026-12-10
- **Authority:** User directive + Root Agent.
- **Decision:** Use 7 dedicated Ubuntu 22.04 DigitalOcean VPSes (`web-01`, `srv-1c`, `acc-01`, `gw-01`, `cafe-05`, `bastion-svc`, `clean-probe`) without DigitalOcean snapshot API. Clean baselines captured via full host inventory (`before.json`) + deterministic reversible seeding + mandatory `cleanup-diff.json` audit BEFORE any restoration script runs (so product cleanup defects are never masked). WireGuard overlay / IP aliases provide stand `10.0.1.x` / `10.30.5.10` addresses.

## RD-003 · GPU Cost Rate & Autonomous §11 Resolutions
- **Date:** 2026-12-10
- **Authority:** User directive.
- **Decision:** GPU hourly rate fixed at `$0.50/hour` for `I11` / `E16` cost calculations. Root agent is authorized to resolve and record §11 open questions (toolkit install timeout after `H05` probe on `clean-probe`, model selection in ADR 008 after comparable baseline runs on L40).

## RD-004 · Repository Layout & Conflict-Free Ownership
- **Date:** 2026-12-10
- **Authority:** Root Agent.
- **Decision:**
  - `stackhand/agents/` + `pytests/agents/` → Group A
  - `stackhand/handles/` + `pytests/handles/` → Group H
  - `stackhand/inference/` + `models/inference/` + `pytests/inference/` → Group I
  - `stackhand/app/` + `frontend/` + `pytests/app/` → Group U
  - `stackhand/eval/` + `tests/` + `runs/` + `pytests/eval/` → Group E
  - `pytests/integration/`, `infra/`, `pyproject.toml`, `journals/root/` → Root Agent
  - `tests/` remains dedicated exclusively to eval scenarios & `_generator/`; Python unit/integration tests live in `pytests/` (`testpaths = ["pytests"]`).
  - Git worktrees live outside repo at `/Users/ppers/self-projects/stackhand-worktrees/` (`coder-<X>` on `group-<X>-code`, `senior-<X>` sparse-checkout `docs/` + `journals/<X>/` on `group-<X>-docs`).
  - Push to `origin/main` at each validated Checkpoint (CP1–CP4).

## RD-005 · §11 Toolkit Installation & Rollback Timeouts (Resolved from H05 Empirical Probe)
- **Date:** 2026-12-10
- **Authority:** User directive (`RD-003`) + empirical `H05` evidence (`runs/h05-clean-probe/report.md`, Group H `HD-007`).
- **Evidence:** 12 live cold-cache Telegraf `1.40.4-1` installations on `clean-probe` (`164.92.107.75`, Ubuntu 22.04.5 LTS, 2 vCPU, 4 GiB RAM) across all 4 profiles (`host`, `host-web`, `host-docker`, `host-web-docker`, 11–17 inputs):
  - Readiness duration (install start → last mandatory first record verified): min `26.00 s`, median `26.44–27.39 s`, max `28.88 s` (`host-docker`), spread `0.44–2.29 s`.
  - Pre-CDN-warm diagnostic `install_packages` step alone took `30.21 s` (vs `12.42–13.61 s` steady cold cache, ~2.3× network mirror variance).
  - Rollback duration: min `11.78 s`, max `17.53 s` (`host-web-docker`), 12/12 `cleanup-diff.json` = `clean` (0 changes before restore).
- **Decision:**
  - **Production toolkit installation timeout (`install_timeout_s`):** **`120 s`** (strictly decoupled from the `30 s` regular handle timeout). Covers ~4.15× steady cold-cache max (`28.88 s`) plus cold client mirror jitter (~30 s+ apt download), 2nd CPU sample, and buffer flush, preventing spurious `unknown` outcomes on real SMB servers while staying responsive in interactive card confirmation UX.
  - **Production toolkit rollback / uninstall timeout (`rollback_timeout_s` / `uninstall_timeout_s`):** **`60 s`** (~3.4× measured max `17.53 s`).
- **Consumer Alignment:** Mandatory across Group H (`H-P4..H-P7`, `H13`/`H14`), Group U (`U-P5..U-P7`, protected install & delete operations), Group A (`A-06`/`A-07`, add-server install node), and Group E (`E-F05..E-F07`). Canon note in `docs/canon/decisions.md` to be updated via standard canon-reviewer audit alongside ADR 008 / CP3 canon sync.

## RD-006 · Live L40 `I-5` Findings: Canonical Model Compatibility & Controlled CP4 Evaluation Strategy
- **Date:** 2026-12-10
- **Authority:** Root Agent architectural decision grounded in `docs/canon/design/ollama-baseline.md` & live L40 Ollama `0.40.21` evidence (`models/inference/stand_reports/`).
- **Empirical Evidence (`I-5`):**
  - `stackhand-qwen38-27b:q8` (`RENDERER qwen3.8`, `PARSER qwen3.5`): **COMPATIBLE** — 100% VRAM fit @ 64k (`29.72 / 48 GiB`), named `think="low"` confirmed, 5/5 orchestrator thinking-retention PASS, 0-char render diff & 0-token `prompt_eval_count` delta across 12/12 calls (`short=1026`, `57,344==57,344`, `54,539==54,539`), 12/12 Phoenix traces indexed.
  - `stackhand-qwen36-35b-a3b:q8` (stock `RENDERER qwen3.5`): **EMPIRICALLY INCOMPATIBLE** with baseline §4.4 + ADR 009 (`thinking.values=[false, true]`, drops prior thinking in 5/5 orchestrator cases). However, fits 100% VRAM @ 64k (`35.33 / 48 GiB`) and runs ~4× faster (`3.59 s` short / `15.52 s` @ 57k vs `13.87 s` / `65.14 s`).
  - Cross-group catch: Ollama `0.40.21` `PARSER qwen3.5` does not dereference `$ref` in tool parameter schemas (`window` returned as JSON string on live `host.load_peaks`). Group H is inlining `#/$defs/...` in `Handle.tool_schema()` in `H-P4`; Group I will re-run live I10 `first_turn` right after `H-P4` merges.
- **Decision:**
  1. **Primary Canonical Candidate:** `stackhand-qwen38-27b:q8` is the primary §4.4/ADR-009-compliant candidate for CP2, CP3, and CP4 canonical baseline.
  2. **Immediate `I-6` Part 1 (unblocked now):** Group I builds the deterministic `I11`/`I12` latency/GPU-cost (`$0.50/h` RD-003)/comparability/ADR-008 analyzer module + offline tests + `E05` CLI integration immediately.
  3. **Controlled Two-Model Evidence for CP4 / ADR 008:** Never mislabel `RENDERER qwen3.5` as compatible. At CP4 (after `Qwen3.8-27B` canonical baseline), test a single-variable config cycle (`ollama-baseline.md` §"Изменение конфигурации") creating an isolated experimental tag `stackhand-qwen36-35b-a3b:q8-r38` with `RENDERER qwen3.8` via an `I-5` compatibility gate:
     - If `Qwen3.6-35B-A3B` weights respect `RENDERER qwen3.8` (`think="low"` + 5/5 thinking retention + Russian tool-calling), run an apples-to-apples head-to-head CP4 comparison for ADR 008 (trading off 4× speed vs quality!).
     - If not, run a clearly flagged non-canonical diagnostic comparison of `stackhand-qwen36-35b-a3b:q8` (`think=True`) alongside `Qwen3.8-27B`'s canonical series, explicitly documenting `RENDERER qwen3.5` incompatibility in ADR 008 so the user receives complete empirical data on both L40 models.
- **Outcome (`I-5b`, merged `f8ba3a0`, 2026-12-10 10:17):** Branch 3a **SUCCEEDED**! Isolated single-variable build `stackhand-qwen36-35b-a3b:q8-r38` (`models/inference/qwen36-35b-a3b-r38.Modelfile`, identical verified GGUF `f189cedb...`, `RENDERER qwen3.8`) passed 100% protocol (`thinking.values=[false, "low", "medium", "xhigh"]`), 5/5 ADR-009 thinking retention, 100% GPU VRAM fit (`35.33 / 48 GiB`), 0-char / `57,344 == 57,344` calibration, 13/13 Phoenix traces, and all intermediate/add-server tool calls at **3.5–12× higher speed** (`i6_comparable_pair_ready=True`), while revealing an unvarnished terminal-`answer` `fmt-json` risk (`raw_tool_call_count=0` on plain-prose terminal answers). Both `stackhand-qwen38-27b:q8` and `stackhand-qwen36-35b-a3b:q8-r38` proceed into canonical apples-to-apples CP4 `I11 + E17` comparison for ADR 008!

## RD-008 · Observability Batch (Group O, `O-01..O-07`), Final `3/2/1` Release Strategy, Stand TTFT & `/operator` Dashboard
- **Date:** 2026-12-18
- **Authority:** Owner directives (2026-12-18) + Root Agent.
- **Decisions:**
  1. Introduce Group `O` (`docs/plans/O/O-01.md..O-07.md`, 77 acceptance checks; worktrees `senior-O` / `coder-O`; journals `journals/O/`) coordinated across `U`, `A`, `H`, `I`, `E`.
  2. Final strategy (`O-06`): `3/2/1` (`154` tests, `215` variants, `489` runs до повышений) is now the single final profile for both eval and release (no separate `5×`; blocking `system` + install/rollback audit remain mandatory). `O-06` evaluates leader `stackhand-qwen38-27b:q8` only on open frozen `0.5` (holdout split absent in `0.5`, reported honestly as open/partial). R1 manual judge spot-check ledger is exported (`0/N`, non-blocking, awaiting authors).
  3. Stand Ollama TTFT (`O-02` / `02e`): build patched stand Ollama `v0.40.21` (`e0e73013` / `llama.cpp b12973`) on L40 host emitting `CLOCK_MONOTONIC` entry + first-token (`n_gen == 1`) timestamps in service HTTP headers while keeping `stream=false` and POST body byte-identical; missing/invalid pair yields `TTFT=NULL` with explicit reason.
  4. Operator dashboard (`O-05`): standalone local read-only `/operator` route + `/api/operator/...` API with local Apache ECharts SVG renderer (zero CDN), strictly separated from user chat.
  5. Approved OSS dependencies locked in `pyproject.toml` / `uv.lock` (`jsonpointer`, `langsmith`, `openinference-instrumentation`, `openinference-semantic-conventions`; dev: `hypothesis`, `pytest-socket`, `markdown-it-py`, `arize-phoenix-client`) and `frontend/package.json` (`echarts`).
  6. Runtime 7-VPS Ubuntu 24.04.5 stand topology stored in git-ignored `infra/keys/topology-live.json` (preserving committed `infra/topology.json` and zero public IP leaks).
