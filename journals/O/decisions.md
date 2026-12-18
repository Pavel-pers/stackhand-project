# Group O (Observability & Failure Analysis) — Decisions Log

## OD-001 · Governance, Ownership & Approved Runtime Configuration (2026-12-18)
- **Authority:** Root Agent `RD-008` + Owner approvals (2026-12-18).
- **Decisions:**
  1. Group O coordinates cross-group observability changes with owning Seniors (`U`, `A`, `H`, `I`, `E`) and owns integration/verification of `O-01..O-07`, `stackhand/observability/` (if needed for shared pure helpers), `pytests/observability/`, `runs/<o06-id>/failures/`, and `docs/plans/O/`.
  2. `O-06` evaluates leader **`stackhand-qwen38-27b:q8`** only on frozen open `0.5` (`154` tests, `215` variants, `489` planned runs under final `3/2/1` schedule); holdout/closed split is honestly reported as open/partial (absent in `0.5`).
  3. Manual R1 judge spot-check ledger is exported with full `O-07` keys (`0/N`, pending authors) and does not block `O-06`/`O-07` execution.
  4. Operator dashboard `O-05` is exposed as a standalone local read-only `/operator` route + `/api/operator/...` endpoints using local Apache ECharts SVG renderer (zero CDN), strictly separated from user chat.
  5. Stand Ollama `v0.40.21` (`e0e73013` / `llama.cpp b12973`) is patched on the GPU stand host for true `CLOCK_MONOTONIC` server-side TTFT emitted via service HTTP response headers without altering POST body or `stream=false`.
