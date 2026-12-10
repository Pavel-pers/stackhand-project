# Root Agent — Master Plan & Checkpoints (14h Window)

Time budget: ~14 hours starting 2026-12-10 04:28 MSK (until ~18:28 MSK).
Priority order (agreed with user):
1. Complete working end-to-end product matching user vision (`design_doc.md §1–§2`): both paths (work query + add/delete server), all 36 handles (14 A + 10 B + 12 insp), React UI matching `S00–S07` mockups, real Telegraf install/rollback/cleanup on live VPS, real Ollama inference on L40.
2. System tests, all 7 multi-turn chains (§7.4), real user behavior simulation (browser + live VPS + real Ollama), and curated high-signal eval tests.
3. Comparable baseline runs on both pinned models (`Qwen3.8-27B-Q8_0` and `Qwen3.6-35B-A3B-Q8_0`), latency/GPU-time/cost (`$0.50/h`), ADR 008 selection, scaling up toward 5 repeats as time allows.

## Checkpoints
- **CP0 (Setup):** Shared repo layout, `uv.lock`, L40 `/mnt/storage` + Ollama `v0.40.21` + GGUFs + Phoenix, 10 worktrees, 5 Seniors launched.
- **CP1 (Core Foundations & Contracts):**
  - Phases: `I-1..I-4`, `H-P1..H-P2`, `U-P1..U-P3`, `A-01..A-03`, `E-F01..E-F02`
  - Root Check: Thin vertical slice test (CPU question through real A/H/I/U contracts + FastAPI REST/SSE + SQLite journal), `git push origin main`.
- **CP2 (Full Backend, Live VPS Telegraf, Real GPU & Full UI):**
  - Phases: `H-P3` (H05 live probe → Root sets §11 install timeout) → `H-P4..H-P6`; `A-04..A-07`; `I-5` (live L40 verification for both models); `U-P4..U-P6` (React UI S00–S07 + confirm/install + delete/outcomes); `E-F03..E-F04` (eval CLI + Codex judge + 6-VPS stand).
  - Root Check: Live two-path integration test on real VPSes + L40 Ollama + Playwright browser simulation of UI (distinct scenarios from eval tests), `git push origin main`.
- **CP3 (Acceptance, System Suite, 7 Chains & User Simulation):**
  - Phases: `H-P7`, `U-P7`, `E-F05`, `E-F06`.
  - Root Check: Full user-perspective acceptance run (add server with discrepancy → confirm → live Telegraf install → ask silent-problem questions: stale backup, disk forecast, cert expiry, unsupported 1C refusal → delete reachable & unreachable → re-add), verify all 7 chains & system tests & Codex judge first-pass spot check, `git push origin main`.
- **CP4 (Baseline Comparison & ADR 008 Release):**
  - Phases: `I-6`, `E-F07`.
  - Root Check: Comparable baseline runs on both models, latency/cost table at `$0.50/h`, ADR 008 finalized in `docs/canon/decisions.md`, final canary & clean stand verification, `git push origin main`.

## Open Promises / Watchpoints
- [x] Monitor L40 background setup task (`task-97`): confirmed Ollama `0.40.21`, both GGUF SHA-256 verified, Phoenix HTTP 200, persistent local SSH tunnel running (`11434`, `6006`, `4317`).
- [x] Set up `clean-probe` (`164.92.107.75`) `evalbot` & `eval-seed` accounts + complete E07 → H05 probe (12/12 cold repeats + clean restore).
- [x] Provision all 6 stand VPSes + WireGuard `wg-stand` overlay (8/8 IPs pingable from L40, `evalbot`/`eval-seed` verified).
- [x] Resolve §11 install timeout right after H-P3 report (`RD-005`: **`120 s`** install / **`60 s`** rollback) and broadcast to H, U, A, E, I.
- [x] Verify `codex exec` judge rubric fidelity manually on first real pass (per `judge.md`) — audited all 8 live verdicts in `runs/e-f06-admission/judge-spot-check.md` (`codex-cli 0.172.0`, `gpt-6.2-astra`, `low`); rubric fidelity confirmed razor-sharp (minor improvement passed to `E-F07`: include `available_servers` passport in `judge-orch-report` `Материал` so citing known server IP isn't flagged).
- [x] Review Group I's live L40 `$ref` inlining finding on `Handle.tool_schema()` as soon as `I-5` report lands (`RD-006`; Group H inlining in `H-P4`, Group I to re-verify live I10 `first_turn` post-`H-P4`).
