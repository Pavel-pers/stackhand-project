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
